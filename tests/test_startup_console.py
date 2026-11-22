"""Run the launcher against disposable scripts, never local services or data."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.fixture(params=["powershell.exe", "pwsh.exe"])
def shell(request):
    executable = shutil.which(request.param)
    if executable is None:
        pytest.skip(f"{request.param} unavailable")
    return executable


def run_script(shell, path, *args, timeout=45):
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(path), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@pytest.mark.parametrize("failure", [None, "probe", "prepare", "retention", "operator"])
def test_launcher_stages_and_failure_boundaries(tmp_path, shell, failure):
    root = tmp_path / "workspace with spaces"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    for name in ("startup_console.ps1", "postgres_service.ps1", "service_process.ps1"):
        shutil.copyfile(Path("scripts") / name, scripts / name)
    launcher = Path("scripts/start_local_platform.ps1").read_text(encoding="utf-8")
    launcher = launcher.replace(
        '$Python = Join-Path $RepoRoot ".venv\\Scripts\\python.exe"',
        f"$Python = {literal(sys.executable)}",
    )
    (scripts / "start_local_platform.ps1").write_text(launcher, encoding="utf-8")
    (root / "config").mkdir()
    (root / "config/database-sync.json").write_text('{"enabled": false}')
    for name, code in {
        "probe_postgres_readiness.py": f"print('fixture readiness'); raise SystemExit({int(failure == 'probe')})",
        "sync_databases.py": f"print('fixture preparation'); raise SystemExit({int(failure == 'prepare')})",
        # Broker unavailability is a warning, not authorization to bypass checks.
        "probe_ib_tws_health.py": "print('fixture broker unavailable'); raise SystemExit(1)",
    }.items():
        (scripts / name).write_text(code, encoding="utf-8")
    (scripts / "maintain_research_storage.ps1").write_text(
        "Write-Output 'fixture retention'\n" + ("throw 'retention failed'" if failure == "retention" else ""),
        encoding="utf-8",
    )
    (scripts / "start_operator_dashboard.ps1").write_text(
        "Write-Output 'fixture operator'\n" + ("exit 7" if failure == "operator" else "exit 0"),
        encoding="utf-8",
    )
    result = run_script(
        shell, scripts / "start_local_platform.ps1", "-SkipPostgresServiceControl",
        "-NoPostgresRestart", "-SkipNats", "-SkipMarketDataRecorder", "-SkipRecovery",
        "-EventPublisher", "jsonl", "-NoColor", "-NoProgress",
    )
    output = result.stdout + result.stderr
    log = (root / "var/log/platform_startup.log").read_text(encoding="utf-8")
    assert "\x1b" not in log
    assert "Startup timing" in log
    operations = [json.loads(line) for line in (root / "var/log/platform_operations.jsonl").read_text().splitlines()]
    if failure is None:
        assert result.returncode == 0, output
        assert log.count("[START]") == 10
        assert "[10/10 summary]" in log
        assert "Broker connectivity" in log and "[WARN " in log
        assert "Local platform startup completed" in log
        assert operations[-1]["event"] == "local_platform_start_completed"
    else:
        assert result.returncode != 0, output
        assert "[ERROR]" in log
        assert "Local platform startup completed" not in log
        assert operations[-1]["event"] == "local_platform_start_failed"
        next_action = {"probe": "fixture preparation", "prepare": "fixture retention",
                       "retention": "fixture broker", "operator": "[09/10"}[failure]
        assert next_action not in log


def test_subprocess_streaming_heartbeat_arguments_and_exit_code(tmp_path, shell):
    child = tmp_path / "child with spaces.py"
    expected = ["two words", 'a"quote', "trailing\\", "", "semi; dollar$ tick`", "中文"]
    child.write_text(
        "import json, sys, time\n"
        "print(json.dumps(sys.argv[1:], ensure_ascii=True), flush=True)\n"
        "print('diagnostic from stderr', file=sys.stderr, flush=True)\n"
        "time.sleep(10.5)\n"
        "print('final output', flush=True)\n"
        "sys.exit(7)\n", encoding="utf-8",
    )
    log = tmp_path / "startup.log"
    runner = tmp_path / "runner.ps1"
    arguments = ", ".join(literal(value) for value in [str(child), *expected])
    runner.write_text(f"""
