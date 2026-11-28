"""Extend the seeded urllib3 controls and run passing candidates on the same base."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import zlib

from run_validation_study import run_case, select_nodes, write_json

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument("--budget", action="store_true", help="Execute the 120 additional file-budget tests")
cli.add_argument("--budget-workers", type=int, default=1, help="Concurrent workers for additional budget detection")
args = cli.parse_args()
root = Path(__file__).resolve().parent
bundle = root / "clean-validation/writing-bundle"
reference = root / "clean-validation/runs"
repro = bundle / "REPRO"
code = repro / "code"
output = root / "extension-urllib3"
output.mkdir(exist_ok=True)
pool = json.loads((bundle / "DATA/results/urllib3-pool-2640.json").read_text())["tests"]
mutants = json.loads((code / "manifest.portable.json").read_text())["variants"]
hosts = json.loads((root / "selection-runs/results.json").read_text())


def run_once(label, nodes, mutation):
    folder = output / label
    result = folder / "result.json"
    if result.exists():
        return json.loads(result.read_text())
    return run_case(code, folder, nodes, mutation)


if args.budget:
    files = sorted({node.split("::", 1)[0] for node in pool})

    def budget_run(task):
        tier, count, seed, name, mutation = task
        label = f"budget-{tier}-{seed}-{name}"
        existing = output / label / "result.json"
        if args.budget_workers > 1 and not existing.exists():
            label = f"parallel-{label}"
        rng = random.Random(2026112700 + tier * 100 + seed)
        file_subset = set(rng.sample(files, count))
        nodes = [node for node in pool if node.split("::", 1)[0] in file_subset]
        return {"tier": tier, "seed_index": seed, "variant": name, **run_once(label, nodes, mutation)}

    tasks = [(tier, count, seed, name, mutation)
             for seed in range(10) for tier, count in ((50, 15), (75, 22))
             for name, mutation in mutants.items()]
    with ThreadPoolExecutor(max_workers=args.budget_workers) as executor:
        rows = []
        for row in executor.map(budget_run, tasks):
            rows.append(row)
            write_json(output / "budget-all.json", rows)
else:
    green_specs = [("mutant-01", 534), ("retry-parse", 362), ("timeout-connect", 243)]
    green = {}
    local = root / "local-selections/map-3"
    generated = output / "green-source"
    generated.mkdir(exist_ok=True)
    # A comment-only change at the corresponding base line creates a passing control.
    for name, line in green_specs:
        module = mutants[name]["module"]
        base = repro / "repos/urllib3/src/urllib3/util" / f"{module}.py"
        old = base.read_text(encoding="utf-8").splitlines(keepends=True)
        old[line - 1] = old[line - 1].rstrip("\r\n") + "  # validation control\n"
        candidate = generated / f"{name}.py"
        candidate.write_text("".join(old), encoding="utf-8")
        mutation = {"file": str(candidate.resolve()), "module": module}
        selected, lookup = select_nodes(repro, code, pool, reference / "map/.coverage",
                                        name, mutation, output / f"green-{name}-selection.json")
        if set(selected) != set(json.loads((local / f"{name}.json").read_text())):
            raise RuntimeError("Passing control must correspond to the same changed-line selection")
        line_run = run_once(f"green-{name}-line", selected, mutation)
        full_run = run_once(f"green-{name}-full", pool, mutation)
        if line_run["exit_code"] or full_run["exit_code"]:
            raise RuntimeError(f"{name} green control did not pass")
        green[name] = {"line": line_run, "full": full_run, "lookup_s": lookup}
        write_json(output / "green.json", green)
    rows = [{"variant": r["variant"], "seed_index": int(r["kind"].split("-")[-1]),
             "detected": r["detected"], "seconds": r["seconds"]}
            for r in hosts if r["kind"].startswith("random-")]
    jobs = [(name, seed) for name in mutants for seed in range(5, 20)]
    random.Random(20261127).shuffle(jobs)
    for name, seed in jobs:
        selected = json.loads((local / f"{name}.json").read_text())
        generator = random.Random(zlib.crc32(name.encode()) ^ seed)
        nodes = generator.sample(pool, len(selected))
        row = run_once(f"random-{name}-{seed}", nodes, mutants[name])
        rows.append({"variant": name, "seed_index": seed, "detected": row["first_failure_s"] is not None,
                     "seconds": row["seconds"]})
        write_json(output / "random.json", rows)
