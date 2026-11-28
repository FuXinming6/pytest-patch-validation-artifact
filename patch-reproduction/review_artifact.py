"""Rebuild submission results from the archived observations and run a Docker check."""
import argparse
from hashlib import file_digest
from itertools import combinations_with_replacement, product
import json
from math import floor
from pathlib import Path
from statistics import median
import subprocess
import sys
import tarfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
REPRO = ROOT / "patch-reproduction"
BUNDLE = REPRO / "clean-validation/writing-bundle"
EXTENSION = REPRO / "extension-urllib3"
PILOT_ID = "sha256:50a111af8b964d94493614d81ea9cc5539a1490f305a81419e0d91be46acd425"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def prepare(archive_dir, destination):
    manifest = read(archive_dir / "archives.json")
    for name, expected in manifest.items():
        archive = archive_dir / name
        with archive.open("rb") as stream:
            actual = file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch: {name}")
    destination.mkdir(parents=True)
    for name in manifest:
        with ZipFile(archive_dir / name) as archive:
            archive.extractall(destination)
    bundle_parent = destination / "patch-reproduction/clean-validation"
    with tarfile.open(destination / "writing-bundle.tar") as archive:
        archive.extractall(bundle_parent, filter="data")
    print(f"Verified and extracted both archives to {destination}")


def screen_then_full(runs):
    """Reconstruct queue costs when only candidates passing selection run the full suite."""
    by_round = {(run["round"], run["strategy"]): run for run in runs}
    totals, deltas, passing_shares = [], [], []
    for round_id in sorted({run["round"] for run in runs}):
        full = by_round[round_id, "full"]
        selected = by_round[round_id, "line"]
        full_candidates = {candidate["candidate"]: candidate for candidate in full["candidates"]}
        savings = {"pass": 0.0, "fail": 0.0}
        confirmation = 0.0
        for candidate in selected["candidates"]:
            baseline = full_candidates[candidate["candidate"]]
            if bool(baseline["failure"]) != bool(candidate["failure"]):
                raise ValueError("Two-stage reconstruction requires agreeing validation outcomes")
            gain = baseline["seconds"] - candidate["seconds"] - candidate["lookup_s"]
            if candidate["failure"]:
                savings["fail"] += gain
            else:
                confirmation += baseline["seconds"]
                savings["pass"] += gain
        total = selected["seconds"] + confirmation
        totals.append(total)
        deltas.append(total - full["seconds"])
        passing_shares.append(savings["pass"] / sum(savings.values()))
    return totals, deltas, passing_shares


def screen_confirm_pairs(runs):
    by_round = {(row["round"], row["strategy"]): row for row in runs}
    if len(runs) != 8 or len(by_round) != 8:
        raise ValueError("Expected four paired screening and confirmation rounds")
    full_times, screening_times = [], []
    for index in range(1, 5):
        full = by_round[index, "full"]
        screening = by_round[index, "screen-confirm"]
        statuses = [[bool(row["failure"]) for row in run["candidates"]] for run in (full, screening)]
        if statuses[0] != statuses[1] or statuses[0].count(False) != 3 or statuses[0].count(True) != 3:
            raise ValueError(f"Validation outcomes disagree in round {index}")
        for candidate in screening["candidates"]:
            if candidate["failure"]:
                if "confirmation" in candidate:
                    raise ValueError("Rejected candidate ran confirmation")
            elif candidate["confirmation"]["exit_code"] != 0:
                raise ValueError("Passing control failed confirmation")
        full_times.append(full["seconds"])
        screening_times.append(screening["seconds"])
    return full_times, screening_times


def screen_confirm_components(runs):
    screen_confirm_pairs(runs)
    by_round = {(row["round"], row["strategy"]): row for row in runs}
    components = []
    for index in range(1, 5):
        baseline = by_round[index, "full"]["candidates"]
        two_stage = by_round[index, "screen-confirm"]["candidates"]
        rejected = sum(row["seconds"] for row in baseline if row["failure"])
        screening = sum(row["seconds"] for row in two_stage)
        confirmation = sum(row["confirmation"]["seconds"] for row in two_stage if not row["failure"])
        components.append({"screening": screening, "confirmation": confirmation,
                           "direct_failed": rejected, "screen_minus_rejected": screening - rejected})
    return components


