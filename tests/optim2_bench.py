"""在 OpticStudio 录制的同一起型和向导行上比较 rtc 局部、全局算法。

RTC_THREADS=3 uv run python tests/optim2_bench.py
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from optim2_truth import CASES, OUTPUT, SEARCH_SECONDS, retained
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

METHODS = ("dls_5", "dls_auto", "od_5", "hammer", "global", "escape")


def run(case, methods, cores, seconds):
    fixture = json.loads((OUTPUT / f"{case}.json").read_text(encoding="utf8"))
    results = {}
    with TemporaryDirectory(prefix="rtc-optim2-bench-") as folder:
        start = Path(folder) / "start.zmx"
        start.write_text(fixture["start"]["zmx"], encoding="utf-16")
        for method in methods:
            is_search = method in ("hammer", "global", "escape")
            if is_search and case not in ("sequential", "reflective"):
                continue
            work = Path(folder) / method
            work.mkdir()
            path = work / "work.zmx"
            path.write_bytes(start.read_bytes())
            backend = RtcBackend(None, standalone=True)
            try:
                try:
                    backend.load(path)
                except SaosError as exc:
                    if exc.code == ErrorCode.BACKEND_UNSUPPORTED:
                        return {"refusal": exc.message}
                    raise
                initial = backend.merit_value()
                started = time.monotonic()
                if is_search:
                    tool = backend.optimize_search(method, cores, max_seconds=seconds)
                else:
                    algorithm, cycles = method.split("_")
                    tool = backend.optimize(cycles, cores, max_seconds=30., algorithm=algorithm)
                elapsed = time.monotonic() - started
                row = {"elapsed_s": elapsed, "start_merit": initial, "merit": backend.merit_value(), "tool": tool}
                if is_search:
                    paths = sorted(work.glob("GLOPT_*.zmx")) if method != "hammer" else sorted(work.glob("*HAMMER.zmx"))
                    row["retained"] = retained(start, paths)
                results[method] = row
            finally:
                backend.close()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--methods", choices=METHODS, nargs="+", default=METHODS)
    parser.add_argument("--cores", type=int, default=3)
    parser.add_argument("--seconds", type=float, default=SEARCH_SECONDS)
    args = parser.parse_args()
    if not 1 <= args.cores <= 64 or not 0 < args.seconds <= 3600:
        parser.error("cores must be 1..64 and seconds must be in (0, 3600]")
    if unknown := set(args.cases)-set(CASES):
        parser.error(f"unknown cases {sorted(unknown)}; choose from {CASES}")
    for case in dict.fromkeys(args.cases or CASES):
        result = run(case, tuple(dict.fromkeys(args.methods)), args.cores, args.seconds)
        print(json.dumps({"case": case, "results": result}, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
