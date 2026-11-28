"""Repeat the affected random suites on the unchanged urllib3 base."""
import json
from pathlib import Path

from run_validation_study import run_case, write_json


root = Path(__file__).resolve().parent
out = root / "extension-urllib3"
code = root / "clean-validation/writing-bundle/REPRO/code"
results = {}
for name, seed in (("mutant-01", 13), ("mutant-09", 6)):
    label = f"random-{name}-{seed}"
    draw = json.loads((out / label / "suite.json").read_text())["tests"]
    results[label] = run_case(code, out / f"control-base-{label}", draw)
    write_json(out / "random-base-checks.json", results)