def click_paired_metrics(summary):
    build = summary["map"]
    if build["exit_code"] or build["failures"] or build["seconds"] <= 0:
        raise ValueError("Expected a successful Click map build")
    variants = {}
    for name, result in summary["variants"].items():
        pairs = result["pairs"]
        if len(pairs) != 4:
            raise ValueError(f"Expected four Click pairs: {name}")
        full, selected = (tuple(pair[strategy] for pair in pairs) for strategy in ("full", "selected"))
        for runs in (full, selected):
            first = runs[0]
            if any(row["exit_code"] != 1 or row["nodes"] != first["nodes"]
                   or set(row["failures"]) != set(first["failures"]) for row in runs):
                raise ValueError(f"Unexpected differences across Click repeats: {name}")
        if (full[0]["nodes"] != build["nodes"] or selected[0]["nodes"] >= full[0]["nodes"]
                or not set(selected[0]["failures"]) <= set(full[0]["failures"])):
            raise ValueError(f"Expected matched Click pool and reproduced failures: {name}")
        lookup = result["lookup_seconds"]
        gains = [direct["seconds"] - subset["seconds"] - lookup
                 for direct, subset in zip(full, selected, strict=True)]
        gain = median(gains)
        variants[name] = {
            "full": median(row["seconds"] for row in full),
            "selected": median(row["seconds"] for row in selected),
            "full_failures": len(full[0]["failures"]),
            "selected_failures": len(selected[0]["failures"]),
            "nodes": selected[0]["nodes"],
            "gain": gain,
            "threshold": first_saving_batch(build["seconds"], gain),
            "pair_gains": gains,
            "wins": sum(value > 0 for value in gains),
            "lookup": lookup,
        }
    return {"build_seconds": build["seconds"], "pool": build["nodes"], "variants": variants}


def first_saving_batch(build, gain):
    return floor(build / gain) + 1 if gain > 0 else None


def amortization_scenarios(click):
    # These series are the unpaired first-host receipts transcribed in writing-bundle/PAPER/DATA.md, T1.
    builds = (234.00, 200.44, 204.87)
    full = (63.60, 63.79, 63.09)
    runs = read(BUNDLE / "DATA/results/urllib3-selection.json")
    selected = tuple(row["wall_s"] for row in runs if row["label"].startswith("sel-"))
    if len(selected) != 6:
        raise ValueError("Expected six first-host urllib3 selected candidate times")
    scenarios = [(name, (click["build_seconds"],), tuple(row["pair_gains"]), row["threshold"])
                 for name, row in click["variants"].items()]
    used = median(full) - median(selected)
    rows = [("urllib3 (host 1)", builds, tuple(f - s for f, s in product(full, selected)),
             first_saving_batch(median(builds), used)), *(
        (f"Click {name} (host 2)", map_times, gains, reference)
        for name, map_times, gains, reference in scenarios
    )]
    return [
        {
            "name": name, "builds": map_times, "gains": gains, "reference": reference,
            "thresholds": sorted({first_saving_batch(build, gain) for build, gain in product(map_times, gains)},
                                 key=lambda value: (value is None, value)),
        }
        for name, map_times, gains, reference in rows
    ]


