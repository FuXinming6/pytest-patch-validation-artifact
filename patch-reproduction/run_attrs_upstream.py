"""Evaluate the first posted and final source revisions of attrs PR #1417."""
import json
from pathlib import Path
import sqlite3
import subprocess
import tarfile

from run_attrs_extension import run
from run_validation_study import write_json


ROOT = Path(__file__).resolve().parent
GIT = ROOT / "upstream-attrs-1417"
OUT = ROOT / "extension-upstream-attrs"
INPUTS = OUT / "inputs"
MODULE = "src/attr/_make.py"
TESTS = "tests/test_hooks.py"
FIRST = "805ab29f44d2663c3bca49879776ffed794eaeee"
FINAL = "017f9a984fab30fdf5774e966d481d4f49d07573"
PROBE = """
import attr


def test_field_transformer_iterator():
    @attr.s(auto_attribs=True, field_transformer=lambda cls, fields: iter(fields))
    class Example:
        value: int

    assert [field.name for field in attr.fields(Example)] == ["value"]
"""


def git(*args):
    return subprocess.check_output(["git", "-C", str(GIT), *args])


def prepare():
    INPUTS.mkdir(parents=True, exist_ok=True)
    base = git("rev-parse", f"{FIRST}^").decode().strip()
    subprocess.run(["git", "-C", str(GIT), "archive", "--format=tar",
                    f"--output={INPUTS / 'base.tar'}", base], check=True)
    for name, revision in (("first", FIRST), ("final", FINAL)):
        (INPUTS / f"{name}.py").write_bytes(git("show", f"{revision}:{MODULE}"))
        (INPUTS / f"{name}.diff").write_bytes(git("diff", base, revision, "--", MODULE))
    (INPUTS / "test_hooks.py").write_bytes(git("show", f"{FINAL}:{TESTS}"))
    (INPUTS / "test_iterator_probe.py").write_text(PROBE, encoding="utf-8")
    write_json(INPUTS / "protocol.json", {
        "issue": "https://github.com/python-attrs/attrs/issues/1416",
        "pull_request": "https://github.com/python-attrs/attrs/pull/1417",
        "base": base, "first": FIRST, "final": FINAL,
        "candidate_rule": "First posted revision and final reviewed revision, each applied to the same source base.",
        "map_rule": "For both versions use the executable base assignment immediately before the insertion point.",
        "test_rule": "Use the base tests, replacing test_hooks.py with its final upstream version and adding a separate iterator probe.",
    })


def main():
    if not (INPUTS / "protocol.json").exists():
        prepare()
    repo = OUT / "base-source"
    if not repo.exists():
        repo.mkdir()
        with tarfile.open(INPUTS / "base.tar") as archive:
            archive.extractall(repo, filter="data")
        (repo / TESTS).write_bytes((INPUTS / "test_hooks.py").read_bytes())
        (repo / "tests/test_iterator_probe.py").write_bytes((INPUTS / "test_iterator_probe.py").read_bytes())
    base = run("base-full", repository=repo, destination=OUT)
    mapped = run("base-map", instrument=True, repository=repo, destination=OUT)
    if mapped["nodes"] != base["nodes"] or mapped["failures"] != base["failures"]:
        raise RuntimeError("Instrumented baseline disagrees with uninstrumented baseline")
    anchor, = [i for i, text in enumerate((repo / MODULE).read_text(encoding="utf-8").splitlines(), 1)
               if text.strip() == "attrs = field_transformer(cls, attrs)"]
    with sqlite3.connect(OUT / "base-map/.coverage") as db:
        contexts = db.execute("select distinct context.context from arc "
                              "join context on arc.context_id=context.id join file on arc.file_id=file.id "
                              "where file.path=? and (arc.fromno=? or arc.tono=?)",
                              (f"/work/repo/{MODULE}", anchor, anchor)).fetchall()
    pool = json.loads((OUT / "base-map/collection.json").read_text())
    covered = {ctx.rsplit("|", 1)[0] for (ctx,) in contexts}
    selected = [node for node in pool if node in covered]
    if not selected:
        raise RuntimeError("The common changed-site selection is empty")
    results = {}
    for name in ("first", "final"):
        source = INPUTS / f"{name}.py"
        full = run(f"{name}-full", source, "_make", repository=repo, destination=OUT)
        subset = run(f"{name}-selected", source, "_make", suite=selected, repository=repo, destination=OUT)
        results[name] = {"full": full, "selected": subset,
                         "missed": sorted(set(full["failures"]) - set(subset["failures"])),
                         "additional": sorted(set(subset["failures"]) - set(full["failures"]))}
    write_json(OUT / "summary.json", {"base": base, "map": mapped, "anchor": anchor, "candidates": results})


if __name__ == "__main__":
    main()
