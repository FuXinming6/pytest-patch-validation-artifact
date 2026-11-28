"""Summarize measured extension results and a separate fixed-trace sensitivity check."""
import json
import math
from pathlib import Path
import random
import zlib


ROOT = Path(__file__).resolve().parent
OUT = ROOT / "extension-urllib3"
RUNS = ROOT / "clean-validation/runs"
BUNDLE = ROOT / "clean-validation/writing-bundle"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def wilson(hits, total):
    p = hits / total
    z = 1.95996398454
    center = p + z * z / (2 * total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    den = 1 + z * z / total
    return [max(0, (center - margin) / den), min(1, (center + margin) / den)]


def call_failures(path):
    return {row["nodeid"] for row in read(path)
            if row["phase"] == "call" and row["outcome"] == "failed" and not row["wasxfail"]}


def summarize():
    batch = read(RUNS / "batch.json")
    pool = read(BUNDLE / "DATA/results/urllib3-pool-2640.json")["tests"]
    variants = batch["variants"]
    failures = {}
    for name in variants:
        failures[name] = call_failures(RUNS / f"batch-full-{name}/reports.json")
        if not failures[name] or not failures[name] <= set(pool):
            raise ValueError(f"Invalid full-run failure set for {name}")
    rows = read(OUT / "random.json")
    controls = {}
    for name, batch_result in variants.items():
        selected = batch_result["line"]["nodes"]
        controls_for_name = [row for row in rows if row["variant"] == name]
        seeds = {row["seed_index"]: row["detected"] for row in controls_for_name}
        if len(seeds) != len(controls_for_name) or not set(seeds) <= set(range(20)):
            raise ValueError(f"Invalid random-control seed records for {name}")
        matched = 0
        hits = 0
        unconfirmed = 0
        for seed, result in seeds.items():
            sample = random.Random(zlib.crc32(name.encode()) ^ seed).sample(pool, selected)
            if seed >= 5:
                reported = call_failures(OUT / f"random-{name}-{seed}/reports.json")
                if bool(reported) != result:
                    raise ValueError(f"Summary disagrees with random-control reports for {name} seed {seed}")
                confirmed = bool(failures[name].intersection(reported))
                unconfirmed += result and not confirmed
                result = confirmed
            hits += result
            matched += result == bool(failures[name].intersection(sample))
        controls[name] = {"selected": selected, "full_failures": len(failures[name]),
                          "runs": len(seeds), "hits": hits, "wilson": wilson(hits, len(seeds)),
                          "trace_matches": matched,
                          "runs_with_unconfirmed_failure_only": unconfirmed,
                          "exact": 1 - math.comb(len(pool) - len(failures[name]), selected) /
                          math.comb(len(pool), selected)}
    green = read(OUT / "green.json")
    queue_order = ["green:mutant-01", "mutant-09", "green:retry-parse",
                   "mutant-10", "green:timeout-connect", "timeout-validate"]
    queue = [green[name[6:]] if name.startswith("green:") else variants[name] for name in queue_order]
    scenarios = {}
    for first in (False, True):
        label = "first_failure" if first else "completion"
        scenarios[label] = {}
        for strategy in ("line", "full"):
            def run_time(row):
                result = row[strategy]
                failure = result["first_failure_s"]
                return (failure if first and failure is not None else result["seconds"])

            warm = sum(run_time(row) + (row["lookup_s"] if strategy == "line" else 0) for row in queue)
            scenarios[label][strategy] = warm
        scenarios[label]["line_with_new_map"] = scenarios[label]["line"] + batch["build"]["seconds"]
    files = sorted({node.split("::", 1)[0] for node in pool})
    failed_files = {name: {n.split("::", 1)[0] for n in nodes} for name, nodes in failures.items()}
    replays = {}
    for tier, count in ((10, 3), (25, 8), (50, 15), (75, 22)):
        groups = []
        for seed in range(20):
            picked = sorted(random.Random(2026112700 + tier * 100 + seed).sample(files, count))
            hits = {name: bool(fset.intersection(picked)) for name, fset in failed_files.items()}
            groups.append({"seed": seed, "files": picked, "detected": hits})
        successes = sum(all(row["detected"].values()) for row in groups)
        replays[tier] = {"groups": groups, "all_detected": successes, "wilson": wilson(successes, len(groups))}
    measured = {}
    job_results = {}
    for path in sorted(OUT.glob("*budget-*/result.json")):
        label = path.parent.name.removeprefix("parallel-").split("-", 3)
        _, tier, seed, name = label
        result = read(path)
        if not result["timed_out"] and "Timeout (" in (path.parent / "output.log").read_text(encoding="utf-8"):
            raise ValueError(f"Pytest timeout in file-budget run {path.parent.name}")
        reported = call_failures(path.parent / "reports.json")
        detected = bool(failures[name].intersection(reported))
        key = (int(tier), int(seed), name)
        observed = (detected, result["nodes"])
        if key in job_results and job_results[key] != observed:
            raise ValueError(f"Disagreeing duplicate file-budget outcomes for {key}")
        job_results[key] = observed
    for tier in (50, 75):
        groups = []
        for seed in range(10):
            detections = {name: job_results[tier, seed, name]
                          for name in variants if (tier, seed, name) in job_results}
            if set(detections) == set(variants):
                nodes = {count for _, count in detections.values()}
                if len(nodes) != 1:
                    raise ValueError(f"Group membership sizes differ at {tier}% seed {seed}")
                actual = {name: detected for name, (detected, _) in detections.items()}
                groups.append({"seed": seed, "detected": all(actual.values()), "nodes": nodes.pop(),
                               "matches_trace": actual == replays[tier]["groups"][seed]["detected"]})
        if groups:
            measured[tier] = {"groups": len(groups), "hits": sum(row["detected"] for row in groups),
                              "agreement": sum(row["matches_trace"] for row in groups), "draws": groups}
    return {"controls": controls, "queue_order": queue_order, "map_seconds": batch["build"]["seconds"],
            "scenarios": scenarios, "file_trace_replay": replays, "additional_budget_groups": measured}


if __name__ == "__main__":
    (OUT / "analysis.json").write_text(json.dumps(summarize(), indent=2), encoding="utf-8")
