param(
    [int]$MaxCandidatesPerScope = 25,
    [switch]$Full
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
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
foreach ($Scope in @('tracked','models','closed_studies','governance')) {
    $Manifest = Join-Path $RepoRoot ('var\maintenance\startup-' + $Scope + '-' + [Guid]::NewGuid().ToString('N') + '.json')
    $PlanArgs = @((Join-Path $PSScriptRoot 'retire_research_artifacts.py'), 'plan', '--scope', $Scope, '--manifest', $Manifest)
    if ($MaxCandidatesPerScope -gt 0) {
        $PlanArgs += @('--max-candidates', [string]$MaxCandidatesPerScope)
    }
    & $Python @PlanArgs
    if ($LASTEXITCODE -ne 0) { throw 'Could not establish safe retention protection set.' }
    $PlanData = Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
    if (@($PlanData.candidates).Count -eq 0) {
        Remove-Item -LiteralPath $Manifest -Force -ErrorAction SilentlyContinue
        continue
    }
    & (Join-Path $PSScriptRoot 'apply_research_retention.ps1') -Manifest $Manifest
    if ($LASTEXITCODE -ne 0) { throw 'Guarded research retention did not complete.' }
}
$Pending = Join-Path $RepoRoot 'var\run\research-retention.pending.json'
if (Test-Path -LiteralPath $Pending) { Remove-Item -LiteralPath $Pending }
