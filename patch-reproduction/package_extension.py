"""Package the extension evidence, plotting sources, and reproducibility instructions."""
import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


root = Path(__file__).resolve().parent.parent
repro = root / "patch-reproduction"
manuscript = root / "emse-manuscript"
run_directory = repro / "clean-validation/runs"
files = {
    root / "plot_patch_validation_figures.py",
    Path(__file__),
    manuscript / "build_manuscript.py",
    manuscript / "manuscript-source.md",
    *manuscript.glob("EMSE_*_Review12.docx"),
    repro / "EXTENSION_REPRODUCTION.md",
    repro / "review_artifact.py",
    *(repro / name for name in (
        "extend_urllib3.py", "summarize_extension.py", "verify_random_controls.py",
        "run_attrs_extension.py", "run_attrs_random.py", "run_validation_study.py", "deadline_observer.py",
        "measure_cold_map.py", "run_fail_fast_queue.py", "run_attrs_upstream.py", "run_click_paired.py",
        "run_click_upstream.py")),
    repro / "selection-runs/results.json",
    run_directory / "batch.json",
    run_directory / "summary.json",
    run_directory / "map/.coverage",
    *run_directory.glob("batch-full-*/reports.json"),
    *repro.glob("local-selections/map-3/*.json"),
    *repro.glob("extension-wheels/*.whl"),
    *manuscript.glob("figures/*.svg"),
    *manuscript.glob("figures/*.png"),
    manuscript / "figures/Fig5.eps",
}
click = repro / "extension-click"
if (click / "summary.json").is_file():
    files.update(p for p in click.rglob("*") if p.is_file())
upstream_click = repro / "extension-upstream-click"
if (upstream_click / "summary.json").is_file():
    unpacked = {"base-source", "fixed-source", "upstream-overlay"}
    files.update(p for p in upstream_click.rglob("*")
                 if p.is_file() and p.relative_to(upstream_click).parts[0] not in unpacked)
for dirname in ("extension-urllib3", "extension-attrs", "extension-upstream-attrs"):
    for path in (repro / dirname).rglob("*"):
        if (path.is_file() and "base-source" not in path.relative_to(repro).parts
                and (path.suffix in (".json", ".log", ".py", ".diff", ".tar") or path.name == ".coverage")):
            files.add(path)
pilot = repro / "pkg000-audit/coverage-pilot"
if (pilot / "summary.json").is_file():
    files.add(repro / "pkg000-audit/run_coverage_pilot.py")
    files.update((repro / "pkg000-audit/logs").glob("*-full.log"))
    files.update((repro / "pkg000-audit/verified-runs").glob("*/call-outcomes.json"))
    files.update(p for p in pilot.rglob("*") if p.name in ("summary.json", "suite.json", "reports.json",
                                                          "collection.json", "output.log", ".coverage", "record.json"))

# Exclude in-flight data so each included job has a complete result receipt.
def complete(path):
    rel = path.relative_to(repro) if path.is_relative_to(repro) else None
    if rel and len(rel.parts) >= 3 and rel.parts[0] in ("extension-urllib3", "extension-attrs"):
        if rel.parts[:2] == ("extension-urllib3", "passing-sensitivity"):
            # Include all protocol inputs and receipts after both pairs have completed.
            return passing_complete
        job = path.parent
        return (job.name in ("green-source", "fail-fast-queue", "screen-confirm-queue")
                or (job / "record.json").exists() or (job / "result.json").exists())
    return True


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--output", type=Path, default=manuscript / "patch-validation-extension.zip")
archive = parser.parse_args().output
summary = repro / "extension-urllib3/passing-sensitivity/summary.json"
passing_complete = summary.is_file() and len(json.loads(summary.read_text(encoding="utf-8"))["runs"]) == 4
with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=5) as zipped:
    for file in sorted(files):
        if complete(file):
            zipped.write(file, file.relative_to(root).as_posix())
    zipped.write(repro / "attrs-25.3.0/LICENSE", "patch-reproduction/extension-attrs/ATTRS-LICENSE")
with ZipFile(archive) as zipped:
    invalid = zipped.testzip()
    if invalid:
        raise RuntimeError(f"Archive failed CRC verification on {invalid}")
    print(len(zipped.namelist()), "verified entries", archive)
