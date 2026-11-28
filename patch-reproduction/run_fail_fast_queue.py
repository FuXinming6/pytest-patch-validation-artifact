"""Execute paired serial pytest --maxfail=1 queues with three passing controls."""
import argparse
import difflib
import json
from pathlib import Path
from time import perf_counter

from run_validation_study import run_case, select_nodes, write_json


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen-confirm", action="store_true",
                        help="Compare direct full-suite early stopping with screen then confirm")
    parser.add_argument("--sensitivity", action="store_true",
                        help="Execute matched 1/6 and 5/6 passing queues with the screen-confirm policy")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    bundle = root / "clean-validation/writing-bundle"
    repro = bundle / "REPRO"
    code = repro / "code"
    inputs = root / "extension-urllib3"
    out = inputs / ("passing-sensitivity" if args.sensitivity
                    else "screen-confirm-queue" if args.screen_confirm else "fail-fast-queue")
    out.mkdir()
    pool = read(bundle / "DATA/results/urllib3-pool-2640.json")["tests"]
    mutants = read(code / "manifest.portable.json")["variants"]
    design = read(inputs / "analysis.json")
    queue = design["queue_order"]
    db = root / "clean-validation/runs/map/.coverage"
    alternative = "screen-confirm" if args.screen_confirm or args.sensitivity else "line"
    order = [("full", alternative), (alternative, "full")]
    rounds = [(queue, strategies) for strategies in order * 2]
    if args.sensitivity:
        sites = [label.split(":")[-1] for label in queue]
        low = [f"green:{name}" if index == 0 else name for index, name in enumerate(sites)]
        high = [name if index == 0 else f"green:{name}" for index, name in enumerate(sites)]
        rounds = list(zip((low, high), order, strict=True))
        controls = out / "controls"
        controls.mkdir()
        for name in sites:
            mutation = mutants[name]
            base = repro / "repos/urllib3/src/urllib3/util" / f"{mutation['module']}.py"
            lines = base.read_text(encoding="utf-8").splitlines()
            changed = (code / mutation["file"]).read_text(encoding="utf-8").splitlines()
            edits = difflib.SequenceMatcher(None, lines, changed, autojunk=False).get_opcodes()
            index, = [i for tag, a, b, _, _ in edits if tag != "equal" for i in range(a, b)]
            lines[index] += "  # passing timing control"
            source = "\n".join(lines) + "\n"
            compile(source, str(base), "exec")
            (controls / f"{name}.py").write_text(source, encoding="utf-8")
        write_json(out / "protocol.json", {
            "paired_queues": rounds, "pytest_maxfail": 1, "map": "existing", "nodes": len(pool),
        })
    else:
        controls = inputs / "green-source"
        write_json(out / "protocol.json", {"order": queue, "rounds": order * 2, "pytest_maxfail": 1})
    results = []
    for trial, (queue, strategies) in enumerate(rounds, 1):
        for strategy in strategies:
            start = perf_counter()
            candidates = []
            for i, label in enumerate(queue, 1):
                green = label.startswith("green:")
                name = label.split(":")[-1]
                mutation = dict(mutants[name])
                if green:
                    mutation["file"] = str(controls / f"{name}.py")
                folder = out / f"r{trial}-{strategy}-{i}"
                nodes = pool
                lookup = 0.0
                if strategy != "full":
                    nodes, lookup = select_nodes(
                        repro, code, pool, db, name, mutation, out / f"{folder.name}-selection.json"
                    )
                run = run_case(code, folder, nodes, mutation, fail_fast=True)
                reports = read(folder / "reports.json")
                failures = [row["nodeid"] for row in reports if row["phase"] == "call"
                            and row["outcome"] == "failed" and not row["wasxfail"]]
                if len(failures) != int(not green):
                    raise RuntimeError(f"{folder.name}: expected {int(not green)} unexpected call failures")
                if failures:
                    reference = read(root / "clean-validation/runs" / f"batch-full-{name}" / "reports.json")
                    confirmed = {row["nodeid"] for row in reference if row["phase"] == "call"
                                 and row["outcome"] == "failed" and not row["wasxfail"]}
                    if failures[0] not in confirmed:
                        raise RuntimeError(f"{folder.name}: unconfirmed failure {failures[0]}")
                record = {"candidate": label, "lookup_s": lookup, "failure": failures,
                          "calls": sum(row["phase"] == "call" for row in reports), **run}
                if strategy == "screen-confirm" and run["exit_code"] == 0:
                    confirmation = run_case(code, out / f"{folder.name}-confirm", pool, mutation, fail_fast=True)
                    if confirmation["exit_code"] != 0:
                        raise RuntimeError(f"{folder.name}: confirmation disagreed with passing control")
                    record["confirmation"] = confirmation
                candidates.append(record)
            results.append({"round": trial, "strategy": strategy,
                            "seconds": perf_counter() - start, "candidates": candidates})
            write_json(out / "summary.json", {"runs": results, "historical_map_seconds": design["map_seconds"]})


if __name__ == "__main__":
    main()
