"""Measure local selector stages and summarize completed validation runs."""
import difflib
import json
import sqlite3
import statistics
from pathlib import Path
from time import perf_counter_ns

root = Path(__file__).resolve().parent
bundle = root / "writing-bundle"
repro = bundle / "REPRO"
code = repro / "code"
pool_file = bundle / "DATA/results/urllib3-pool-2640.json"
db_file = root / "runs/urllib3-coverage-3/.coverage"
targets = json.loads((code / "manifest.portable.json").read_text(encoding="utf-8"))["variants"]
profile = []
generated = root / "local-selections" / "profile-output"
generated.mkdir(exist_ok=True)
for trial in range(21):
    for variant, meta in targets.items():
        start = perf_counter_ns()
        source = f"urllib3/util/{meta['module']}.py"
        original = (repro / "repos/urllib3/src" / source).read_text(encoding="utf-8").splitlines()
        modified = (code / meta["file"]).read_text(encoding="utf-8").splitlines()
        changed = [i + 1 for kind, a, b, _, _ in difflib.SequenceMatcher(None, original, modified, autojunk=False).get_opcodes()
                   if kind != "equal" for i in range(a, b)]
        if len(changed) != 1:
            raise ValueError(f"{variant}: expected one changed base line, got {changed}")
        line = changed[0]
        diff_end = perf_counter_ns()
        with sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True) as db:
            records = db.execute(
                "SELECT context.context, line_bits.numbits FROM line_bits "
                "JOIN context ON context.id=line_bits.context_id "
                "JOIN file ON file.id=line_bits.file_id WHERE file.path = ?",
                (f"/work/repo/src/{source}",),
            ).fetchall()
        db.close()
        query_end = perf_counter_ns()
        pool = set(json.loads(pool_file.read_text(encoding="utf-8"))["tests"])
        nodes = sorted({context.rsplit("|", 1)[0] for context, bits in records
                        if len(bits) > line // 8 and bits[line // 8] & (1 << (line % 8))}
                       & pool)
        payload = json.dumps({"tests": nodes})
        (generated / f"{variant}.json").write_text(payload, encoding="utf-8")
        end = perf_counter_ns()
        expected = json.loads((root / "local-selections/map-3" / f"{variant}.json").read_text(encoding="utf-8"))
        if json.loads(payload)["tests"] != expected:
            raise ValueError(f"{variant}: derived tests differ from verified local selection")
        profile.append({"variant": variant, "trial": trial, "line": line,
                        "diff_ms": (diff_end - start) / 1e6,
                        "query_ms": (query_end - diff_end) / 1e6,
                        "list_ms": (end - query_end) / 1e6,
                        "total_ms": (end - start) / 1e6})
(root / "selection-cost-profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")

recorded = json.loads((root / "selection-runs/results.json").read_text())
file_runs = json.loads((root / "file-baseline-runs/results.json").read_text())
summary = []
for variant in targets:
    selected = next(r for r in recorded if r["variant"] == variant and r["kind"] == "selected")
    random = [r for r in recorded if r["variant"] == variant and r["kind"].startswith("random")]
    file_run = next(r for r in file_runs if r["variant"] == variant)
    timing = [r for r in profile if r["variant"] == variant and r["trial"] > 0]
    stage = {k: statistics.median(r[k] for r in timing) for k in ("diff_ms", "query_ms", "list_ms", "total_ms")}
    deadline = selected["seconds"] + stage["total_ms"] / 1000
    summary.append({"variant": variant, "selector_ms": stage, "line_run": selected,
                    "file_run": file_run, "warm_line_deadline_s": deadline,
                    "random_detected": sum(r["detected"] for r in random),
                    "random_completed_by_deadline": sum(r["seconds"] <= deadline for r in random),
                    "random_detected_by_deadline": sum(r["detected"] and r["seconds"] <= deadline for r in random),
                    "file_completed_by_deadline": file_run["seconds"] <= deadline})
(root / "selection-cost-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
for row in summary:
    print(row["variant"], round(row["selector_ms"]["total_ms"], 3),
          round(row["line_run"]["seconds"], 2), row["file_run"]["nodes"],
          round(row["file_run"]["seconds"], 2), row["random_detected_by_deadline"])
