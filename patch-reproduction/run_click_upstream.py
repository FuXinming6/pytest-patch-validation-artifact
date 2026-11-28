"""Reproduce Click PR #2956 with a common upstream test tree on both source revisions."""

import argparse
from contextlib import closing
import difflib
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tarfile
from time import perf_counter

from run_click_paired import IMAGE, read_json, run
from run_validation_study import write_json


ROOT = Path(__file__).resolve().parent
GIT = ROOT / "upstream-click-2956"
BASE = "5c1239b0116b66492cdd0848144ab3c78a04495a"
FIX = "565f36d5bc4a15d304337b749e113fb4477b1843"
SOURCES = ("src/click/core.py", "src/click/types.py")
PYTEST_ARGS = ("-k", "not test_echo_via_pager", "-W", "ignore::pytest.PytestRemovedIn10Warning")


def git(*args):
    return subprocess.check_output(["git", "-C", str(GIT), *args])


def prepare(inputs):
    if inputs.exists():
        return
    if git("rev-parse", f"{FIX}^1").decode().strip() != BASE:
        raise RuntimeError("The fixed merge revision must have the pinned defective first parent")
    expected = git("diff", "--name-only", BASE, FIX, "--", "src").decode().splitlines()
    if tuple(expected) != SOURCES:
        raise RuntimeError("Unexpected production changes in the upstream repair")
    inputs.mkdir(parents=True)
    subprocess.run(["git", "-C", str(GIT), "archive", "--format=tar",
                    f"--output={inputs / 'base.tar'}", BASE], check=True)
    subprocess.run(["git", "-C", str(GIT), "archive", "--format=tar",
                    f"--output={inputs / 'fixed-tests-and-src.tar'}", FIX, "tests", *SOURCES], check=True)
    (inputs / "upstream.diff").write_bytes(git("diff", BASE, FIX, "--", "src", "tests"))
    write_json(inputs / "protocol.json", {
        "url": "https://github.com/pallets/click/pull/2956",
        "base": BASE, "fix": FIX, "sources": SOURCES, "image": IMAGE,
        "test_tree": FIX, "excluded": "test_echo_via_pager", "stop_rule": "run to completion",
        "pytest_args": PYTEST_ARGS,
        "selection": "Union of test contexts with arcs touching changed base lines in either production file. "
                     "Pure insertions use the adjacent base lines, where available.",
        "timed_orders": {"base": ["full", "selected"], "fixed": ["selected", "full"]},
    })


def unpack(archive_path, destination):
    with tarfile.open(archive_path) as archive:
        archive.extractall(destination, filter="data")


def source_trees(inputs, out):
    base = out / "base-source"
    fixed = out / "fixed-source"
    unpack(inputs / "base.tar", base)
    unpack(inputs / "base.tar", fixed)
    upstream = out / "upstream-overlay"
    unpack(inputs / "fixed-tests-and-src.tar", upstream)
    for target in (base, fixed):
        shutil.copytree(upstream / "tests", target / "tests", dirs_exist_ok=True)
    for path in SOURCES:
        shutil.copyfile(upstream / path, fixed / path)
    return base, fixed


def select(base, fixed, database, pool):
    lines_by_file = {}
    selected_by_file = {}
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        for path in SOURCES:
            before = (base / path).read_text(encoding="utf-8").splitlines()
            after = (fixed / path).read_text(encoding="utf-8").splitlines()
            edits = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
            lines = set()
            for kind, start, stop, _, _ in edits:
                if kind in ("replace", "delete"):
                    lines.update(range(start + 1, stop + 1))
                elif kind == "insert":
                    lines.update(i for i in (start, start + 1) if 1 <= i <= len(before))
            lines_by_file[path] = sorted(lines)
            rows = db.execute(
                "SELECT context.context, arc.fromno, arc.tono FROM arc "
                "JOIN context ON context.id=arc.context_id "
                "JOIN file ON file.id=arc.file_id WHERE file.path=?",
                (f"/work/repo/{path}",),
            ).fetchall()
            hits = {context.rsplit("|", 1)[0] for context, start, stop in rows if start in lines or stop in lines}
            selected_by_file[path] = [node for node in pool if node in hits]
    union = set().union(*selected_by_file.values())
    selected = [node for node in pool if node in union]
    if not 0 < len(selected) < len(pool) or any(not nodes for nodes in selected_by_file.values()):
        raise RuntimeError("Expected a nonempty proper subset with coverage from both files")
    return selected, lines_by_file, selected_by_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "extension-upstream-click")
    parser.add_argument("--inputs", type=Path, default=ROOT / "extension-upstream-click/inputs")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    inputs = args.inputs.resolve()
    prepare(inputs)
    if args.prepare_only:
        return
    out = args.output.resolve()
    out.mkdir(exist_ok=True)
    base, fixed = source_trees(inputs, out)
    protocol = read_json(inputs / "protocol.json")
    if protocol.get("pytest_args") != list(PYTEST_ARGS):
        raise RuntimeError("Archived pytest compatibility settings differ from the driver")
    options = {"extra_pytest_args": PYTEST_ARGS}
    defective, pool = run(out / "base-full", repository=base, expected_exit=1, **options)
    mapped, mapped_pool = run(out / "base-map", repository=base, build=True, expected_exit=1, **options)
    if pool != mapped_pool or set(defective["failures"]) != set(mapped["failures"]):
        raise RuntimeError("Instrumentation changed the defective baseline's outcomes")
    start = perf_counter()
    selection, lines, by_file = select(base, fixed, out / "base-map/.coverage", pool)
    lookup = perf_counter() - start
    write_json(out / "selection.json", {"tests": selection, "base_lines": lines, "by_file": by_file})
    defective_subset, base_selected_pool = run(out / "base-selected", selected=selection,
                                               repository=base, expected_exit=1, **options)
    repaired_subset, fixed_selected_pool = run(out / "fixed-selected", selected=selection,
                                               repository=fixed, expected_exit=0, **options)
    repaired, fixed_pool = run(out / "fixed-full", repository=fixed, expected_exit=0, **options)
    if fixed_pool != pool or base_selected_pool != selection or fixed_selected_pool != selection:
        raise RuntimeError("Expected identical ordered pools on both source versions")
    if not set(defective_subset["failures"]) <= set(defective["failures"]):
        raise RuntimeError("Selected failures did not reproduce in the full suite")
    write_json(out / "summary.json", {
        "base": defective, "base_selected": defective_subset, "map": mapped,
        "fixed": repaired, "fixed_selected": repaired_subset, "lookup_seconds": lookup,
        "per_file_nodes": {file: len(nodes) for file, nodes in by_file.items()},
    })


if __name__ == "__main__":
    main()
