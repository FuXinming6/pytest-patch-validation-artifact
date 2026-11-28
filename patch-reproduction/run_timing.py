import json
import subprocess
import time
from pathlib import Path

root = Path(__file__).resolve().parent / "writing-bundle"
repro = root / "REPRO"
out = Path(__file__).resolve().parent / "runs"
out.mkdir(exist_ok=True)

for repo in ("click", "werkzeug", "urllib3"):
    for coverage in (False, True):
        for repetition in range(1, 4):
            label = f"{repo}-{'coverage' if coverage else 'full'}-{repetition}"
            run_dir = out / label
            run_dir.mkdir(exist_ok=True)
            image = {"click": "agentdrift-urllib3-coverage:local",
                     "werkzeug": "agentdrift-werkzeug-measure:local",
                     "urllib3": "agentdrift-urllib3-coverage:local" if coverage else "agentdrift-urllib3-optional-pilot:local"}[repo]
            cmd = ["docker", "run", "--rm", "--network", "none", "--memory", "2g", "--cpus", "2",
                   "--mount", f"type=bind,source={repro / 'repos' / repo},target=/work/repo,readonly",
                   "--mount", f"type=bind,source={run_dir},target=/results",
                   "-w", "/work/repo", "-e", "PYTHONDONTWRITEBYTECODE=1"]
            if repo == "urllib3":
                cmd += ["--add-host", "localhost.:::1",
                        "--mount", f"type=bind,source={repro / 'code' / 'plugin'},target=/agent,readonly",
                        "--mount", f"type=bind,source={root / 'DATA' / 'results' / 'urllib3-pool-2640.json'},target=/suite/suite.json,readonly",
                        "-e", "PYTHONPATH=/work/repo/src:/agent", "-e", "E18_SUITE_SELECTION=/suite/suite.json",
                        "-e", "SWE_CAPTURE_COLLECTION=/results/collection.json", "-e", "SWE_CAPTURE_REPORTS=/results/reports.json"]
                args = ["-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider",
                        "-p", "experiments.decisive.suite_plugin", "-p", "experiments.decisive.swe_pytest_capture", "--timeout=15"]
            else:
                cmd += ["-e", "PYTHONPATH=/work/repo/src"]
                args = ["-m", "pytest", "-q", "-p", "no:cacheprovider"]
                args += ["--ignore=tests/test_utils/test_echo_via_pager.py"] if repo == "click" else ["-m", "not dev_server"]
            if coverage:
                cmd += ["-e", "COVERAGE_FILE=/results/.coverage"]
                args += [f"--cov=src/{repo}", "--cov-context=test", "--cov-report="]
            args += ["test" if repo == "urllib3" else "tests"]
            cmd += ["--entrypoint", "python", image, *args]
            print(label, "starting", flush=True)
            start = time.monotonic()
            with (run_dir / "output.log").open("wb") as log:
                result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
            record = {"label": label, "seconds": time.monotonic() - start, "exit_code": result.returncode}
            (run_dir / "result.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
            print(record, flush=True)
            if result.returncode:
                raise SystemExit(f"Run failed, inspect {run_dir / 'output.log'}")
            if coverage and not (run_dir / ".coverage").exists():
                raise SystemExit(f"No persisted coverage database in {run_dir}")
