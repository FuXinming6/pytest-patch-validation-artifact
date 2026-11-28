"""Run the paired batch and fixed deadline experiments from an extracted bundle."""
import argparse
import difflib
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import time
import uuid
import zlib


PILOT = "agentdrift-urllib3-optional-pilot:local"
COVERAGE = "agentdrift-urllib3-coverage:local"
DEADLINE = 15.0


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def run_case(code, folder, nodes, mutation=None, *, coverage=False, deadline=None, fail_fast=False):
    folder.mkdir()
    write_json(folder / "suite.json", {"tests": nodes})
    observer = Path(__file__).with_name("deadline_observer.py")
    name = "patch-validation-" + uuid.uuid4().hex[:12]
    command = ["docker", "run", "--rm", "--name", name, "--network", "none",
               "--add-host", "localhost.:::1", "--cap-drop", "ALL", "--security-opt",
               "no-new-privileges", "--pids-limit", "256", "--memory", "2g", "--cpus", "2"]
    for src, target, readonly in [
        (code / "plugin", "/agent", True), (observer, "/deadline_observer.py", True),
        (folder / "suite.json", "/suite/suite.json", True), (folder, "/results", False),
    ]:
        command.extend(["--mount", f"type=bind,source={src},target={target}" + (",readonly" if readonly else "")])
    if mutation:
        command += ["--mount", f"type=bind,source={code / mutation['file']},target=/work/repo/src/urllib3/util/{mutation['module']}.py,readonly"]
    script = (
        "set -e; rm /work/repo/test/test_retry.py; test ! -e /work/repo/.git; cd /work/repo; "
        "export PYTHONPATH=/work/repo/src:/agent:/ E18_SUITE_SELECTION=/suite/suite.json "
        "SWE_CAPTURE_COLLECTION=/results/collection.json SWE_CAPTURE_REPORTS=/results/reports.json "
        "PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE=/results/.coverage; "
        "exec python -m pytest -q -o addopts= -p no:cacheprovider "
        "-p experiments.decisive.suite_plugin -p experiments.decisive.swe_pytest_capture "
        "-p deadline_observer --timeout=15 "
        + ("--maxfail=1 " if fail_fast else "")
        + ("--cov=src/urllib3 --cov-context=test --cov-report= " if coverage else "") + "test"
    )
    command += ["--entrypoint", "/bin/sh", COVERAGE if coverage else PILOT, "-c", script]
    write_json(folder / "command.json", command)
    marker = folder / "first-failure"
    first_failure = None
    timed_out = False
    with (folder / "output.log").open("wb") as log:
        start = time.perf_counter()
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        while True:
            exit_code = process.poll()
            elapsed = time.perf_counter() - start
            if first_failure is None and (deadline is None or elapsed <= deadline) and marker.exists():
                first_failure = elapsed
            if exit_code is not None or (deadline is not None and elapsed >= deadline):
                timed_out = deadline is not None and (exit_code is None or elapsed > deadline)
                break
            time.sleep(0.02)
        if exit_code is None:
            stopped = subprocess.run(["docker", "rm", "-f", name], stdout=log, stderr=subprocess.STDOUT)
            if stopped.returncode and process.poll() is None:
                raise RuntimeError(f"Could not remove timed-out container {name}; see {folder}")
            exit_code = process.wait(timeout=30)
    if not timed_out:
        report_file = folder / "reports.json"
        if exit_code not in (0, 1) or not report_file.exists():
            raise RuntimeError(f"Invalid run {folder}, exit {exit_code}")
        reports = json.loads(report_file.read_text(encoding="utf-8"))
        if any(r["outcome"] == "failed" and r["phase"] != "call" for r in reports):
            raise RuntimeError(f"Unexpected test setup or teardown failure: {folder}")
        reported = any(r["outcome"] == "failed" and not r["wasxfail"] and r["phase"] == "call" for r in reports)
        if reported != (first_failure is not None) or exit_code != int(reported):
            raise RuntimeError(f"Failure marker disagrees with pytest reports: {folder}")
    if coverage and (exit_code != 0 or not (folder / ".coverage").is_file()):
        raise RuntimeError(f"Failed to build and persist coverage database: {folder}")
    result = {"nodes": len(nodes), "seconds": elapsed, "first_failure_s": first_failure,
              "timed_out": timed_out, "exit_code": exit_code}
    write_json(folder / "result.json", result)
    print(folder.name, result, flush=True)
    return result


