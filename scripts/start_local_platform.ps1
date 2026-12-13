param(
    [string]$HostName = "127.0.0.1",
    [int]$Port = 8000,
    [switch]$SkipNats,
    [switch]$SkipClickHouse,
    [switch]$SkipOperator,
    [switch]$SkipRecovery,
    [switch]$SkipMarketDataRecorder,
    [switch]$StartMarketDataRecorder,
    [string[]]$RecorderSymbols = @("SPY", "QQQ", "TLT", "GLD", "IWM"),
    [int]$RecorderRealtimeChunkSeconds = 300,
    [int]$RecorderGapFillLookbackMinutes = 60,
    [int]$RecorderPollSeconds = 60,
    [int]$RecorderClientId = 121,
    [ValidateSet("delayed-trades", "historical-live", "realtime")]
    [string]$RecorderIntradayFeed = "delayed-trades",
    [ValidateSet("live", "frozen", "delayed", "delayed_frozen")]
    [string]$RecorderMarketDataMode = "live",
    [ValidateSet("jsonl", "nats")]
    [string]$EventPublisher = "nats",
    [string]$NatsUrl = "nats://127.0.0.1:4222",
    [ValidateSet("sqlite", "postgres")]
    [string]$TransactionalStoreBackend = "postgres",
    [ValidateSet("sqlite", "clickhouse", "parquet")]
    [string]$MarketDataStoreBackend = "parquet",
    [string]$PostgresServiceName = "",
    [switch]$SkipPostgresServiceControl,
    [switch]$NoElevation,
    [switch]$NoPostgresRestart,
    [int]$PostgresRestartTimeoutSeconds = 60,
    [string]$OperationLogPath = "var\log\platform_operations.jsonl",
    [string]$StartupLogPath = "var\log\platform_startup.log",
    [switch]$NoColor,
    [switch]$NoProgress,
    [switch]$SkipRetention,
    [switch]$ForceRetention,
    [switch]$SkipIbGatewayAutoLaunch
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path (Join-Path $ScriptDir "..")
$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$RunDir = Join-Path $RepoRoot "var\run"
$LogDir = Join-Path $RepoRoot "var\log"
$ResolvedOperationLogPath = if ([System.IO.Path]::IsPathRooted($OperationLogPath)) { $OperationLogPath } else { Join-Path $RepoRoot $OperationLogPath }
$ResolvedStartupLogPath = if ([System.IO.Path]::IsPathRooted($StartupLogPath)) { $StartupLogPath } else { Join-Path $RepoRoot $StartupLogPath }
. (Join-Path $ScriptDir 'startup_console.ps1')
$ResolvedPostgresServiceName = if ($PostgresServiceName) {
    $PostgresServiceName
} elseif ($env:ST_POSTGRES_SERVICE_NAME) {
    [string]$env:ST_POSTGRES_SERVICE_NAME
} else {
    "postgresql-x64-18"
}

$PostgresServiceLibrary = Join-Path $ScriptDir "postgres_service.ps1"
$ServiceProcessLibrary = Join-Path $ScriptDir "service_process.ps1"
if (-not (Test-Path $PostgresServiceLibrary)) {
    throw "PostgreSQL service helper not found at $PostgresServiceLibrary"
}
if (-not (Test-Path $ServiceProcessLibrary)) {
    throw "Process identity helper not found at $ServiceProcessLibrary"
}
. $PostgresServiceLibrary
. $ServiceProcessLibrary

if (-not (Test-Path $Python)) {
    throw "Python virtualenv not found at $Python"
}

New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ResolvedOperationLogPath) | Out-Null

function Write-OperationLog {
    param(
        [string]$Event,
        [string]$Level = "info",
        [string]$Message = $null,
        [hashtable]$Details = @{}
    )

    $payload = [ordered]@{
        schema_version = 1
        occurred_at = (Get-Date).ToUniversalTime().ToString("o")
        service_id = "local_platform_supervisor"
        level = $Level
        event = $Event
        message = $Message
        details = $Details
    }
    $line = ($payload | ConvertTo-Json -Compress -Depth 8)
    [System.IO.File]::AppendAllText(
        $ResolvedOperationLogPath,
        $line + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false)
    )
}

