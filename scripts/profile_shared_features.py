"""Read-only tracing and bounded-reuse trials on frozen, audited strategy inputs."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

from shared_feature_probe import FeatureProbe

REPO = Path(__file__).resolve().parents[1]
PUBLICATION = "5ea96d8aad342a04b98607865ac5ef57aed58730854654401cca408924a7f086"
OUTPUT = REPO / "var/maintenance/shared-feature-profile-20261118"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def peak_memory():
    if sys.platform != "win32":
        return None
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ["PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage"]]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.PeakWorkingSetSize


def load_inputs(root, count):
    from systematic_trading.research import usd_monitored as usd
    from systematic_trading.research.momentum_replay import checked_files
    usd.worker_init(str(root))
    expected, manifests = {}, {}
    for definition in usd._WORK["definitions"]:
        key = definition["key"]
        bundle = root / "bundles" / key
        checked_files(bundle, "manifest.json")
        expected[key] = json.loads((bundle / "decisions.json").read_text())
        manifests[key] = sha256(bundle / "manifest.json")
    days = sorted(set.intersection(*(set(values) for values in expected.values())))[-count:]
    if len(days) != count:
        raise ValueError("Insufficient common decision dates")
    return usd, expected, days, manifests


def worker(args):
    started = time.perf_counter()
    usd, expected, days, manifests = load_inputs(args.root, args.days)
    startup = time.perf_counter() - started
    probe = FeatureProbe(args.mode)
    # Warm imports/dispatch before measurements, equally for every mode.
    with probe.installed(), probe.decision(days[0]):
        usd.targets_worker(days[0], reuse_features=False)
    probe = FeatureProbe(args.mode)
    before_peak = peak_memory()
    outputs = []
    with probe.installed():
        started, cpu = time.perf_counter(), time.process_time()
        for day in days:
            with probe.decision(day):
                outputs.append(usd.targets_worker(day, reuse_features=False))
        wall, cpu = time.perf_counter() - started, time.process_time() - cpu
    cases = 0
    for day, values in outputs:
        for key, value in values.items():
            if value != expected[key][day]:
                raise AssertionError((args.mode, key, day))
            cases += 1
    result = dict(mode=args.mode, wall_seconds=wall, cpu_seconds=cpu, startup_seconds=startup,
                  peak_working_set_bytes=peak_memory(), peak_before_timing_bytes=before_peak,
                  identical_target_cases=cases, output_sha256=digest(outputs),
                  first_day=days[0], last_day=days[-1], probe=probe.report(),
                  input_manifest_sha256=sha256(args.root / "input_manifest.json"),
                  bundle_manifest_sha256=manifests,
                  script_sha256=sha256(Path(__file__)),
                  probe_sha256=sha256(Path(__file__).with_name("shared_feature_probe.py")))
    output = args.result or args.output / (args.mode + ".json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ["mode", "wall_seconds", "cpu_seconds", "identical_target_cases",
                                           "peak_working_set_bytes", "output_sha256"]}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO / "var/tracked_strategies" / PUBLICATION / "m1_14")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--mode", choices=["trace", "verify", "baseline", "technical", "shared"])
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if args.days < 1:
        raise ValueError("Days must be positive")
    if args.mode:
        worker(args)
        return
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, mode in enumerate(["verify", "baseline", "technical", "shared", "shared", "technical", "baseline"]):
        output = args.output / f"{index}-{mode}.json"
        subprocess.run([sys.executable, __file__, "--mode", mode, "--root", str(args.root.resolve()),
                        "--days", str(args.days), "--result", str(output.resolve())], cwd=REPO, check=True)
        rows.append(json.loads(output.read_text()))
    if len({r["output_sha256"] for r in rows}) != 1:
        raise AssertionError("Mode output hashes differ")
    means = {mode: statistics.mean(r["wall_seconds"] for r in rows if r["mode"] == mode)
             for mode in ["baseline", "technical", "shared"]}
    summary = dict(legs=rows, mean_wall_seconds=means,
                   elapsed_reduction={mode: 1 - means[mode] / means["baseline"] for mode in ["technical", "shared"]},
                   limits="Serial targets only; varying workstation load; no full-refresh or deployed speedup claim.")
    (args.output / "benchmark.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "legs"}), flush=True)


if __name__ == "__main__":
    main()
