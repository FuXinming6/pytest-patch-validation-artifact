"""Run a frozen six-variant exploratory replication on attrs 25.3.0."""
import json
import math
from pathlib import Path
import random
import sqlite3
import subprocess
import time
import zlib

from run_validation_study import write_json

root = Path(__file__).resolve().parent
repo = root / "attrs-25.3.0"
plugins = root / "writing-bundle/REPRO/code/plugin"
wheels = root / "extension-wheels"
out = root / "extension-attrs"
out.mkdir(exist_ok=True)
image = "sha256:e12fa39eccf239d47fc1c3a7d4a95cc26e58bb46e2e9d164fd5572ef8a356d23"
revision = "3dca08ce5bbe673d7df25f44f3dda92505d1043d"
specs = [
    ("optional-plain", "converters", "            if val is None:\n                return None\n            return converter(val)",
     "            if val is not None:\n                return None\n            return converter(val)"),
    ("default-factory", "converters", "            return default.factory()", "            return default"),
    ("truthy-on", "converters", '"yes", "y", "on", "1", 1', '"yes", "y", "off", "1", 1'),
    ("lt-boundary", "validators", 'return _NumberValidator(val, "<", operator.lt)',
     'return _NumberValidator(val, "<", operator.le)'),
    ("max-length", "validators", "if len(value) > self.max_length:", "if len(value) >= self.max_length:"),
    ("min-length", "validators", "if len(value) < self.min_length:", "if len(value) <= self.min_length:"),
]
actual = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
if actual != revision:
    raise RuntimeError(f"Expected attrs {revision}, got {actual}")
design = {"commit": revision, "variants": specs, "seeds": list(range(20)), "hypothesis_seed": 20261127}
design_path = out / "design.json"
if not design_path.is_file():
    write_json(design_path, design)
elif json.loads(design_path.read_text()) != json.loads(json.dumps(design)):
    raise RuntimeError("The stored attrs design differs from the frozen design")


def run(label, source=None, module=None, *, instrument=False, suite=None, repository=repo, destination=out):
    work = destination / label
    if (work / "record.json").is_file():
        return json.loads((work / "record.json").read_text())
    work.mkdir(exist_ok=True)
    cmd = ["docker", "run", "--rm", "--network", "none", "--cpus", "2", "--memory", "2g",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    mounts = [(repository, "/work/repo", True), (plugins, "/agent", True), (work, "/results", False),
              (wheels, "/wheels", True)]
    if source:
        mounts.append((source, f"/work/repo/src/attr/{module}.py", True))
    if suite is not None:
        write_json(work / "suite.json", {"tests": suite})
    for host, target, readonly in mounts:
        cmd.extend(["--mount", f"type=bind,source={host.resolve()},target={target}" + (",readonly" if readonly else "")])
    python_path = "/work/repo/src:/agent:" + ":".join("/wheels/" + p.name for p in sorted(wheels.glob("*.whl")))
    cmd += ["-w", "/work/repo", "-e", "PYTHONPATH=" + python_path,
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HYPOTHESIS_STORAGE_DIRECTORY=/tmp/hypothesis",
            "-e", "SWE_CAPTURE_REPORTS=/results/reports.json", "-e", "SWE_CAPTURE_COLLECTION=/results/collection.json",
            "-e", "COVERAGE_FILE=/results/.coverage", "-e", "E18_SUITE_SELECTION=/results/suite.json",
            "--entrypoint", "python", image, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider",
            "-p", "experiments.decisive.swe_pytest_capture", "--hypothesis-seed=20261127"]
    if suite is not None:
        cmd += ["-p", "experiments.decisive.suite_plugin"]
    if instrument:
        cmd += ["--cov=src/attr", "--cov=src/attrs", "--cov-context=test", "--cov-report=", "--cov-branch"]
    cmd += ["tests"]
    start = time.perf_counter()
    with (work / "output.log").open("wb") as log:
        completed = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    elapsed = time.perf_counter() - start
    if completed.returncode not in (0, 1):
        raise RuntimeError(f"Invalid run {label}: exit {completed.returncode}; see {work}")
    reports = json.loads((work / "reports.json").read_text())
    phases = [r["nodeid"] for r in reports if r["outcome"] == "failed" and r["phase"] != "call"]
    if phases:
        raise RuntimeError(f"Unexpected setup or teardown failures in {label}: {phases[:3]}")
    pool = json.loads((work / "collection.json").read_text())
    if suite is not None and set(pool) != set(suite):
        raise RuntimeError(f"{label} changed the requested test membership")
    failures = sorted({r["nodeid"] for r in reports if r["outcome"] == "failed" and r["phase"] == "call" and not r["wasxfail"]})
    if completed.returncode != bool(failures):
        raise RuntimeError(f"Unexpected exit result in {label}")
    record = {"seconds": elapsed, "nodes": len(pool), "failures": failures}
    write_json(work / "record.json", record)
    print(label, len(pool), len(failures), round(elapsed, 2), flush=True)
    return record


if __name__ == "__main__":
    base = run("base")
    if base["failures"]:
        raise RuntimeError("Clean baseline failed")
    mapped = run("coverage", instrument=True)
    pool = json.loads((out / "base/collection.json").read_text())
    mapped_pool = json.loads((out / "coverage/collection.json").read_text())
    if mapped["failures"] or mapped_pool != pool:
        raise RuntimeError("Instrumented baseline disagrees with full baseline")
    results = []
    for name, module, old, new in specs:
        text = (repo / "src/attr" / f"{module}.py").read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise RuntimeError(f"{name} mutation does not identify a unique source occurrence")
        offset = text.index(old)
        # Compare text lines so an unchanged prefix within a multiline match is not charged.
        line = text.count("\n", 0, offset) + 1 + next(i for i, (a, b) in enumerate(zip(old.splitlines(), new.splitlines())) if a != b)
        variant_path = out / f"{name}.py"
        variant_path.write_text(text.replace(old, new), encoding="utf-8")
        with sqlite3.connect(out / "coverage/.coverage") as db:
            coverage = db.execute(
                "select context.context, arc.fromno, arc.tono from arc "
                "join context on context.id=arc.context_id join file on file.id=arc.file_id where file.path=?",
                (f"/work/repo/src/attr/{module}.py",),
            ).fetchall()
        coverage_nodes = {ctx.rsplit("|", 1)[0] for ctx, begin, end in coverage if line in (begin, end)}
        selected = [n for n in pool if n in coverage_nodes]
        full = run(f"{name}-full", variant_path, module)
        line_run = run(f"{name}-selected", variant_path, module, suite=selected) if selected else None
        fails = set(full["failures"])
        draws = []
        for seed in range(20):
            rng = random.Random(zlib.crc32(name.encode()) ^ seed)
            drawn = rng.sample(pool, len(selected))
            draws.append(bool(set(drawn) & fails))
        miss = math.prod((len(pool) - len(fails) - i) / (len(pool) - i) for i in range(len(selected))) if len(pool) - len(fails) >= len(selected) else 0
        results.append({"variant": name, "changed_line": line, "full": full, "selected_count": len(selected),
                        "selected": line_run, "random_trace_replay": draws, "random_exact_probability": 1 - miss})
        write_json(out / "summary.json", {"baseline": base, "map": mapped, "variants": results})