function Wait-HttpHealth {
    param(
        [string]$Name,
        [string]$Url,
        [int]$TimeoutSeconds = 30
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -lt 400) {
                Write-StartupMessage "$Name health OK: $Url" -Level OK
                return
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
        Update-StartupProgress -Activity ("Waiting for {0} health; timeout in {1:N0}s" -f $Name, [Math]::Max(0, ($deadline - (Get-Date)).TotalSeconds))
    } while ((Get-Date) -lt $deadline)

    throw "$Name health did not respond before timeout: $Url"
}

function Initialize-PostgresService {
    if ($SkipPostgresServiceControl) {
        Write-StartupMessage "PostgreSQL Windows service control skipped by request."
        Write-OperationLog -Event "postgres_service_control_skipped" -Message "PostgreSQL Windows service start check skipped by request." -Details @{ service_name = $ResolvedPostgresServiceName }
        return
    }

    $allowElevation = -not $NoElevation
    $service = Get-PostgresService -ServiceName $ResolvedPostgresServiceName
    if (-not $service.Found) {
        Write-StartupMessage -Level WARN "PostgreSQL Windows service '$ResolvedPostgresServiceName' was not found; continuing with the configured PostgreSQL server."
        Write-OperationLog -Event "postgres_service_not_found" -Level "warning" -Message "Configured PostgreSQL Windows service was not found; assuming an externally managed server." -Details @{ service_name = $ResolvedPostgresServiceName }
        return
    }
    if ($service.Status -eq "Running") {
        Write-StartupMessage "PostgreSQL Windows service '$ResolvedPostgresServiceName' is running."
        Write-OperationLog -Event "postgres_service_running" -Message "Configured PostgreSQL Windows service is running." -Details @{ service_name = $ResolvedPostgresServiceName }
        return
    }

    Write-StartupMessage "PostgreSQL Windows service '$ResolvedPostgresServiceName' is $($service.Status); starting it (service wait limit: 90s after administrator approval)."
    if ($allowElevation -and -not (Test-IsElevated)) {
        Write-StartupMessage "Windows requires administrator permission to control the service. Approve the UAC prompt, or rerun from an Administrator PowerShell."
    }
    Write-OperationLog -Event "postgres_service_start_requested" -Message "Configured PostgreSQL Windows service is not running; start requested." -Details @{ service_name = $ResolvedPostgresServiceName; status = $service.Status; elevation = $allowElevation }
    $result = Ensure-PostgresServiceStarted -ServiceName $ResolvedPostgresServiceName -AllowElevation:$allowElevation
    if (-not $result.Ok) {
        Write-OperationLog -Event "postgres_service_start_failed" -Level "error" -Message $result.Error -Details @{ service_name = $ResolvedPostgresServiceName; elevation = [bool]$result.Elevated }
        throw "PostgreSQL service '$ResolvedPostgresServiceName' did not start: $($result.Error) From an Administrator PowerShell run: Start-Service -Name $ResolvedPostgresServiceName ; then retry start_local_platform.ps1. See docs/native-windows-runtime.md."
    }
    Write-StartupMessage "PostgreSQL Windows service started."
    Write-OperationLog -Event "postgres_service_started" -Message "Configured PostgreSQL Windows service started." -Details @{ service_name = $ResolvedPostgresServiceName; elevation = [bool]$result.Elevated }
}

