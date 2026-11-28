import json
import sqlite3
from pathlib import Path

root = Path(__file__).resolve().parent
bundle = root / "writing-bundle"
code = bundle / "REPRO" / "code"
pool = set(json.loads((bundle / "DATA" / "results" / "urllib3-pool-2640.json").read_text())["tests"])
targets = {"mutant-01": ("retry", 534), "mutant-09": ("retry", 451),
           "mutant-10": ("retry", 511), "retry-parse": ("retry", 362),
           "timeout-connect": ("timeout", 243), "timeout-validate": ("timeout", 158)}
output = root / "local-selections"
output.mkdir(exist_ok=True)
comparisons = {}
for run in (1, 2, 3):
    conn = sqlite3.connect(f"file:{(root / 'runs' / f'urllib3-coverage-{run}' / '.coverage').as_posix()}?mode=ro", uri=True)
    comparisons[str(run)] = {}
    for name, (module, line) in targets.items():
        records = conn.execute(
            "select context.context, line_bits.numbits from line_bits "
            "join context on context.id=line_bits.context_id "
            "join file on file.id=line_bits.file_id where file.path like ?",
            (f"%/urllib3/util/{module}.py",),
        ).fetchall()
        if not records:
            raise ValueError(f"No coverage for {module}")
        hits = set()
        for context, bits in records:
            if len(bits) > line // 8 and bits[line // 8] & (1 << (line % 8)):
                node = context.rsplit("|", 1)[0]
                if node in pool:
                    hits.add(node)
        original = set(json.loads((code / "urllib3-selections" / f"{name}.json").read_text(encoding="utf-8")))
        if not hits:
            raise ValueError(f"No test contexts for {name}, run {run}")
        folder = output / f"map-{run}"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps(sorted(hits), indent=2), encoding="utf-8")
        comparisons[str(run)][name] = {
            "stored_count": len(original), "local_count": len(hits),
            "added": sorted(hits - original), "missing": sorted(original - hits),
        }
    conn.close()
(output / "comparison.json").write_text(json.dumps(comparisons, indent=2), encoding="utf-8")
for run, cases in comparisons.items():
    print("map", run)
    for name, row in cases.items():
        print(name, row["stored_count"], row["local_count"], "added", len(row["added"]), "missing", len(row["missing"]))
