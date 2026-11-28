"""Compare verified Linux page-cache states for a private copy of the coverage database."""
import ctypes
import json
import mmap
import os
from pathlib import Path
import random
import shutil
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns


SQL = (
    "SELECT context.context, line_bits.numbits FROM line_bits "
    "JOIN context ON context.id=line_bits.context_id JOIN file ON file.id=line_bits.file_id WHERE file.path=?"
)


def residency(path):
    pages = (path.stat().st_size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
    vector = (ctypes.c_ubyte * pages)()
    library = ctypes.CDLL(None, use_errno=True)
    library.mincore.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_ubyte))
    with path.open("rb") as data, mmap.mmap(data.fileno(), 0, access=mmap.ACCESS_COPY) as mapping:
        address = ctypes.addressof(ctypes.c_char.from_buffer(mapping))
        if library.mincore(address, len(mapping), vector):
            raise OSError(ctypes.get_errno(), "mincore failed")
    return sum((flag & 1) for flag in vector) / pages


def measure(database):
    records = []
    order_generator = random.Random(20261127)
    with database.open("rb") as stream:
        os.fsync(stream.fileno())
        for module in ("retry", "timeout"):
            source = f"/work/repo/src/urllib3/util/{module}.py"
            expected = None
            for trial in range(20):
                states = ["cold", "warm"]
                order_generator.shuffle(states)
                for state in states:
                    if state == "cold":
                        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
                    else:
                        database.read_bytes()
                    resident = residency(database)
                    if resident != (0 if state == "cold" else 1):
                        raise RuntimeError(f"{state} cache state not verified: {resident:.1%} resident")
                    start = perf_counter_ns()
                    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
                    rows = connection.execute(SQL, (source,)).fetchall()
                    connection.close()
                    elapsed = (perf_counter_ns() - start) / 1e6
                    if not rows:
                        raise RuntimeError(f"No coverage records for {source}")
                    if expected is not None and sorted(rows) != expected:
                        raise RuntimeError(f"{source}: cache state changed query results")
                    expected = sorted(rows)
                    records.append({"module": module, "trial": trial, "state": state,
                                    "resident_fraction_before_query": resident, "ms": elapsed})
    return records


if __name__ == "__main__":
    with TemporaryDirectory() as scratch:
        private = Path(scratch) / "coverage.sqlite"
        shutil.copyfile("/input/.coverage", private)
        records = measure(private)
    summary = {module: {state: median(row["ms"] for row in records
                                      if row["module"] == module and row["state"] == state)
                        for state in ("cold", "warm")} for module in ("retry", "timeout")}
    Path("/results/page-cache.json").write_text(
        json.dumps({"median_ms": summary, "records": records}, indent=2), encoding="utf-8")
    print(summary)