def passing_queue_sensitivity(reference, observed, protocol):
    full, screened = screen_confirm_pairs(reference)
    replay_deltas = {p: [] for p in range(1, 6)}
    observed_by_round = {(row["round"], row["strategy"]): row for row in observed}
    reference_by_round = {(row["round"], row["strategy"]): row["candidates"] for row in reference}
    if len(observed) != 4 or len(observed_by_round) != 4:
        raise ValueError("Expected one paired run at each of two passing proportions")
    for index, (labels, order) in enumerate(protocol["paired_queues"], 1):
        if [row["strategy"] for row in observed if row["round"] == index] != order:
            raise ValueError(f"Strategy execution order mismatch in sensitivity pair {index}")
        expected = sum(label.startswith("green:") for label in labels)
        if expected != (1, 5)[index - 1]:
            raise ValueError("Expected sensitivity queues to contain one and five passes")
        for strategy in order:
            run = observed_by_round[index, strategy]
            if [row["candidate"] for row in run["candidates"]] != labels:
                raise ValueError("Passing sensitivity queue differs from the planned order")
            for row in run["candidates"]:
                passing = row["candidate"].startswith("green:")
                should_confirm = passing and strategy == "screen-confirm"
                if (bool(row["failure"]) == passing or ("confirmation" in row) != should_confirm
                        or (should_confirm and row["confirmation"]["exit_code"] != 0)):
                    raise ValueError("Passing sensitivity strategy did not preserve candidate outcomes")
    for index in range(1, 5):
        baseline = {row["candidate"]: row for row in reference_by_round[index, "full"]}
        two_stage = reference_by_round[index, "screen-confirm"]
        deltas = {True: [], False: []}
        for result in two_stage:
            label = result["candidate"]
            seconds = result["seconds"] + result["lookup_s"] + result.get("confirmation", {}).get("seconds", 0)
            deltas[not result["failure"]].append(seconds - baseline[label]["seconds"])
        for passes, values in replay_deltas.items():
            for passing, failing in product(combinations_with_replacement(deltas[True], passes),
                                            combinations_with_replacement(deltas[False], 6 - passes)):
                values.append(sum(passing) + sum(failing))
    rows = []
    for passes, replay in replay_deltas.items():
        direct_times, two_stage_times = [], []
        if passes == 3:
            direct_times, two_stage_times = full, screened
        elif passes in (1, 5):
            index = 1 if passes == 1 else 2
            direct_times = [observed_by_round[index, "full"]["seconds"]]
            two_stage_times = [observed_by_round[index, "screen-confirm"]["seconds"]]
        rows.append({
            "passes": passes, "replay_n": len(replay), "replay_median": median(replay),
            "replay_min": min(replay), "replay_max": max(replay),
            "full": direct_times, "screen_confirm": two_stage_times,
            "measured_deltas": [two - direct for direct, two in zip(direct_times, two_stage_times, strict=True)],
        })
    return rows


def verify_screen_confirm_receipts(runs, directory, pool, call_failures):
    for trial in runs:
        for position, candidate in enumerate(trial["candidates"], 1):
            name = f"r{trial['round']}-{trial['strategy']}-{position}"
            receipt = directory / name
            result = read(receipt / "result.json")
            if (result["seconds"] != candidate["seconds"]
                    or call_failures(receipt / "reports.json") != set(candidate["failure"])):
                raise ValueError(f"Screening receipt mismatch: {receipt}")
            suite = pool if trial["strategy"] == "full" else read(directory / f"{name}-selection.json")
            if (read(receipt / "suite.json")["tests"] != suite
                    or "--maxfail=1" not in read(receipt / "command.json")[-1]):
                raise ValueError(f"Unexpected suite or stopping rule: {receipt}")
            confirmation = directory / f"{name}-confirm"
            if "confirmation" in candidate:
                if (read(confirmation / "result.json") != candidate["confirmation"]
                        or call_failures(confirmation / "reports.json")
                        or read(confirmation / "suite.json")["tests"] != pool):
                    raise ValueError(f"Confirmation receipt mismatch: {confirmation}")
            elif confirmation.exists():
                raise ValueError(f"Unexpected confirmation: {confirmation}")


