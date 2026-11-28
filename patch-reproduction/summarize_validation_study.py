"""Build manuscript table inputs from a completed validation study."""
import argparse
from itertools import permutations
import json
from pathlib import Path
from statistics import median


def summarize(run_dir):
    batch = json.loads((run_dir / "batch.json").read_text(encoding="utf-8"))
    deadline = json.loads((run_dir / "deadline.json").read_text(encoding="utf-8"))
    protocol = json.loads((run_dir / "protocol.json").read_text(encoding="utf-8"))
    variants = batch["variants"]
    if list(variants) != protocol["candidate_order"] or len(variants) != 6:
        raise ValueError("Incomplete or out-of-order batch data")
    map_time = batch["build"]["seconds"]
    if batch["build"]["exit_code"] != 0:
        raise ValueError("Coverage build did not succeed")
    if not all(row[k]["first_failure_s"] is not None for row in variants.values() for k in ("full", "line")):
        raise ValueError("Full and line strategies must detect the same six batch variants for this comparison")

    def prefixes(order):
        selected, full = map_time, 0.0
        results = []
        for k, name in enumerate(order, 1):
            row = variants[name]
            selected += row["lookup_s"] + row["line"]["seconds"]
            full += row["full"]["seconds"]
            results.append({"k": k, "variant": name, "selected_s": selected, "full_s": full,
                            "delta_s": full - selected})
        return results

    prefix = prefixes(variants)
    savings = [next((r["k"] for r in prefixes(order) if r["delta_s"] > 0), None)
               for order in permutations(variants)]
    order_counts = {str(k): savings.count(k) for k in sorted({x for x in savings if x is not None})}
    if None in savings:
        order_counts["never"] = savings.count(None)

    early_full, early_warm = 0.0, 0.0
    early_prefix = []
    for k, (name, row) in enumerate(variants.items(), 1):
        for method in ("full", "line"):
            if not 0 <= row[method]["first_failure_s"] <= row[method]["seconds"]:
                raise ValueError(f"Invalid first-failure timestamp: {name}, {method}")
        early_full += row["full"]["first_failure_s"]
        early_warm += row["lookup_s"] + row["line"]["first_failure_s"]
        early_prefix.append({"k": k, "variant": name, "full_s": early_full,
                             "fresh_map_s": map_time + early_warm, "existing_map_s": early_warm})

    expected = {(name, method) for name in variants
                for method in ("line", "file", *(f"random-{s}" for s in protocol["seed_indices"]))}
    observed = {(item["variant"], item["strategy"]) for item in deadline}
    if len(deadline) != len(expected) or expected != observed:
        raise ValueError("Incomplete or duplicate fixed-deadline outcomes")
    counts = {}
    for strategy in ("line", "file", "random"):
        rows = [r for r in deadline if r["strategy"].split("-", 1)[0] == strategy]
        hits = [r["first_failure_s"] for r in rows if r["first_failure_s"] is not None]
        if any(x > protocol["deadline_s"] for x in hits):
            raise ValueError("Failure marker exceeded the fixed deadline")
        completed = [r for r in rows if not r["timed_out"]]
        counts[strategy] = {"trials": len(rows), "hits": len(hits),
                            "completed": len(completed), "hits_in_completed": sum(r["first_failure_s"] is not None for r in completed),
                            "median_first_failure_s": median(hits) if hits else None}
    return {"deadline_s": protocol["deadline_s"], "deadline_counts": counts,
            "build_s": map_time, "prefix": prefix, "order_crossover_counts": order_counts,
            "early_rejection_prefix": early_prefix}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run_directory", type=Path)
    args = cli.parse_args()
    data = summarize(args.run_directory)
    encoded = json.dumps(data, indent=2)
    (args.run_directory / "summary.json").write_text(encoded, encoding="utf-8")
    print(encoded)
