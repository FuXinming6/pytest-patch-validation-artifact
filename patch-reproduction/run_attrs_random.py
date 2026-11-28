"""Execute twenty size-matched random controls per fixed attrs mutation."""
from concurrent.futures import ThreadPoolExecutor
import json
import random
import zlib

from run_attrs_extension import out, run, specs
from run_validation_study import write_json
from summarize_extension import wilson


def execute_variant(spec):
    name, module, *_ = spec
    row = variants[name]
    count = row["selected_count"]
    source = out / f"{name}.py"
    results = []
    for seed in range(20):
        nodes = random.Random(zlib.crc32(name.encode()) ^ seed).sample(pool, count)
        result = run(f"{name}-random-{seed}", source, module, suite=nodes)
        results.append(bool(result["failures"]))
    hits = sum(results)
    return name, {"detected": results, "hits": hits, "runs": len(results), "wilson": wilson(hits, len(results))}


if __name__ == "__main__":
    variants = {row["variant"]: row for row in json.loads((out / "summary.json").read_text())["variants"]}
    pool = json.loads((out / "base/collection.json").read_text())
    if len(variants) != len(specs):
        raise RuntimeError("Complete all planned attrs full/selected runs before starting random controls")
    summary = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        for name, result in executor.map(execute_variant, specs):
            summary[name] = result
            write_json(out / "random.json", summary)
