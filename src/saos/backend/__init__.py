from saos import config
from saos.backend.base import SURFACE_PARAMS, Backend
from saos.protocol import ErrorCode, SaosError


def make_backend(backend: str | None = None) -> Backend:
    backend = config.backend_name() if backend is None else backend
    if backend == "auto":
        backend = "zos"
    if backend == "fake":
        from saos.backend.fake import FakeBackend
        return FakeBackend()
    if backend == "zos":
        from saos.backend.zos import ZosBackend
        return ZosBackend()
    if backend == "rtc":
        from saos.backend.rtc import RtcBackend
        return RtcBackend(None, glass_dir=config.glass_dir(), standalone=True)
    raise SaosError(ErrorCode.BAD_ARGS, f"unsupported backend: {backend}; use zos (default), rtc (need-stage feasibility) or fake (tests only)")


__all__ = ["Backend", "SURFACE_PARAMS", "make_backend"]
