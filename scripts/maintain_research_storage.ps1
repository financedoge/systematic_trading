param(
    [int]$MaxCandidatesPerScope = 25,
    [switch]$Full,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
if ($Full) { $MaxCandidatesPerScope = 0 }
$RepoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
. (Join-Path $PSScriptRoot 'service_process.ps1')
$Policy = Get-Content -LiteralPath (Join-Path $RepoRoot 'config\storage-retention.json') -Raw | ConvertFrom-Json
if (-not $Policy.startup_retention) { return }
$BackupLockPath = Join-Path $RepoRoot 'var\system-backup\capture.lock'
if (Test-Path -LiteralPath $BackupLockPath) {
    try {
        $BackupProbe = [IO.File]::Open($BackupLockPath,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
        $BackupProbe.Dispose()
    } catch [IO.IOException] {
        Write-Output 'Research retention deferred while a backup capture/upload is active.'
        return
    }
}
# Startup performs bounded automatic maintenance only while all application
# writers are stopped. A successful publication queues maintenance for this
# boundary; it never races a running recorder or broker workflow.
if (Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue) {
    Write-Output 'Research retention deferred until the next stopped startup.'
    return
}
$ServiceScripts = @{
    operator_dashboard = 'serve_operator_dashboard.py'
    analytics_worker = 'run_analytics_worker.py'
    event_outbox_dispatcher = 'dispatch_event_outbox.py'
    market_data_recorder = 'run_market_data_recorder_service.py'
    system_backup = 'system_backup.py'
    database_sync = 'sync_databases.py'
}
foreach ($PidName in @('operator_dashboard','analytics_worker','event_outbox_dispatcher','market_data_recorder','system_backup','database_sync')) {
    $PidPath = Join-Path $RepoRoot "var\run\$PidName.pid"
    if (Test-Path -LiteralPath $PidPath) {
        $ServiceProcessId = 0
        $PidText = (Get-Content -LiteralPath $PidPath -Raw).Trim()
        if ($PidText -and [int]::TryParse($PidText, [ref]$ServiceProcessId)) {
            $State = Get-ServiceProcessState -ProcessId $ServiceProcessId -ExpectedScript $ServiceScripts[$PidName]
            if ($State.Exists -and $State.Matches -ne $false) {
                Write-Output "Research retention deferred while $PidName is running."
                return
            }
        }
        Remove-Item -LiteralPath $PidPath -Force
    }
}

$Pending = Join-Path $RepoRoot 'var\run\research-retention.pending.json'
$LastCleanPath = Join-Path $RepoRoot 'var\run\research-retention.last-clean.json'

function Get-MinFreeDiskGiB {
    $roots = @([IO.Path]::GetPathRoot($RepoRoot))
    $runtimeCfgPath = Join-Path $RepoRoot 'config\native-runtime.json'
    if (Test-Path -LiteralPath $runtimeCfgPath) {
        try {
            $rt = Get-Content -LiteralPath $runtimeCfgPath -Raw | ConvertFrom-Json
            if ($rt.bulk_root -and (Test-Path -LiteralPath $rt.bulk_root)) {
                $bulkDrive = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($rt.bulk_root))
                if ($bulkDrive -and $roots -notcontains $bulkDrive) { $roots += $bulkDrive }
            }
        } catch {}
    }
    $minGiB = [double]::PositiveInfinity
    foreach ($rootPath in $roots) {
        $drive = [IO.DriveInfo]::new($rootPath)
        $gib = [math]::Round($drive.AvailableFreeSpace / 1GB, 2)
        if ($gib -lt $minGiB) { $minGiB = $gib }
    }
    return $minGiB
}

$MinFreeGiB = Get-MinFreeDiskGiB
$CooldownHours = if ($null -ne $Policy.startup_cooldown_hours) { [double]$Policy.startup_cooldown_hours } else { 24.0 }
$MinRequiredGiB = if ($null -ne $Policy.startup_min_free_gib) { [double]$Policy.startup_min_free_gib } else { 40.0 }

if (-not $Full -and -not $Force -and -not (Test-Path -LiteralPath $Pending) -and (Test-Path -LiteralPath $LastCleanPath) -and ($MinFreeGiB -ge $MinRequiredGiB)) {
    try {
        $LastClean = Get-Content -LiteralPath $LastCleanPath -Raw | ConvertFrom-Json
        $CheckedAt = [DateTimeOffset]::Parse($LastClean.checked_at)
        $AgeHours = ([DateTimeOffset]::UtcNow - $CheckedAt).TotalHours
        if ($AgeHours -ge 0 -and $AgeHours -lt $CooldownHours) {
            $RoundedAge = [math]::Round($AgeHours, 1)
            Write-Output "Guarded storage retention skipped (clean check ${RoundedAge}h ago, ${MinFreeGiB} GiB free, no pending queue). Use -ForceRetention to run now."
            return
        }
    } catch {}
}

$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$ManifestDir = Join-Path $RepoRoot 'var\maintenance'
$PlanArgs = @((Join-Path $PSScriptRoot 'retire_research_artifacts.py'), 'plan-all', '--manifest-dir', $ManifestDir)
if ($MaxCandidatesPerScope -gt 0) {
    $PlanArgs += @('--max-candidates', [string]$MaxCandidatesPerScope)
}
$RawOutput = & $Python @PlanArgs
if ($LASTEXITCODE -ne 0) { throw 'Could not establish safe retention protection set.' }
$SummaryLine = ($RawOutput | Where-Object { $_ -and $_.Trim().StartsWith('{') } | Select-Object -Last 1)
if (-not $SummaryLine) { throw 'Retention planner returned no summary manifest.' }
$PlanAll = $SummaryLine | ConvertFrom-Json
Write-Output $SummaryLine

$HitCandidateCap = $false
$AppliedScopes = @()
foreach ($Entry in @($PlanAll.manifests)) {
    if ([int]$Entry.candidates -eq 0) {
        Remove-Item -LiteralPath $Entry.manifest -Force -ErrorAction SilentlyContinue
        continue
    }
    if ($MaxCandidatesPerScope -gt 0 -and [int]$Entry.candidates -ge $MaxCandidatesPerScope) {
        $HitCandidateCap = $true
    }
    & (Join-Path $PSScriptRoot 'apply_research_retention.ps1') -Manifest $Entry.manifest
    if ($LASTEXITCODE -ne 0) { throw 'Guarded research retention did not complete.' }
    $AppliedScopes += $Entry.scope
}

if (-not $HitCandidateCap) {
    $Stamp = @{
        checked_at = [DateTimeOffset]::UtcNow.ToString('o')
        min_free_gib = $MinFreeGiB
        scopes_applied = $AppliedScopes
    } | ConvertTo-Json -Compress
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LastCleanPath) | Out-Null
    [IO.File]::WriteAllText($LastCleanPath, $Stamp, [Text.UTF8Encoding]::new($false))
    if (Test-Path -LiteralPath $Pending) { Remove-Item -LiteralPath $Pending }
}
