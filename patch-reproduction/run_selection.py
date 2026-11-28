import json
import argparse
import random
import subprocess
import time
import zlib
from pathlib import Path

base = Path(__file__).resolve().parent
bundle = base / "writing-bundle"
code = bundle / "REPRO" / "code"
parser = argparse.ArgumentParser()
parser.add_argument("--file-baseline", action="store_true")
options = parser.parse_args()
out = base / ("file-baseline-runs" if options.file_baseline else "selection-runs")
pool = json.loads((bundle / "DATA" / "results" / "urllib3-pool-2640.json").read_text(encoding="utf-8"))["tests"]
manifest = json.loads((code / "manifest.portable.json").read_text(encoding="utf-8"))["variants"]
all_results = []
for variant, mutation in manifest.items():
    selected = json.loads((code / "urllib3-selections" / f"{variant}.json").read_text(encoding="utf-8"))
    cases = [("selected", selected)]
    for seed in range(5):
        generator = random.Random(zlib.crc32(variant.encode("utf-8")) ^ seed)
        cases.append((f"random-{seed}", generator.sample(pool, len(selected))))
    if options.file_baseline:
        files = {node.split("::", 1)[0] for node in selected}
        cases = [("coverage-file", [node for node in pool if node.split("::", 1)[0] in files])]
    for kind, nodes in cases:
        label = f"{variant}-{kind}"
        directory = out / label
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "suite.json").write_text(json.dumps({"tests": nodes}), encoding="utf-8")
        script = ("set -e; rm /work/repo/test/test_retry.py; test ! -e /work/repo/.git; "
                  "export PYTHONPATH=/work/repo/src:/agent E18_SUITE_SELECTION=/suite/suite.json "
                  "SWE_CAPTURE_COLLECTION=/results/collection.json SWE_CAPTURE_REPORTS=/results/reports.json "
                  "PYTHONDONTWRITEBYTECODE=1; exec python -m pytest -q -o addopts= -p no:cacheprovider "
                  "-p experiments.decisive.suite_plugin -p experiments.decisive.swe_pytest_capture --timeout=15 test")
        command = ["docker", "run", "--rm", "--network", "none", "--add-host", "localhost.:::1",
                   "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256",
                   "--memory", "2g", "--cpus", "2",
                   "--mount", f"type=bind,source={code / 'plugin'},target=/agent,readonly",
                   "--mount", f"type=bind,source={directory / 'suite.json'},target=/suite/suite.json,readonly",
                   "--mount", f"type=bind,source={directory},target=/results",
                   "--mount", f"type=bind,source={code / mutation['file']},target=/work/repo/src/urllib3/util/{mutation['module']}.py,readonly",
                   "--entrypoint", "/bin/sh", "agentdrift-urllib3-optional-pilot:local", "-c", script]
        start = time.monotonic()
        with (directory / "output.log").open("wb") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        elapsed = time.monotonic() - start
        report_path = directory / "reports.json"
        if result.returncode not in (0, 1) or not report_path.exists():
            raise SystemExit(f"Invalid run {label}, exit {result.returncode}; see {directory / 'output.log'}")
        reports = json.loads(report_path.read_text(encoding="utf-8"))
        failed = sorted({r["nodeid"] for r in reports if r["outcome"] == "failed" and not r["wasxfail"] and r["phase"] == "call"})
        row = {"variant": variant, "kind": kind, "nodes": len(nodes), "seconds": elapsed,
               "detected": bool(failed), "failures": failed, "exit_code": result.returncode}
        (directory / "result.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
        all_results.append(row)
        print(label, row["detected"], round(row["seconds"], 2), flush=True)
out.joinpath("results.json").write_text(json.dumps(all_results, indent=2), encoding="utf-8")