function Assert-PostgresReady {
    param([switch]$AllowServiceRestart)

    Invoke-StartupProcess -FilePath $Python -ArgumentList @((Join-Path $ScriptDir 'probe_postgres_readiness.py')) -Activity 'Checking authenticated PostgreSQL reads'
    if ($LASTEXITCODE -eq 0) {
        return
    }
    if (-not $AllowServiceRestart) {
        throw "PostgreSQL read readiness failed. Startup stopped before backup preparation and research retention; inspect the SQL error above and docs/native-windows-runtime.md."
    }

    Write-StartupMessage -Level WARN "PostgreSQL read readiness failed; restarting the configured Windows service once (service wait limit: 90s after administrator approval)."
    if (-not $NoElevation -and -not (Test-IsElevated)) {
        Write-StartupMessage "Windows requires administrator permission to restart the service. Approve the UAC prompt, or rerun from an Administrator PowerShell."
    }
    Write-OperationLog -Event "postgres_restart_requested" -Level "warning" -Message "PostgreSQL read readiness failed; one service restart requested before startup continues." -Details @{ service_name = $ResolvedPostgresServiceName; elevation = (-not [bool]$NoElevation) }
    $restart = Restart-PostgresService -ServiceName $ResolvedPostgresServiceName -AllowElevation:(-not $NoElevation)
    if (-not $restart.Ok) {
        Write-OperationLog -Event "postgres_restart_failed" -Level "error" -Message $restart.Error -Details @{ service_name = $ResolvedPostgresServiceName; elevation = [bool]$restart.Elevated }
        throw "PostgreSQL read readiness failed and the service restart was not performed: $($restart.Error) From an Administrator PowerShell run: Restart-Service -Name $ResolvedPostgresServiceName ; .\.venv\Scripts\python.exe .\scripts\probe_postgres_readiness.py ; then retry. See docs/native-windows-runtime.md."
    }

    $deadline = (Get-Date).AddSeconds($PostgresRestartTimeoutSeconds)
    do {
        Start-Sleep -Seconds 2
        Invoke-StartupProcess -FilePath $Python -ArgumentList @((Join-Path $ScriptDir 'probe_postgres_readiness.py')) -Activity 'Checking authenticated PostgreSQL reads'
        if ($LASTEXITCODE -eq 0) {
            Write-StartupMessage "PostgreSQL read readiness recovered after the service restart."
            Write-OperationLog -Event "postgres_readiness_recovered" -Message "PostgreSQL reads passed after one configured service restart." -Details @{ service_name = $ResolvedPostgresServiceName; elevation = [bool]$restart.Elevated }
            return
        }
    } while ((Get-Date) -lt $deadline)

    Write-OperationLog -Event "postgres_readiness_unrecovered" -Level "error" -Message "PostgreSQL reads still failed after the service restart." -Details @{ service_name = $ResolvedPostgresServiceName }
    throw "PostgreSQL reads still failed after restarting '$ResolvedPostgresServiceName'. Startup remains blocked; keep writers stopped and inspect PostgreSQL/Windows storage logs and the verified recovery evidence before any repair. Do not delete relation files, reset WAL, disable retention protection, or overwrite the production database to get past this error. See docs/native-windows-runtime.md."
}

function Update-IbTwsHealthState {
    $statePath = Join-Path $RunDir "ib_tws_api.state.json"
    Write-OperationLog -Event "ib_tws_health_probe_requested" -Message "IB TWS API health probe requested." -Details @{ state_path = $statePath }
    Invoke-StartupProcess -FilePath $Python -ArgumentList @('.\scripts\probe_ib_tws_health.py', '--state-path', $statePath) -Activity 'Waiting for IB API handshake (8s probe timeout)'
    if ($LASTEXITCODE -eq 0) {
        Write-StartupMessage "IB TWS API health probe OK."
        Write-OperationLog -Event "ib_tws_health_ok" -Message "IB TWS API health probe passed." -Details @{ state_path = $statePath }
        return
    }
    if (-not $SkipIbGatewayAutoLaunch) {
        $prevPythonPath = $env:PYTHONPATH
        $env:PYTHONPATH = Join-Path $RepoRoot "src"
        try {
            & $Python -c "import sys; sys.path.insert(0, 'src'); from systematic_trading.config import AppSettings; raise SystemExit(0 if AppSettings().ib_gateway_auto_reload_enabled else 1)"
            $autoReloadEnabled = ($LASTEXITCODE -eq 0)
        } finally {
            $env:PYTHONPATH = $prevPythonPath
        }
        if ($autoReloadEnabled) {
            Write-StartupMessage "IB TWS API unavailable; attempting paper IB Gateway launch via IBC..."
            Write-OperationLog -Event "ib_gateway_startup_launch_requested" -Message "Paper IB Gateway auto-launch requested during startup." -Details @{ state_path = $statePath }
            Invoke-StartupProcess -FilePath $Python -ArgumentList @('.\scripts\start_ib_paper_gateway.py', '--reload') -Activity 'Launching IB Paper Gateway via IBC (up to 90s)'
            $reloadExit = $LASTEXITCODE
            if ($reloadExit -eq 0) {
                Invoke-StartupProcess -FilePath $Python -ArgumentList @('.\scripts\probe_ib_tws_health.py', '--state-path', $statePath) -Activity 'Verifying IB API handshake after IBC launch'
                if ($LASTEXITCODE -eq 0) {
                    Write-StartupMessage "IB TWS API health probe OK after IBC launch."
                    Write-OperationLog -Event "ib_tws_health_ok" -Message "IB TWS API health probe passed after paper Gateway launch." -Details @{ state_path = $statePath; reloaded = $true }
                    return
                }
                Write-StartupMessage -Level WARN "Paper IB Gateway started, but IB API handshake still failed. Check $statePath and var/log/ib_paper_gateway.out.log."
                Write-OperationLog -Event "ib_tws_health_failed" -Level "warning" -Message "IB TWS API health probe still failed after IBC launch." -Details @{ state_path = $statePath; exit_code = $LASTEXITCODE; reloaded = $true }
                return
            }
            Write-StartupMessage -Level WARN "Paper IB Gateway auto-launch did not complete cleanly (exit $reloadExit). Continuing startup; check var/log/ib_paper_gateway.out.log and $statePath."
            Write-OperationLog -Event "ib_gateway_startup_launch_failed" -Level "warning" -Message "Paper IB Gateway auto-launch exited with $reloadExit." -Details @{ state_path = $statePath; exit_code = $reloadExit }
            return
        }
    }
    Write-StartupMessage -Level WARN "IB TWS API health probe failed. Check $statePath and the platform health page."
    Write-OperationLog -Event "ib_tws_health_failed" -Level "warning" -Message "IB TWS API health probe failed." -Details @{ state_path = $statePath; exit_code = $LASTEXITCODE }
}

