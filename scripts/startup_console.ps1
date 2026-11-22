# Presentation only: service policy and exit-code decisions belong to the launcher.
# Works with Windows PowerShell 5.1 and PowerShell 7; no third-party modules.
function Initialize-StartupConsole {
    param([string]$LogPath, [int]$StageCount, [switch]$NoColor, [switch]$NoProgress)
    $script:StartupConsole = @{
        LogPath = $LogPath; Total = $StageCount; Index = 0; Name = 'startup'
        Clock = [Diagnostics.Stopwatch]::StartNew(); StageClock = $null
        Active = $false; Results = [Collections.Generic.List[object]]::new()
        LastHeartbeat = -10.0
        Color = (-not $NoColor -and -not (Test-Path Env:NO_COLOR) -and -not [Console]::IsOutputRedirected -and $env:TERM -ne 'dumb')
        Progress = (-not $NoProgress -and -not [Console]::IsOutputRedirected -and $env:TERM -ne 'dumb')
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LogPath) | Out-Null
    Write-StartupMessage "Local platform startup | $StageCount stages"
    Write-StartupMessage "Startup log: $LogPath"
    Write-StartupMessage 'Progress counts completed stages. Duration varies; elapsed time is not an ETA.'
}

function Write-StartupMessage {
    param([string]$Message, [string]$Level = 'INFO')
    $state = $script:StartupConsole
    if ($Level -eq 'WARN' -and $state.Active) { $state.HasWarning = $true }
    # Keep both the file and redirected output free of terminal control sequences.
    $clean = $Message -replace '\x1b\[[0-?]*[ -/]*[@-~]', ''
    foreach ($part in ($clean -split '\r?\n')) {
        if (-not $part.Trim()) { continue }
        $line = '{0} [{1,-5}] [{2:D2}/{3:D2} {4}] {5}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $state.Index, $state.Total, $state.Name, $part
        [IO.File]::AppendAllText($state.LogPath, $line + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
        if ($state.Color) {
            $color = switch ($Level) {
                'OK' { 'Green' }; 'WARN' { 'Yellow' }; 'ERROR' { 'Red' }
                'START' { 'Cyan' }; 'SKIP' { 'DarkGray' }; default { 'Gray' }
            }
            Write-Host $line -ForegroundColor $color
        } else { Write-Host $line }
    }
}

function Start-StartupStage {
    param([string]$Name)
    if ($script:StartupConsole.Active) { Complete-StartupStage }
    $state = $script:StartupConsole
    $state.Index++
    $state.Name = $Name
    $state.Active = $true
    $state.HasWarning = $false
    $state.StageClock = [Diagnostics.Stopwatch]::StartNew()
    $state.LastHeartbeat = -10.0
    Write-StartupMessage $Name -Level START
    Update-StartupProgress
}

function Update-StartupProgress {
    param([string]$Activity = 'Working')
    $state = $script:StartupConsole
    if (-not $state.Active) { return }
    $elapsed = $state.StageClock.Elapsed.TotalSeconds
    $completed = $state.Results.Count
    $status = '{0} | stage {1:N1}s | total {2:N1}s | {3}/{4} stages finished' -f $Activity, $elapsed, $state.Clock.Elapsed.TotalSeconds, $completed, $state.Total
    if ($state.Progress) {
        Write-Progress -Id 70 -Activity "Starting local platform - $($state.Name)" -Status $status -PercentComplete ([int](100 * $completed / $state.Total))
        # Work inside a stage has no measurable percentage: use an activity indicator.
        Write-Progress -Id 71 -ParentId 70 -Activity $state.Name -Status $status -PercentComplete -1
    }
    if ($elapsed - $state.LastHeartbeat -ge 10) {
        Write-StartupMessage $status -Level WAIT
        $state.LastHeartbeat = $elapsed
    }
}

function Complete-StartupStage {
    param([ValidateSet('OK', 'SKIP', 'ERROR', 'WARN')][string]$Status = 'OK', [string]$Message = '')
    $state = $script:StartupConsole
    if (-not $state.Active) { return }
    if ($Status -eq 'OK' -and $state.HasWarning) { $Status = 'WARN' }
    $seconds = $state.StageClock.Elapsed.TotalSeconds
    $state.Results.Add([pscustomobject]@{ Name = $state.Name; Status = $Status; Seconds = $seconds })
    Write-StartupMessage ("{0} ({1:N1}s) {2}" -f $Status, $seconds, $Message) -Level $Status
    $state.Active = $false
    if ($state.Progress) { Write-Progress -Id 71 -ParentId 70 -Activity $state.Name -Completed }
}

function Close-StartupConsole {
    $state = $script:StartupConsole
    if ($state.Progress) {
        Write-Progress -Id 71 -ParentId 70 -Activity $state.Name -Completed
        Write-Progress -Id 70 -Activity 'Starting local platform' -Completed
    }
    $state.Name = 'summary'
    Write-StartupMessage ('Startup timing | total {0:N1}s' -f $state.Clock.Elapsed.TotalSeconds)
    foreach ($result in $state.Results) {
        Write-StartupMessage ('{0,-30} {1,7:N1}s  {2}' -f $result.Name, $result.Seconds, $result.Status) -Level $result.Status
    }
    Write-StartupMessage "Startup log: $($state.LogPath)"
}

function ConvertTo-StartupArgument {
    param([AllowEmptyString()][string]$Value)
    # CommandLineToArgvW quoting, including embedded quotes and trailing slashes.
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Invoke-StartupProcess {
    param([string]$FilePath, [string[]]$ArgumentList, [string]$Activity = 'Waiting for command')
    $process = [Diagnostics.Process]::new()
    $process.StartInfo.FileName = $FilePath
    $process.StartInfo.Arguments = ($ArgumentList | ForEach-Object { ConvertTo-StartupArgument $_ }) -join ' '
    $process.StartInfo.WorkingDirectory = (Get-Location).Path
    $process.StartInfo.UseShellExecute = $false
    $process.StartInfo.CreateNoWindow = $true
    $process.StartInfo.RedirectStandardOutput = $true
    $process.StartInfo.RedirectStandardError = $true
    $process.StartInfo.EnvironmentVariables['PYTHONUNBUFFERED'] = '1'
    $process.StartInfo.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $process.StartInfo.StandardOutputEncoding = [Text.Encoding]::UTF8
    $process.StartInfo.StandardErrorEncoding = [Text.Encoding]::UTF8
    $started = $false
    try {
        $null = $process.Start()
        $started = $true
        $readers = @($process.StandardOutput, $process.StandardError)
        $pending = @($readers[0].ReadLineAsync(), $readers[1].ReadLineAsync())
        $exitClock = $null
        while ($null -ne $pending[0] -or $null -ne $pending[1] -or -not $process.HasExited) {
            for ($i = 0; $i -lt 2; $i++) {
                # Drain both pipes without blocking, including output after process exit.
                $budget = 100
                while ($null -ne $pending[$i] -and $pending[$i].IsCompleted -and $budget-- -gt 0) {
                    $line = $pending[$i].GetAwaiter().GetResult()
                    if ($null -eq $line) { $pending[$i] = $null; break }
                    $level = if ($i -eq 0) { 'INFO' } else { 'STDERR' }
                    if ($line -match '^WARNING:') { $level = 'WARN' }
                    Write-StartupMessage $line -Level $level
                    $pending[$i] = $readers[$i].ReadLineAsync()
                }
            }
            # A detached service may inherit a pipe. Its open handle must not
            # make the completed foreground launcher wait for the service to stop.
            if ($process.HasExited) {
                if ($null -eq $exitClock) { $exitClock = [Diagnostics.Stopwatch]::StartNew() }
                if ($exitClock.Elapsed.TotalSeconds -ge 1 -and
                    -not ($pending[0] -and $pending[0].IsCompleted) -and
                    -not ($pending[1] -and $pending[1].IsCompleted)) { break }
            }
            Update-StartupProgress -Activity $Activity
            Start-Sleep -Milliseconds 100
        }
        $process.WaitForExit()
        # Preserve the caller's existing fatal/nonfatal exit-code policy.
        $global:LASTEXITCODE = $process.ExitCode
    } finally {
        # An interrupted foreground check must not silently continue maintenance.
        if ($started -and -not $process.HasExited) { $process.Kill(); $process.WaitForExit() }
        $process.Dispose()
    }
}

function Invoke-StartupScript {
    param([string]$Path, [string[]]$ArgumentList = @(), [string]$Activity = 'Waiting for launcher')
    Invoke-StartupProcess -FilePath (Get-PowerShellHostPath) -ArgumentList (@('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $Path) + $ArgumentList) -Activity $Activity
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path -Leaf $Path) failed with exit code $LASTEXITCODE. See $($script:StartupConsole.LogPath)" }
}
