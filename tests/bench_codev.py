"""CODE V AUT 与 rtc 优化器的参考基准，终点默认由 OpticStudio 测量，可选 rtc 复测。

显式运行才启动商业软件：uv run python tests/bench_codev.py --case iris --output <新目录>。
只复用案例库；FLOA 先冻结为起点 EPD，两边变量均为首面曲率和最后空气间隔。
--criterion center_weighted_spot 使用复色中心加权行与生产优化器，默认保留原先的主波长 AD 基准。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import time
from pathlib import Path

import numpy as np

from case_variants import CASES, pupil_grid
from rtc import firstorder, zmx
from rtc.adtrace import Variable
from rtc.optimize import Design
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend import rtc_lens
from saos.kit import KitMethods

# AUT 的正常输出有小节标题 ERROR FUNCTION CONSTRUCTION，不算失败
FAILED = re.compile(r"(?im)^\s*\**\s*(error(?!\s+function)|fatal)\b")


class CodeV:
    """用已有 pythonnet 依赖做 COM 晚绑定；同步调用限时，AUT 异步并支持取消。"""

    def __init__(self, directory: Path, timeout: float):
        self.directory, self.timeout = directory, timeout
        self.object = None
        self.log = []

    def __enter__(self):
        import clr  # noqa: F401 - 导入即加载 pythonnet
        from System import Activator, Array, Int32, Object, Type
        from System.Globalization import CultureInfo
        from System.Reflection import BindingFlags
        from System.Runtime.InteropServices import Marshal

        self.flags, self.array, self.culture, self.marshal = BindingFlags, Array[Object], CultureInfo.InvariantCulture, Marshal
        self.int32 = Int32
        self.type = Type.GetTypeFromProgID("CodeV.Application", True)
        self.object = Activator.CreateInstance(self.type)
        try:
            self.invoke("StartingDirectory", self.flags.SetProperty, str(self.directory))
            self.invoke("CommandTimeout", self.flags.SetProperty, Int32(int(self.timeout * 1000)))
            self.call("StartCodeV")
        except BaseException as exc:
            self.__exit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    def invoke(self, name, flag, *args):
        return self.type.InvokeMember(name, flag, None, self.object, self.array(args), self.culture)

    def call(self, name, *args):
        return self.invoke(name, self.flags.InvokeMethod, *args)

    def get(self, name):
        return self.invoke(name, self.flags.GetProperty)

    def command(self, command: str):
        output = str(self.call("Command", command) or "")
        self.log.append({"command": command, "output": output})
        if FAILED.search(output):
            raise RuntimeError(f"CODE V 命令失败：{command}\n{output}")
        return output

    def number(self, expression: str) -> float:
        value = float(str(self.call("EvaluateExpression", expression)))
        if not math.isfinite(value):
            raise ValueError(f"CODE V 的 {expression} 返回非有限数值")
        return value

    def optimize(self, iterations: int) -> dict:
        command = f"aut; err cdv; mxc {iterations}; go"
        start = time.monotonic()
        self.call("AsyncCommand", command)
        stopped = False
        try:
            while self.get("IsExecutingCommand"):
                if time.monotonic() - start >= self.timeout:
                    self.call("StopCommand")
                    stopped = True
                    deadline = time.monotonic() + 5.0
                    while self.get("IsExecutingCommand"):
                        if time.monotonic() >= deadline:
                            raise TimeoutError("CODE V 取消后 5 秒内未退出计算")
                        self.call("Wait", self.int32(100))
                    break
                self.call("Wait", self.int32(100))
        except BaseException as exc:
            try:
                self.call("StopCommand")
            except Exception as cleanup:  # noqa: BLE001 - 清理失败附在原错误上
                exc.add_note(f"CODE V 取消失败：{cleanup}")
            raise
        output = str(self.get("CommandOutput"))
        self.log.append({"command": command, "output": output})
        if FAILED.search(output):
            raise RuntimeError(f"CODE V AUT 失败：{output}")
        errors = re.findall(r"ERR\. F\.\s*=\s*([0-9.eE+-]+)", output)
        if not errors and not stopped:
            raise RuntimeError("CODE V AUT produced no cycle error function")
        return {"elapsed_s": time.monotonic() - start, "stopped_by": "timeout" if stopped else None,
                "initial_error_um2": float(errors[0]) if errors else None, "final_error_um2": float(errors[-1]) if errors else None}

    def __exit__(self, kind, exception, traceback):
        if self.object is None:
            return False
        failures = []
        try:
            try:
                self.call("StopCodeV")
            except Exception as cleanup:  # noqa: BLE001 - 清理失败附在原错误上
                failures.append(cleanup)
            try:
                self.marshal.FinalReleaseComObject(self.object)
            except Exception as cleanup:  # noqa: BLE001 - 清理失败附在原错误上
                failures.append(cleanup)
        finally:
            self.object = None
        if failures:
            if exception is None:
                raise ExceptionGroup("CODE V 关闭失败", failures)
            for cleanup in failures:
                exception.add_note(f"CODE V 关闭失败：{cleanup}")
        return False


class TimedDesign(Design):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.deadline = math.inf
        self.best, self.cost = self.values(), math.inf

    def _check(self, theta):
        if time.monotonic() >= self.deadline:
            raise TimeoutError("rtc AD-DLS 达到预算")
        system = self.system_with(theta)
        rays = np.asarray(self.rays)
        block = trace(system, rays[:, 2], rays[:, 3], rays[:, 0], rays[:, 1])
        chiefs = np.unique(rays[:, :2], axis=0)
        reference = trace(system, np.zeros(len(chiefs)), np.zeros(len(chiefs)), chiefs[:, 0], chiefs[:, 1])
        if np.any(block.error) or np.any(reference.error):
            raise ValueError("rtc 候选有追迹失败的光线，不能用被清零的 AD 导数继续比较")

    def _keep_best(self, theta, r):
        if not np.all(np.isfinite(r)):
            raise ValueError("rtc 候选的残差不是有限值")
        cost = float(r @ r)
        if cost < self.cost:
            self.best, self.cost = np.asarray(theta).copy(), cost

    def residual(self, theta):
        self._check(theta)
        r = super().residual(theta)
        self._keep_best(theta, r)
        return r

    def jacobian(self, theta):
        self._check(theta)
        r, jacobian = super().jacobian(theta)
        if not np.all(np.isfinite(jacobian)):
            raise ValueError("rtc 候选的雅可比不是有限值")
        self._keep_best(theta, r)
        return r, jacobian


def lm(design: Design, x0, *, max_iter: int, tol: float = 1e-12, lam0: float = 1e-3):
    """基准里 rtc 一侧的无约束阻尼最小二乘，只负责走到 ``design.best``。"""
    x = np.asarray(x0, dtype=float).copy()
    cost = float(np.sum(design.residual(x) ** 2))
    lam = lam0
    for _ in range(max_iter):
        r, jacobian = design.jacobian(x)
        hessian = jacobian.T @ jacobian
        gradient = jacobian.T @ r
        improved = False
        for _ in range(12):
            dx = np.linalg.solve(hessian + lam * np.diag(np.maximum(np.diag(hessian), 1e-12)), -gradient)
            trial = float(np.sum(design.residual(x + dx) ** 2))
            if trial < cost:
                x, cost = x + dx, trial
                lam = max(lam / 3.0, 1e-12)
                improved = True
                break
            lam *= 10.0
        if not improved or np.max(np.abs(dx)) < tol:
            break
    return x, cost


class Context(KitMethods):
    in_check = False

    def __init__(self, backend):
        self.backend, self.cache = backend, {}


def _ad_design(output, seconds, iterations, system, variables, fields):
    grid = np.asarray(pupil_grid(9))
    rays = []
    for hx, hy in fields:
        block = trace(system, grid[:, 0], grid[:, 1], hx, hy)
        keep = (block.error == 0) & (block.vig == 0)
        if keep.sum() < 4:
            raise ValueError(f"视场 {(hx, hy)} 可用光线不足 4 条")
        rays += [(hx, hy, px, py) for px, py in grid[keep]]
    design = TimedDesign(system, variables, rays=rays)
    design.jacobian(design.values())
    started = time.monotonic()
    design.deadline = started + seconds
    stopped = None
    try:
        lm(design, design.values(), max_iter=iterations)
    except TimeoutError:
        stopped = "timeout"
    elapsed = time.monotonic() - started
    rtc_endpoint = design.system_with(design.best).lens
    rtc_lens.write(rtc_endpoint, output / "rtc.zmx")
    return {"elapsed_s": elapsed, "stopped_by": stopped, "values": design.best.tolist(), "objective": design.cost}


def _center_weighted_design(start_path, output, seconds, iterations, last):
    from saos.backend import rtc_optim
    from saos.backend.rtc import RtcBackend
    from saos.backend.rtc_aut import center_weighted_spot_rows

    b = RtcBackend(None, standalone=True)
    try:
        b.load(start_path)
        rows = center_weighted_spot_rows(b.lens)
        problem = rtc_optim.Problem(b, rows, ["1.curvature", f"{last}.thickness"])
        run = rtc_optim.local(problem, iterations=iterations, deadline=time.monotonic() + seconds)
        rtc_lens.write(b.lens, output / "rtc.zmx")
        return {**rtc_optim.summary(run, problem), "values": problem.values().tolist(),
                "initial_error_um2": 2e6 * run["initial"].merit ** 2, "final_error_um2": 2e6 * run["final"].merit ** 2}
    finally:
        b.close()


def run(case: str, output: Path, seconds: float, iterations: int, codev_home: Path, measurement: str = "opticstudio",
        criterion: str = "primary_spot") -> dict:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    result = {"status": "incomplete", "case": case, "budget_s": seconds, "iterations_limit": iterations,
              "purpose": "第二参考，不参与准入", "objectives": {"rtc": "主波长、固定光瞳点、相对主光线的横向残差平方和",
                                                                 "codev": "ERR CDV 默认加权 RMS 光斑"}}
    cv = None
    try:
        lens = zmx.parse(CASES / f"{case}.zmx")
        original = OpticalSystem(lens)
        lens.aperture_type, lens.aperture_value = "EPD", firstorder.entrance_pupil_diameter(original)
        lens.ray_aiming = 0
        for surface in lens.surfaces:
            surface.solve_radius = surface.solve_thickness = 0
            surface.variable_params.clear()
            surface.solves.clear()
            for key in ("VDSZ", "VCON"):
                surface.raw.pop(key, None)
        start_path = output / "start.zmx"
        waves = lens.active_wavelengths
        # 转换宏收到第 N+1 个 WAVM 才提交已缓存的 N 个活动波长。
        text = rtc_lens.dump(lens).replace("\nPWAV ", f"\nWAVM {len(waves) + 1} 0.55 0\nPWAV ", 1)
        start_path.write_bytes(rtc_lens.BOM + text.encode("utf-16-le"))
        system = OpticalSystem(lens)
        variables = [Variable(0, "curvature"), Variable(len(system.items) - 2, "thickness")]
        sx, sy = system._field_scale()
        fields = [(x / sx if sx else 0.0, y / sy if sy else 0.0) for x, y, _ in lens.fields]
        last = system.items[-2].index
        if criterion == "center_weighted_spot":
            result["objectives"]["rtc"] = "复色半格矩形采样，1/r 中心加权，相对主波长主光线的横向残差"
            result["rtc"] = _center_weighted_design(start_path, output, seconds, iterations, last)
        else:
            result["rtc"] = _ad_design(output, seconds, iterations, system, variables, fields)
        macro = codev_home.resolve() / "macro" / "zemaxos_to_cv.seq"
        if not macro.is_file():
            raise FileNotFoundError(macro)
        if any('"' in str(p) or '\n' in str(p) or ';' in str(p) for p in (macro, start_path)):
            raise ValueError("CODE V 输入路径不能包含引号、分号或换行")
        with CodeV(output, seconds) as cv:
            cv.command(f'in "{macro}" "{start_path}"')
            cv.command("frz sa")
            cv.command("ca ape")
            cv.command(f"cir s{lens.stop_index} 1000000")
            # 导入不是等价性的证据：先核对每个面的曲率、厚度及一阶量，再进行优化。
            for s in lens.surfaces[1:-1]:
                for code, want in (("CUY", s.curvature), ("THI", s.thickness)):
                    got = cv.number(f"({code} S{s.index})")
                    if not math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9):
                        raise ValueError(f"CODE V 导入不一致：面 {s.index} {code}，{got} != {want}")
            efl = cv.number("(EFL)")
            if not math.isclose(efl, firstorder.effl(system), rel_tol=1e-4, abs_tol=1e-6):
                raise ValueError("CODE V 导入后一阶焦距不一致，基准不可比")
            wave_count = int(cv.number("(num w)"))
            wavelengths = [cv.number(f"(wl w{i})") for i in range(1, wave_count + 1)]
            weights = [cv.number(f"(wtw w{i})") for i in range(1, wave_count + 1)]
            reference_wave = int(cv.number("(ref)"))
            reference_nm = cv.number(f"(wl w{reference_wave})")
            ordered = sorted(waves, reverse=True)
            if (wave_count != len(ordered) or not np.allclose(wavelengths, [1000 * w for w, _ in ordered], rtol=0, atol=1e-7)
                    or not np.allclose(np.asarray(weights) / sum(weights), np.asarray([v for _, v in ordered]) / sum(v for _, v in ordered))
                    or not math.isclose(reference_nm, 1000 * waves[lens.primary_wave - 1][0], abs_tol=1e-7)):
                raise ValueError(f"CODE V import wavelength mismatch: {wavelengths}, weights {weights}, reference {reference_nm} nm")
            epd = cv.number("(epd)")
            if not math.isclose(epd, lens.aperture_value, rel_tol=1e-8):
                raise ValueError(f"CODE V import pupil mismatch: {epd} != {lens.aperture_value}")
            cv.command(f"ccy s1 0; thc s{last} 0")
            result["codev"] = cv.optimize(iterations)
            values = [cv.number("(CUY S1)"), cv.number(f"(THI S{last})")]
            result["codev"]["values"] = values
            result["import"] = {"efl": efl, "wavelengths_nm": wavelengths, "weights": weights, "reference_nm": reference_nm,
                                "fixed_epd_mm": epd, "geometry_agrees": True, "ray_agreement": "未做 CODE V 逐条光线对账"}
            endpoint = zmx.parse(start_path)
            endpoint.surface(1).curvature, endpoint.surface(last).thickness = values
            rtc_lens.write(endpoint, output / "codev.zmx")
        if measurement == "rtc":
            from saos.backend.rtc import RtcBackend

            backend = RtcBackend(None, standalone=True)
        elif measurement == "opticstudio":
            from saos.backend.zos import ZosBackend

            backend = ZosBackend()
        else:
            raise ValueError(f"unknown endpoint measurement backend {measurement!r}")
        try:
            backend.start()
            result["endpoint_measurement"] = measurement
            result[measurement if measurement == "opticstudio" else "rtc_spots"] = spots = {"identity": backend.identity()}
            for name in ("start", "rtc", "codev"):
                backend.load(output / f"{name}.zmx")
                spots[name] = Context(backend).spot(fields, wave=list(range(1, len(lens.active_wavelengths) + 1)),
                                                    grid=15, refocus=False)
        finally:
            backend.close()
        if criterion == "center_weighted_spot":
            from saos.backend.rtc import RtcBackend
            from saos.backend.rtc_aut import center_weighted_spot_rows
            from saos.backend.rtc_merit import Evaluator

            cross = RtcBackend(None, standalone=True)
            try:
                cross.load(output / "codev.zmx")
                value = Evaluator(cross, center_weighted_spot_rows(cross.lens)).evaluate().merit
                result["codev"]["rtc_error_at_codev_endpoint_um2"] = 2e6 * value**2
            finally:
                cross.close()
        result["status"] = "measured"
        return result
    except BaseException as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if cv is not None:
            result["codev_commands"] = cv.log
        (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, choices=("sequential", "iris", "reflective"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--iterations", type=int, default=40)
    parser.add_argument("--codev-home", type=Path, default=Path("C:/CodeV"))
    parser.add_argument("--measure-with", choices=("opticstudio", "rtc"), default="opticstudio", help="backend for the common endpoint spot measurement")
    parser.add_argument("--criterion", choices=("primary_spot", "center_weighted_spot"), default="primary_spot",
                        help="rtc objective: legacy primary-wave AD-DLS or center-weighted polychromatic rows with the rtc production optimizer")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not 0 < args.seconds <= 3600 or not 1 <= args.iterations <= 10000:
        parser.error("seconds 必须在 (0, 3600]，iterations 必须在 [1, 10000]")
    run(args.case, args.output, args.seconds, args.iterations, args.codev_home, args.measure_with, args.criterion)


if __name__ == "__main__":
    main()