function Start-RecorderService {
    $pidPath = Join-Path $RunDir "market_data_recorder.pid"
    $statePath = Join-Path $RunDir "market_data_recorder.state.json"
    $outLog = Join-Path $LogDir "market_data_recorder.out.log"
    $errLog = Join-Path $LogDir "market_data_recorder.err.log"
    if (Test-Path $pidPath) {
        $existingPidText = (Get-Content -LiteralPath $pidPath -Raw).Trim()
        $existingPid = 0
        if ($existingPidText -and [int]::TryParse($existingPidText, [ref]$existingPid)) {
            # A recycled PID can point at any process, including PostgreSQL.
            # Only treat the recorder as running when the process identity matches.
            $existingState = Get-ServiceProcessState -ProcessId $existingPid -ExpectedScript "run_market_data_recorder_service.py"
            if ($existingState.Exists -and $existingState.Matches -ne $false) {
                Write-StartupMessage "Market data recorder already appears to be running."
                Write-StartupMessage "Recorder PID: $existingPidText"
                return
            }
            if ($existingState.Exists) {
                Write-StartupMessage "Market data recorder PID $existingPidText belongs to another process ($($existingState.ProcessName)); removing the stale PID file."
            }
        }
        Remove-Item -LiteralPath $pidPath -Force
    }

    $env:PYTHONPATH = Join-Path $RepoRoot "src"
    $symbolsArg = $RecorderSymbols -join ","
    $process = Start-Process `
        -FilePath $Python `
        -ArgumentList @(
            ".\scripts\run_market_data_recorder_service.py",
            "--symbols",
            $symbolsArg,
            "--realtime-chunk-seconds",
            [string]$RecorderRealtimeChunkSeconds,
            "--gap-fill-lookback-minutes",
            [string]$RecorderGapFillLookbackMinutes,
            "--poll-seconds",
            [string]$RecorderPollSeconds,
            "--market-data-mode",
            $RecorderMarketDataMode,
            "--intraday-feed",
            $RecorderIntradayFeed,
            "--client-id",
            [string]$RecorderClientId,
            "--pid-path",
            $pidPath,
            "--state-path",
            $statePath
        ) `
        -WorkingDirectory $RepoRoot `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog `
        -WindowStyle Hidden `
        -PassThru

    Set-Content -LiteralPath $pidPath -Value ([string]$process.Id) -Encoding ascii
    Write-StartupMessage "Market data recorder service started."
    Write-StartupMessage "Recorder PID: $($process.Id)"
    Write-StartupMessage "Recorder symbols: $symbolsArg"
    Write-StartupMessage "Recorder market data mode: $RecorderMarketDataMode"
    Write-StartupMessage "Recorder intraday feed: $RecorderIntradayFeed"
    Write-StartupMessage "Recorder realtime chunk seconds: $RecorderRealtimeChunkSeconds"
    Write-StartupMessage "Recorder gap-fill lookback minutes: $RecorderGapFillLookbackMinutes"
    Write-StartupMessage "Recorder state: $statePath"
    Write-OperationLog `
        -Event "recorder_service_started" `
        -Message "Market data recorder service process started." `
        -Details @{
            pid = $process.Id
            symbols = $RecorderSymbols
            market_data_mode = $RecorderMarketDataMode
            intraday_feed = $RecorderIntradayFeed
            realtime_chunk_seconds = $RecorderRealtimeChunkSeconds
            gap_fill_lookback_minutes = $RecorderGapFillLookbackMinutes
            client_id = $RecorderClientId
            state_path = $statePath
        }

    # The guarded recorder launcher resumes recovery in its finally block; mirror
    # that here so a recorder failure after a normal platform start is repaired.
    Invoke-StartupProcess -FilePath $Python -ArgumentList @((Join-Path $ScriptDir 'local_recovery.py'), 'resume', 'recorder') -Activity 'Resuming recorder recovery'
    if ($LASTEXITCODE -ne 0) { throw "Could not resume market data recorder recovery after startup." }
}

Initialize-StartupConsole -LogPath $ResolvedStartupLogPath -StageCount 10 -NoColor:$NoColor -NoProgress:$NoProgress
Push-Location $RepoRoot
try {
    $env:ST_TRANSACTIONAL_STORE_BACKEND = $TransactionalStoreBackend
    $env:ST_MARKET_DATA_STORE_BACKEND = $MarketDataStoreBackend
    Write-OperationLog `
        -Event "local_platform_start_requested" `
        -Message "Local platform startup requested." `
        -Details @{
            host = $HostName
            port = $Port
            event_publisher = $EventPublisher
            transactional_store_backend = $TransactionalStoreBackend
            market_data_store_backend = $MarketDataStoreBackend
            nats_url = $NatsUrl
            skip_nats = [bool]$SkipNats
            skip_clickhouse = [bool]$SkipClickHouse
            skip_operator = [bool]$SkipOperator
            skip_market_data_recorder = [bool]$SkipMarketDataRecorder
            start_market_data_recorder = -not [bool]$SkipMarketDataRecorder
            recorder_symbols = $RecorderSymbols
            recorder_market_data_mode = $RecorderMarketDataMode
            recorder_intraday_feed = $RecorderIntradayFeed
            postgres_service_name = $ResolvedPostgresServiceName
            postgres_service_control = -not [bool]$SkipPostgresServiceControl
            postgres_restart_on_read_failure = -not [bool]$NoPostgresRestart
        }

    # PostgreSQL is an external Windows service. Start it (or ask Windows for
    # administrator permission once) before any NATS/backup side effects, then
    # require authenticated reads; a failed read triggers one guided restart.
    Start-StartupStage 'PostgreSQL readiness'
    Initialize-PostgresService
    Assert-PostgresReady -AllowServiceRestart:(-not $NoPostgresRestart)
    Write-OperationLog -Event "postgres_ready" -Message "Configured PostgreSQL catalog and application reads passed." -Details @{ probe = "probe_postgres_readiness.py"; service_name = $ResolvedPostgresServiceName }

    Start-StartupStage 'NATS event bus'
    if (-not $SkipNats) {
        Write-OperationLog -Event "nats_start_requested" -Message "NATS JetStream startup requested." -Details @{ nats_url = $NatsUrl }
        Invoke-StartupScript -Path (Join-Path $ScriptDir 'start_nats_jetstream.ps1') -Activity 'Starting native NATS JetStream'
        Wait-HttpHealth -Name "NATS JetStream" -Url "http://127.0.0.1:8222/healthz?js-enabled-only=true" -TimeoutSeconds 30
        Invoke-StartupProcess -FilePath $Python -ArgumentList @('.\scripts\configure_nats_stream.py', '--nats-url', $NatsUrl) -Activity 'Configuring NATS stream'
        if ($LASTEXITCODE -ne 0) {
            throw "NATS stream configuration failed with exit code $LASTEXITCODE"
        }
        Write-OperationLog -Event "nats_stream_configured" -Message "NATS JetStream stream configured." -Details @{ nats_url = $NatsUrl; stream = "ST_EVENTS" }
    } else {
        Complete-StartupStage -Status SKIP -Message 'NATS launch skipped by request.'
        if ($EventPublisher -eq "nats") {
            Write-StartupMessage "NATS startup skipped; dispatcher will use existing NATS at $NatsUrl."
            Write-OperationLog -Event "nats_start_skipped" -Message "NATS startup skipped; dispatcher will use existing NATS." -Details @{ nats_url = $NatsUrl }
        }
    }

    Start-StartupStage 'Database preparation'
    Invoke-StartupProcess -FilePath $Python -ArgumentList @('.\scripts\sync_databases.py', 'prepare') -Activity 'Checking local database and restore state'
    if ($LASTEXITCODE -ne 0) { throw "Local database preparation failed; inspect local restore state and backup logs." }
    Start-StartupStage 'Guarded storage retention'
    if ($SkipRetention) {
        Complete-StartupStage -Status SKIP -Message 'Guarded storage retention skipped by request.'
    } elseif ($MarketDataStoreBackend -eq 'parquet') {
        $retArgs = if ($ForceRetention) { @('-Force') } else { @() }
        Invoke-StartupScript -Path (Join-Path $ScriptDir 'maintain_research_storage.ps1') -ArgumentList $retArgs -Activity 'Checking protected artifacts and guarded retention'
    } else {
        Complete-StartupStage -Status SKIP -Message 'Not using the Parquet backend.'
    }

    Start-StartupStage 'Backup supervisor'
    $syncConfig = Get-Content (Join-Path $RepoRoot "config\database-sync.json") -Raw | ConvertFrom-Json
    $syncAlreadyRunning = $false
    $syncPidPath = Join-Path $RunDir "database_sync.pid"
    if (Test-Path -LiteralPath $syncPidPath) {
        $syncProcessId = 0
        if ([int]::TryParse((Get-Content -LiteralPath $syncPidPath -Raw).Trim(), [ref]$syncProcessId)) {
            $syncState = Get-ServiceProcessState -ProcessId $syncProcessId -ExpectedScript "sync_databases.py"
            $syncAlreadyRunning = $syncState.Exists -and $syncState.Matches -ne $false
        }
    }
    if ($syncConfig.enabled -and $syncAlreadyRunning) {
        Write-StartupMessage "Database backup supervisor is already running."
    } elseif ($syncConfig.enabled) {
        $syncProcess = Start-Process -FilePath $Python -ArgumentList @(".\scripts\sync_databases.py", "worker") `
            -WorkingDirectory $RepoRoot -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $LogDir "database_sync.out.log") `
            -RedirectStandardError (Join-Path $LogDir "database_sync.err.log") -PassThru
        $syncDeadline = (Get-Date).AddSeconds(15)
        while (-not (Test-Path (Join-Path $RunDir "database_sync.pid"))) {
            if ($syncProcess.HasExited -or (Get-Date) -gt $syncDeadline) {
                if (-not $syncConfig.optional) { throw "NAS backup worker failed to start; check var/log/database_sync.err.log." }
                Write-StartupMessage -Level WARN "Optional backup worker did not start; local services will continue. Check var/log/database_sync.err.log."
                break
            }
            Update-StartupProgress -Activity 'Waiting for backup worker PID (15s timeout)'
            Start-Sleep -Milliseconds 200
        }
    }

    if (-not $syncConfig.enabled) { Complete-StartupStage -Status SKIP -Message 'Optional backup supervisor is disabled.' }

    Start-StartupStage 'Broker connectivity'
    Update-IbTwsHealthState

    Start-StartupStage 'Analytics backend'
    if (-not $SkipClickHouse -and $MarketDataStoreBackend -eq "clickhouse") {
        Write-OperationLog -Event "clickhouse_start_requested" -Message "ClickHouse startup requested." -Details @{ url = "http://127.0.0.1:8123" }
        Invoke-StartupScript -Path (Join-Path $ScriptDir 'start_clickhouse.ps1') -Activity 'Starting explicitly selected legacy ClickHouse'
        Wait-HttpHealth -Name "ClickHouse" -Url "http://127.0.0.1:8123/ping" -TimeoutSeconds 45
        Write-OperationLog -Event "clickhouse_ready" -Message "ClickHouse health check passed." -Details @{ url = "http://127.0.0.1:8123/ping" }
    }

    if ($SkipClickHouse -or $MarketDataStoreBackend -ne 'clickhouse') { Complete-StartupStage -Status SKIP -Message 'No external analytics service to launch for the selected options.' }

    Start-StartupStage 'Operator and dispatcher'
    if (-not $SkipOperator) {
        Write-OperationLog -Event "operator_start_requested" -Message "Operator dashboard startup requested." -Details @{ host = $HostName; port = $Port; event_publisher = $EventPublisher; transactional_store_backend = $TransactionalStoreBackend; market_data_store_backend = $MarketDataStoreBackend }
        Invoke-StartupScript -Path (Join-Path $ScriptDir "start_operator_dashboard.ps1") -Activity 'Starting dashboard and event dispatcher; waiting for health' -ArgumentList @(
            '-HostName', $HostName, '-Port', [string]$Port,
            '-EventPublisher', $EventPublisher, '-NatsUrl', $NatsUrl,
            '-TransactionalStoreBackend', $TransactionalStoreBackend,
            '-MarketDataStoreBackend', $MarketDataStoreBackend,
            '-OperationLogPath', $ResolvedOperationLogPath,
            '-SkipIbProbe'
        )
    }

    if ($SkipOperator) { Complete-StartupStage -Status SKIP -Message 'Operator launch skipped by request.' }

    Start-StartupStage 'Market data recorder'
    if (-not $SkipMarketDataRecorder) {
        Start-RecorderService
    } else {
        Complete-StartupStage -Status SKIP -Message 'Recorder launch skipped by request.'
        Write-StartupMessage "Market data recorder service not started because -SkipMarketDataRecorder was passed."
        Write-OperationLog -Event "recorder_service_not_started" -Message "Market data recorder service was not started by request." -Details @{}
    }

    Start-StartupStage 'Service recovery'
    if (-not $SkipRecovery) {
        $recoveryProfile = @{
            schema_version = 1
            enabled = @{ nats = -not $SkipNats; clickhouse = (-not $SkipClickHouse -and $MarketDataStoreBackend -eq "clickhouse"); operator = -not $SkipOperator; recorder = -not $SkipMarketDataRecorder; backup = [bool]$syncConfig.enabled }
            operator = @{ HostName = $HostName; Port = $Port; EventPublisher = $EventPublisher; NatsUrl = $NatsUrl; TransactionalStoreBackend = $TransactionalStoreBackend; MarketDataStoreBackend = $MarketDataStoreBackend; OperationLogPath = $ResolvedOperationLogPath; AnalyticsWorkerExternal = $true }
            recorder = @{ RecorderSymbols = $RecorderSymbols; RecorderRealtimeChunkSeconds = $RecorderRealtimeChunkSeconds; RecorderGapFillLookbackMinutes = $RecorderGapFillLookbackMinutes; RecorderPollSeconds = $RecorderPollSeconds; RecorderClientId = $RecorderClientId; RecorderIntradayFeed = $RecorderIntradayFeed; RecorderMarketDataMode = $RecorderMarketDataMode; OperationLogPath = $ResolvedOperationLogPath }
        }
        $profilePath = Join-Path $RunDir "local_recovery.profile.json"
        $recoveryProfile | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath ($profilePath + ".tmp") -Encoding utf8
        Move-Item -LiteralPath ($profilePath + ".tmp") -Destination $profilePath -Force
        Invoke-StartupProcess -FilePath $Python -ArgumentList @((Join-Path $ScriptDir 'local_recovery.py'), 'start') -Activity 'Starting local recovery supervisor'
        if ($LASTEXITCODE -ne 0) { throw "Local recovery worker failed to start." }
    }

    if ($SkipRecovery) { Complete-StartupStage -Status SKIP -Message 'Recovery launch skipped by request.' }
    Complete-StartupStage
    if ($script:StartupConsole.Results.Status -contains 'WARN') {
        Write-StartupMessage 'Local platform startup completed with warnings; review the stages below.' -Level WARN
    } else {
        Write-StartupMessage 'Local platform startup completed.' -Level OK
    }
    Write-StartupMessage 'Background data refresh continues in the app; startup completion does not mean analytics are current.'
    if (-not $SkipOperator) {
        Write-StartupMessage "Operator URL: http://$HostName`:$Port/operator"
        Write-StartupMessage "Platform health URL: http://$HostName`:$Port/platform"
    }
    Write-OperationLog `
        -Event "local_platform_start_completed" `
        -Message "Local platform startup completed." `
        -Details @{ operator_url = "http://$HostName`:$Port/operator"; platform_url = "http://$HostName`:$Port/platform" }
} catch {
    Complete-StartupStage -Status ERROR -Message $_.Exception.Message
    Write-StartupMessage "Startup stopped: $($_.Exception.Message)" -Level ERROR
    Write-OperationLog `
        -Event "local_platform_start_failed" `
        -Level "error" `
        -Message $_.Exception.Message `
        -Details @{ error = [string]$_ }
    throw
} finally {
    Close-StartupConsole
    Pop-Location
}