$ErrorActionPreference = 'Stop'
. {literal(Path('scripts/startup_console.ps1').resolve())}
Initialize-StartupConsole -LogPath {literal(log)} -StageCount 1 -NoColor -NoProgress
Start-StartupStage 'Silent fixture'
Invoke-StartupProcess -FilePath {literal(sys.executable)} -ArgumentList @({arguments}) -Activity 'Awaiting fixture'
if ($LASTEXITCODE -ne 7) {{ throw "Lost exit code: $LASTEXITCODE" }}
Complete-StartupStage -Status ERROR -Message 'Expected failure'
Close-StartupConsole
""", encoding="utf-8-sig")
    result = run_script(shell, runner)
    assert result.returncode == 0, result.stdout + result.stderr
    text = log.read_text(encoding="utf-8")
    assert json.dumps(expected, ensure_ascii=True) in text
    assert "[STDERR]" in text and "diagnostic from stderr" in text
    assert "final output" in text
    assert text.count("[WAIT ") >= 2  # Start plus a heartbeat during a silent command.
    assert "Awaiting fixture" in text
    assert "\x1b" not in text and "\r" not in text


def test_progress_cleanup_and_failed_process_creation(tmp_path, shell):
    runner = tmp_path / "progress.ps1"
    runner.write_text(f"""
$ErrorActionPreference = 'Stop'
. {literal(Path('scripts/startup_console.ps1').resolve())}
Initialize-StartupConsole -LogPath {literal(tmp_path / 'startup.log')} -StageCount 2 -NoColor
$script:StartupConsole.Progress = $true
$script:updates = @()
function Write-Progress {{
    param($Id, $ParentId, $Activity, $Status, $PercentComplete, [switch]$Completed)
    $script:updates += @{{ Id = $Id; Percent = $PercentComplete; Done = [bool]$Completed }}
}}
Start-StartupStage 'Skipped fixture'
Complete-StartupStage -Status SKIP
Start-StartupStage 'Missing executable'
$caught = $false
try {{ Invoke-StartupProcess -FilePath 'nonexistent-startup-fixture-executable' }}
catch {{ $caught = $true; Complete-StartupStage -Status ERROR -Message $_.Exception.Message }}
finally {{ Close-StartupConsole }}
if (-not $caught) {{ throw 'Missing executable unexpectedly passed' }}
if (-not ($script:updates | Where-Object {{ $_.Id -eq 70 -and $_.Percent -eq 50 }})) {{ throw 'Stage progress missing' }}
if (-not ($script:updates | Where-Object {{ $_.Id -eq 70 -and $_.Done }})) {{ throw 'Progress not cleared' }}
""", encoding="utf-8")
    result = run_script(shell, runner)
    assert result.returncode == 0, result.stdout + result.stderr


def test_detached_child_cannot_hold_launcher_output_open(tmp_path, shell):
    child = tmp_path / "detach.py"
    child.write_text(
        "import subprocess, sys\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)'])\n"
        "for i in range(200):\n"
        "    print(f'out-{i}')\n"
        "    print(f'err-{i}', file=sys.stderr)\n", encoding="utf-8",
    )
    log = tmp_path / "startup.log"
    runner = tmp_path / "detach.ps1"
    runner.write_text(f"""
$ErrorActionPreference = 'Stop'
. {literal(Path('scripts/startup_console.ps1').resolve())}
Initialize-StartupConsole -LogPath {literal(log)} -StageCount 1 -NoColor -NoProgress
Start-StartupStage 'Detached pipe fixture'
$timer = [Diagnostics.Stopwatch]::StartNew()
Invoke-StartupProcess -FilePath {literal(sys.executable)} -ArgumentList @({literal(child)})
if ($timer.Elapsed.TotalSeconds -ge 5) {{ throw 'Waited for the detached child' }}
if ($LASTEXITCODE -ne 0) {{ throw 'Lost launcher exit code' }}
Complete-StartupStage
Close-StartupConsole
""", encoding="utf-8")
    result = run_script(shell, runner)
    assert result.returncode == 0, result.stdout + result.stderr
    text = log.read_text(encoding="utf-8")
    assert "out-199" in text and "err-199" in text
