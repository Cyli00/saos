"""在同一份原生起型上运行 OpticStudio 优化器，保存评价函数、终点与公开工具的运行统计。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import numpy as np

from case_variants import base
from rtc.zmx import decode_zmx_bytes
from saos import prescription
from saos.backend.rtc import RtcBackend
from saos.backend.rtc_optim import variable_span
from saos.protocol import ErrorCode, SaosError

CASES = ("sequential", "reflective", "iris", "folded", "sequential_full", "sequential_full_solve", "reflective_full", "iris_full", "folded_full", "mixed", "non_sequential")
OUTPUT = Path(__file__).parent / "fixtures" / "rtc" / "optim2"
SEARCH_SECONDS = 8


def _prepare(zos, name):
    case = name.removesuffix("_solve").removesuffix("_full")
    raw = base(case)
    zos.build(prescription.normalize(raw))
    zos.merit_clear()
    if case == "non_sequential":
        settings = {"criterion": "RMS Spot Radius", "detector": 3, "minimum_flux": 0.1}
        zos.vary_object(None, 2, "Radius 1", True)
        zos.vary_object(None, 3, "z", True)
        keys = ["object.2.Radius 1", "object.3.z"]
    else:
        surfaces = raw["surfaces"]
        curved = [i for i, s in enumerate(surfaces, 1) if s.get("radius") not in (None, "inf", 0.)]
        last = next(i for i in range(len(surfaces), 0, -1) if surfaces[i-1].get("type") != "NonSequential")
        variables = [(curved[0], "radius"), (last, "thickness")]
        settings = {"type": "RMS", "data": "Spot Radius", "reference": "Centroid", "rings": 3, "arms": 6,
                    "assume_axial_symmetry": case != "folded"}
        if name == "sequential_full":
            variables = [(i, "radius") for i in curved] + [(i, "thickness") for i in range(1, last + 1)]
            settings.update(glass=[1., 10., 0.5], air=[0.5, 150., 0.5])
        elif name.endswith(("_full", "_full_solve")):
            variables = []
            for i, row in enumerate(surfaces, 1):
                candidates = []
                if i in curved:
                    candidates.append("radius")
                if row.get("thickness") not in (None, 0., "inf"):
                    candidates.append("thickness")
                if row.get("conic"):
                    candidates.append("conic")
                if row.get("type") == "EvenAspheric":
                    candidates.extend(key for key, value in row.get("params", {}).items() if value)
                variables.extend((i, param) for param in candidates if param not in row.get("solves", {}))
            if case == "sequential":
                settings.update(glass=[1., 10., 0.5], air=[0.5, 150., 0.5])
        for i, param in variables:
            zos.vary(i, param, True)
        keys = [f"{i}.{param}" for i, param in variables]
    zos.merit_wizard(settings)
    return keys, settings


def _snapshot(zos, path):
    merit = zos.merit_value()
    detector = None
    if str(zos.system.Mode) == "NonSequential":
        trace = zos.nsc_trace(split=False, scatter=False, polarization=False, seed=1, cores=3, max_seconds=10)
        if not trace["succeeded"]:
            raise RuntimeError(f"NSC detector measurement failed: {trace}")
        detector = zos.detector(3)
    zos.save_as(path)
    row = {"zmx": decode_zmx_bytes(path.read_bytes()).replace("\r\n", "\n"), "merit": merit}
    if detector is not None:
        row["detector"] = {k: detector[k] for k in ("hits", "power", "pixels")}
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(path)
        row["rtc_merit"] = backend.merit_value()
    except SaosError as exc:
        if exc.code != ErrorCode.BACKEND_UNSUPPORTED:
            raise
        row["rtc_refusal"] = exc.message
    finally:
        backend.close()
    return row


def retained(start, paths):
    """按起型变量尺度比较保存的镜头，最大归一化坐标差不超过 0.01 的计为同一解。"""
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(start)
        keys = backend.variables()
        spans = np.array([variable_span(backend, key) for key in keys])
        candidates = []
        for path in paths:
            backend.load(path)
            candidates.append({"x": [float(backend.get_param(k)) for k in keys], "merit": backend.merit_value()})
        unique = []
        for candidate in sorted(candidates, key=lambda c: c["merit"]):
            x = np.array(candidate["x"])
            if all(np.max(abs(x-y)/spans) > .01 for y in unique):
                unique.append(x)
        return {"keys": keys, "spans": spans.tolist(), "count": len(candidates), "distinct": len(unique), "candidates": candidates}
    finally:
        backend.close()


def _run(zos, method, directory):
    started = time.monotonic()
    if method in ("hammer", "global"):
        details = zos.optimize_search(method, cores=3, max_seconds=SEARCH_SECONDS)
    else:
        algorithm, cycles = method.split("_")
        details = zos.optimize(cycles, cores=3, algorithm=algorithm, max_seconds=30.)
    elapsed = time.monotonic() - started
    row = _snapshot(zos, directory / (method + ".zmx"))
    row.update(elapsed_s=elapsed, tool=details)
    if method in ("global", "hammer"):
        paths = sorted(directory.glob("GLOPT_*.zmx")) if method == "global" else [directory / "hammer.zmx"]
        row["retained"] = retained(directory / "start.zmx", paths)
    return row


def record(zos, names):
    names = tuple(dict.fromkeys(names or CASES))
    if unknown := set(names) - set(CASES):
        raise ValueError(f"unknown optim2 cases {sorted(unknown)}; choose from {CASES}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="rtc-optim2-") as folder:
        for name in names:
            work = Path(folder) / name
            work.mkdir()
            keys, settings = _prepare(zos, name)
            start = work / "start.zmx"
            captured = _snapshot(zos, start)
            print(f"{name} start {captured['merit']} / {captured.get('rtc_merit', 'refused')}", flush=True)
            result = {"case": name, "variables": keys, "settings": settings, "cores": 3, "start": captured, "runs": {}}
            methods = ["dls_5", "dls_auto", "od_5"]
            if name in ("sequential", "reflective"):
                methods.extend(("hammer", "global"))
            for method in methods:
                zos.load(start)
                row = _run(zos, method, work)
                result["runs"][method] = row
                print(f"{name} {method} {row['merit']:.10g} / {row.get('rtc_merit', 'refused')} in {row['elapsed_s']:.2f}s", flush=True)
            output = NamedTemporaryFile(mode="w", encoding="utf8", dir=OUTPUT, delete=False)
            temporary = Path(output.name)
            try:
                with output as file:
                    json.dump(result, file, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
                    file.write("\n")
                temporary.replace(OUTPUT / f"{name}.json")
            finally:
                temporary.unlink(missing_ok=True)
    if "folded" in names:
        from optim2_pose_truth import record as record_pose_solves

        record_pose_solves(zos)