def select_nodes(repro, code, pool, database, variant, mutation, destination):
    start = time.perf_counter()
    source = f"urllib3/util/{mutation['module']}.py"
    old = (repro / "repos/urllib3/src" / source).read_text(encoding="utf-8").splitlines()
    new = (code / mutation["file"]).read_text(encoding="utf-8").splitlines()
    edits = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    lines = [i + 1 for kind, a, b, _, _ in edits if kind != "equal" for i in range(a, b)]
    if len(lines) != 1:
        raise RuntimeError(f"{variant}: expected exactly one changed base line")
    line = lines[0]
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT context.context, line_bits.numbits FROM line_bits "
            "JOIN context ON context.id=line_bits.context_id "
            "JOIN file ON file.id=line_bits.file_id WHERE file.path = ?",
            (f"/work/repo/src/{source}",),
        ).fetchall()
    finally:
        db.close()
    hits = {context.rsplit("|", 1)[0] for context, bits in rows
            if len(bits) > line // 8 and bits[line // 8] & (1 << (line % 8))}
    nodes = [node for node in pool if node in hits]
    write_json(destination, nodes)
    elapsed = time.perf_counter() - start
    reference = set(json.loads((code / "urllib3-selections" / f"{variant}.json").read_text(encoding="utf-8")))
    if set(nodes) != reference:
        raise RuntimeError(f"{variant}: newly generated selection differs from the archived test set")
    return nodes, elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="Extracted writing-bundle directory")
    parser.add_argument("output", type=Path, help="New output directory")
    args = parser.parse_args()
    bundle, out = args.bundle.resolve(), args.output.resolve()
    out.mkdir()
    repro = bundle / "REPRO"
    code = repro / "code"
    pool = json.loads((bundle / "DATA/results/urllib3-pool-2640.json").read_text(encoding="utf-8"))["tests"]
    mutants = json.loads((code / "manifest.portable.json").read_text(encoding="utf-8"))["variants"]
    order = list(mutants)
    write_json(out / "protocol.json", {"deadline_s": DEADLINE, "seed_indices": list(range(5)),
               "candidate_order": order, "deadline_shuffle_seed": 20261127, "docker_network": "none",
               "cpu_limit": 2, "memory_limit": "2g"})
    build = run_case(code, out / "map", pool, coverage=True)
    batch = {}
    selected_nodes = {}
    for variant in order:
        nodes, lookup = select_nodes(repro, code, pool, out / "map/.coverage", variant,
                                    mutants[variant], out / f"{variant}-selected.json")
        line_run = run_case(code, out / f"batch-line-{variant}", nodes, mutants[variant])
        batch[variant] = {"lookup_s": lookup, "line": line_run}
        selected_nodes[variant] = nodes
    for variant in order:
        batch[variant]["full"] = run_case(code, out / f"batch-full-{variant}", pool, mutants[variant])
    write_json(out / "batch.json", {"build": build, "variants": batch})
    tasks = []
    for variant in order:
        selected = selected_nodes[variant]
        files = {node.split("::", 1)[0] for node in selected}
        expanded = [node for node in pool if node.split("::", 1)[0] in files]
        tasks += [(variant, "line", selected), (variant, "file", expanded)]
        for seed in range(5):
            generator = random.Random(zlib.crc32(variant.encode("utf-8")) ^ seed)
            tasks.append((variant, f"random-{seed}", generator.sample(pool, len(selected))))
    random.Random(20261127).shuffle(tasks)
    deadline_results = []
    for variant, strategy, nodes in tasks:
        row = run_case(code, out / f"deadline-{variant}-{strategy}", nodes, mutants[variant], deadline=DEADLINE)
        deadline_results.append({"variant": variant, "strategy": strategy, **row})
        write_json(out / "deadline.json", deadline_results)


if __name__ == "__main__":
    main()