def report():
    sys.path.insert(0, str(ROOT))
    from plot_patch_validation_figures import read_results
    from summarize_extension import call_failures, summarize

    original, _ = read_results(ROOT / "writing-bundle.tar")
    extension = json.loads(json.dumps(summarize()))
    reference = read(EXTENSION / "analysis.json")
    if extension != reference:
        raise ValueError("Rebuilt extension summary differs from archived analysis.json")
    click = REPRO / "extension-click"
    if (click / "summary.json").is_file():
        summary = read(click / "summary.json")
        if read(click / "map/result.json") != summary["map"]:
            raise ValueError("Click map receipt mismatch")
        pool = read(click / "map/collection.json")
        for name, variant in summary["variants"].items():
            selected = read(click / f"{name}-selection.json")
            for index, pair in enumerate(variant["pairs"], 1):
                for strategy, result in pair.items():
                    receipt = click / f"{name}-{index}-{strategy}"
                    if (read(receipt / "result.json") != result
                            or read(receipt / "collection.json") != (pool if strategy == "full" else selected)
                            or call_failures(receipt / "reports.json") != set(result["failures"])):
                        raise ValueError(f"Click paired receipt mismatch: {receipt}")
        click_metrics = click_paired_metrics(summary)
        print("RQ4: paired Click completion", click_metrics)
        print("RQ4: completion crossover scenarios", amortization_scenarios(click_metrics))
    click_upstream = REPRO / "extension-upstream-click"
    if (click_upstream / "summary.json").is_file():
        summary = read(click_upstream / "summary.json")
        selected = read(click_upstream / "selection.json")
        pool = read(click_upstream / "base-full/collection.json")
        nodes_by_file = selected["by_file"]
        union = set().union(*nodes_by_file.values())
        if (selected["tests"] != [node for node in pool if node in union]
                or summary["per_file_nodes"] != {path: len(nodes) for path, nodes in nodes_by_file.items()}
                or set(summary["base"]["failures"]) != set(summary["map"]["failures"])
                or not set(summary["base_selected"]["failures"]) <= set(summary["base"]["failures"])
                or summary["fixed"]["failures"] or summary["fixed_selected"]["failures"]):
            raise ValueError("Upstream Click selection or regression outcome mismatch")
        for label in ("base-full", "base-map", "base-selected", "fixed-full", "fixed-selected"):
            directory = click_upstream / label
            result = summary[{"base-full": "base", "base-map": "map", "base-selected": "base_selected",
                              "fixed-full": "fixed", "fixed-selected": "fixed_selected"}[label]]
            if (read(directory / "result.json") != result
                    or call_failures(directory / "reports.json") != set(result["failures"])
                    or read(directory / "collection.json") != (selected["tests"] if label.endswith("-selected") else pool)):
                raise ValueError(f"Upstream Click receipt mismatch: {directory}")
        print("Upstream Click case: completion")
        for label in ("base", "base_selected", "fixed", "fixed_selected"):
            result = summary[label]
            print(label, result["nodes"], len(result["failures"]), f'{result["seconds"]:.2f} s')
    print("File budgets: budget, original, new, all executed, fixed-trace replay")
    for tier in (10, 25, 50, 75):
        groups = original[tier]
        hits = sum(all(row["detected"] for row in rows) for rows in groups.values())
        new = extension["additional_budget_groups"].get(str(tier), {})
        added_hits, added_n = new.get("hits", 0), new.get("groups", 0)
        replay = extension["file_trace_replay"][str(tier)]
        added = f"{added_hits}/{added_n}" if added_n else "-"
        print(f"{tier:>2}% {hits}/{len(groups)} {added} "
              f"{hits + added_hits}/{len(groups) + added_n} {replay['all_detected']}/{len(replay['groups'])}")

    queue = EXTENSION / "fail-fast-queue"
    summary = read(queue / "summary.json")
    times = {"full": [], "line": []}
    for trial in summary["runs"]:
        strategy = trial["strategy"]
        for position, candidate in enumerate(trial["candidates"], 1):
            run = queue / f"r{trial['round']}-{strategy}-{position}"
            result = read(run / "result.json")
            failures = call_failures(run / "reports.json")
            if (result["seconds"] != candidate["seconds"] or failures != set(candidate["failure"])
                    or len(failures) != int(not candidate["candidate"].startswith("green:"))):
                raise ValueError(f"Early-stop receipt mismatch: {run}")
            command = read(run / "command.json")
            stopped = "stopping after 1 failures" in (run / "output.log").read_text(encoding="utf-8")
            if "--maxfail=1" not in command[-1] or stopped != bool(failures):
                raise ValueError(f"Unexpected pytest stopping record: {run}")
        times[strategy].append(trial["seconds"])
    if len(times["full"]) != 4 or len(times["line"]) != 4:
        raise ValueError("Expected four paired early-stop rounds")
    print("RQ4: whole-queue wall times (s)")
    for strategy, values in times.items():
        print(strategy, ", ".join(f"{seconds:.2f}" for seconds in values), f"median {median(values):.2f}")
    build = read(REPRO / "clean-validation/runs/batch.json")["build"]["seconds"]
    if build != summary["historical_map_seconds"]:
        raise ValueError("Map-build receipt mismatch")
    print(f"Historical build {build:.2f}; reuse median plus historical build {median(times['line']) + build:.2f}")
    totals, deltas, _ = screen_then_full(summary["runs"])
    print(f"Reconstructed screening plus full confirmation median {median(totals):.2f} s; "
          f"paired differences {min(deltas):.2f} to {max(deltas):.2f} s")
    screening_path = EXTENSION / "screen-confirm-queue"
    if (screening_path / "summary.json").is_file():
        runs = read(screening_path / "summary.json")["runs"]
        full, screening = screen_confirm_pairs(runs)
        pool = read(BUNDLE / "DATA/results/urllib3-pool-2640.json")["tests"]
        verify_screen_confirm_receipts(runs, screening_path, pool, call_failures)
        print(f"Executed paired comparison: full median {median(full):.2f} s; "
              f"screening and confirmation median {median(screening):.2f} s")
        for index, row in enumerate(screen_confirm_components(runs), 1):
            print(f"Round {index} components (s):", {key: round(value, 2) for key, value in row.items()})
        sensitivity = EXTENSION / "passing-sensitivity"
        if (sensitivity / "summary.json").is_file():
            observed = read(sensitivity / "summary.json")["runs"]
            protocol = read(sensitivity / "protocol.json")
            print("RQ4: passing proportions")
            result = passing_queue_sensitivity(runs, observed, protocol)
            verify_screen_confirm_receipts(observed, sensitivity, pool, call_failures)
            for row in result:
                print(row)


