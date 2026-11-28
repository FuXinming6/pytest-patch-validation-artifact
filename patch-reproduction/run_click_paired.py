"""Measure Click's matched run-to-completion strategies with an offline study image."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import sqlite3
import subprocess
from time import perf_counter

from run_validation_study import write_json


ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT / "clean-validation/writing-bundle/REPRO"
REPO = BUNDLE / "repos/click"
CODE = BUNDLE / "code"
IMAGE = "sha256:a54519eb9fb8f7a5a666d817b0e41a577c33b2ed9dd6889136555cd70ed194fc"
VARIANTS = {"showdefault": ("core", 3632), "splitopt": ("parser", 115)}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(folder, variant=None, selected=None, *, build=False, repository=REPO,
        expected_exit=None, extra_pytest_args=()):
    folder.mkdir()
    command = [
        "docker", "run", "--rm", "--network", "none", "--cpus", "2", "--memory", "2g",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256",
        "-w", "/work/repo", "-e", "PYTHONPATH=/work/repo/src:/agent",
        "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "COVERAGE_FILE=/results/.coverage",
        "-e", "SWE_CAPTURE_COLLECTION=/results/collection.json",
        "-e", "SWE_CAPTURE_REPORTS=/results/reports.json",
    ]
    mounts = [
        (repository, "/work/repo", True),
        (CODE / "plugin", "/agent", True),
        (folder, "/results", False),
    ]
    pytest_args = [
        "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider",
        "-p", "experiments.decisive.swe_pytest_capture",
    ]
    pytest_args += ["--ignore=tests/test_utils/test_echo_via_pager.py", *extra_pytest_args]
    if variant:
        module, _ = VARIANTS[variant]
        mounts.append((CODE / f"click-mutants/mutant-{variant}.py", f"/work/repo/src/click/{module}.py", True))
    if selected is not None:
        write_json(folder / "suite.json", {"tests": selected})
        command += ["-e", "E18_SUITE_SELECTION=/results/suite.json"]
        pytest_args += ["-p", "experiments.decisive.suite_plugin"]
    if build:
        pytest_args += ["--cov=src/click", "--cov-context=test", "--cov-report="]
    for source, target, readonly in mounts:
        command += ["--mount", f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")]
    command += ["--entrypoint", "python", IMAGE, *pytest_args, "tests"]
    write_json(folder / "command.json", command)
    with (folder / "output.log").open("wb") as log:
        start = perf_counter()
        process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=420)
        seconds = perf_counter() - start
    expected = (0 if build else 1) if expected_exit is None else expected_exit
    if process.returncode != expected:
        raise RuntimeError(f"{folder}: unexpected exit {process.returncode}")
    pool = read_json(folder / "collection.json")
    reports = read_json(folder / "reports.json")
    if any(r["outcome"] == "failed" and r["phase"] != "call" for r in reports):
        raise RuntimeError(f"{folder}: setup or teardown failed")
    failures = [r["nodeid"] for r in reports
                if r["phase"] == "call" and r["outcome"] == "failed" and not r["wasxfail"]]
    if bool(failures) != bool(expected) or len(pool) != len(set(pool)):
        raise RuntimeError(f"{folder}: invalid collection or failure report")
    result = {"seconds": seconds, "exit_code": process.returncode, "nodes": len(pool), "failures": failures}
    write_json(folder / "result.json", result)
    print(folder.name, f"{seconds:.2f} s, {len(pool)} nodes, {len(failures)} failures", flush=True)
    return result, pool


def select(variant, pool, db_path):
    module, line = VARIANTS[variant]
    base = (REPO / f"src/click/{module}.py").read_text(encoding="utf-8").splitlines()
    mutant = (CODE / f"click-mutants/mutant-{variant}.py").read_text(encoding="utf-8").splitlines()
    if len(base) != len(mutant) or [i for i, pair in enumerate(zip(base, mutant), 1) if pair[0] != pair[1]] != [line]:
        raise RuntimeError(f"{variant}: patch differs from the planned line replacement")
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT DISTINCT context.context FROM arc "
            "JOIN context ON context.id=arc.context_id "
            "JOIN file ON file.id=arc.file_id WHERE file.path=? AND (arc.fromno=? OR arc.tono=?)",
            (f"/work/repo/src/click/{module}.py", line, line),
        ).fetchall()
    hits = {context.rsplit("|", 1)[0] for (context,) in rows}
    selected = [node for node in pool if node in hits]
    if not selected or len(selected) == len(pool):
        raise RuntimeError(f"{variant}: expected a nonempty proper subset")
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "extension-click")
    parser.add_argument("--reuse-built-map", action="store_true", help="Resume after the map build, before any pairs")
    args = parser.parse_args()
    out = args.output.resolve()
    orders = (("full", "selected"), ("selected", "full")) * 2
    protocol = {
        "orders": orders, "variants": VARIANTS, "image": IMAGE,
        "host": platform.platform(), "stop_rule": "run to completion",
        "docker_server": subprocess.check_output(
            ["docker", "version", "--format", "{{.Server.Version}}"], text=True
        ).strip(),
    }
    if args.reuse_built_map:
        if {item.name for item in out.iterdir()} != {"protocol.json", "map"} or read_json(out / "protocol.json") != json.loads(json.dumps(protocol)):
            raise RuntimeError("A matching design and completed map, with no candidate runs, are required")
        build = read_json(out / "map/result.json")
        pool = read_json(out / "map/collection.json")
    else:
        out.mkdir()
        write_json(out / "protocol.json", protocol)
        build, pool = run(out / "map", build=True)
    runs = {}
    for variant in VARIANTS:
        start = perf_counter()
        selected = select(variant, pool, out / "map/.coverage")
        lookup = perf_counter() - start
        write_json(out / f"{variant}-selection.json", selected)
        pairs = []
        for index, order in enumerate(orders, 1):
            pair = {}
            for strategy in order:
                suite = selected if strategy == "selected" else None
                result, collection = run(out / f"{variant}-{index}-{strategy}", variant, suite)
                if collection != (selected if suite is not None else pool):
                    raise RuntimeError(f"{variant}: collection differs from the planned ordered pool")
                pair[strategy] = result
            if not set(pair["selected"]["failures"]) <= set(pair["full"]["failures"]):
                raise RuntimeError(f"{variant}: selected failures absent from full run")
            pairs.append(pair)
        runs[variant] = {"lookup_seconds": lookup, "pairs": pairs}
    write_json(out / "summary.json", {"map": build, "variants": runs})


if __name__ == "__main__":
    main()