def smoke(output):
    from run_validation_study import PILOT, run_case
    from summarize_extension import call_failures

    image = BUNDLE / "REPRO/images/urllib3-optional-pilot.tar"
    subprocess.run(["docker", "load", "-i", str(image)], check=True)
    actual = subprocess.check_output(["docker", "image", "inspect", PILOT, "--format", "{{.Id}}"], text=True).strip()
    if actual != PILOT_ID:
        raise ValueError(f"Unexpected Docker image: {actual}")
    code = BUNDLE / "REPRO/code"
    variant = "mutant-09"
    nodes = read(code / f"urllib3-selections/{variant}.json")
    mutation = read(code / "manifest.portable.json")["variants"][variant]
    observed = run_case(code, output, nodes, mutation, fail_fast=True)
    failures = call_failures(output / "reports.json")
    expected = call_failures(REPRO / f"clean-validation/runs/batch-full-{variant}/reports.json")
    if observed["exit_code"] != 1 or len(failures) != 1 or not failures <= expected:
        raise ValueError(f"Smoke run did not expose the archived fault: {failures}")
    print(f"Smoke check confirmed {next(iter(failures))}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    setup = subcommands.add_parser("prepare")
    setup.add_argument("archive_dir", type=Path)
    setup.add_argument("destination", type=Path)
    subcommands.add_parser("report")
    docker = subcommands.add_parser("smoke")
    docker.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.archive_dir.resolve(), args.destination.resolve())
    elif args.action == "report":
        report()
    else:
        smoke(args.output.resolve())
