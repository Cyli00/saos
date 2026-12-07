from __future__ import annotations

import json

import pytest

from saos import jobs
from saos.backend.fake import FakeBackend
from saos.daemon import Daemon, compare_surfaces
from saos.protocol import ErrorCode


@pytest.fixture
def daemon(saos_home):
    backend = FakeBackend()
    info = backend.start()
    return Daemon(backend, info)


def call(daemon: Daemon, op: str, **args):
    return daemon.handle({"op": op, "args": args})


def ok_result(response):
    assert response["ok"], response
    return response["result"]


def err_code(response):
    assert not response["ok"], response
    return response["error"]["code"]


@pytest.fixture
def loaded(daemon, fake_lens_file):
    job = jobs.create_job("a")
    ok_result(call(daemon, "lens.import", job=job.id, src=str(fake_lens_file), name="start.zmx"))
    ok_result(call(daemon, "lens.load", job=job.id, file="start.zmx"))
    return job


def test_import_copies_without_touching_source(daemon, fake_lens_file):
    job = jobs.create_job("a")
    original = fake_lens_file.read_bytes()
    result = ok_result(call(daemon, "lens.import", job=job.id, src=str(fake_lens_file)))
    assert result["file"] == fake_lens_file.name
    assert (job.lenses_dir / fake_lens_file.name).read_bytes() == original
    assert err_code(call(daemon, "lens.import", job=job.id, src=str(fake_lens_file))) == ErrorCode.FILE_EXISTS
    ok_result(call(daemon, "lens.import", job=job.id, src=str(fake_lens_file), overwrite=True))
    assert err_code(call(daemon, "lens.import", job=job.id, src="relative.zmx")) == ErrorCode.BAD_ARGS


def test_set_marks_dirty_and_save_verifies(daemon, loaded):
    result = ok_result(call(daemon, "lens.set", job=loaded.id, surface=1, param="radius", value=48.5))
    assert (result["before"], result["after"], result["dirty"]) == (50.0, 48.5, True)

    saved = ok_result(call(daemon, "lens.save", job=loaded.id, file="r001.zmx"))
    assert saved == {"job": loaded.id, "file": "r001.zmx", "verified": True, "surfaces_checked": 4}
    state = loaded.read_state()
    assert state["current_lens"] == "r001.zmx" and state["last_saved"] == "r001.zmx"
    start = json.loads((loaded.lenses_dir / "start.zmx").read_text(encoding="utf-8"))
    assert start["surfaces"][1]["radius"] == 50.0

    info = ok_result(call(daemon, "lens.info", job=loaded.id))
    assert info["dirty"] is False and info["file"] == "r001.zmx"


def test_save_as_existing_requires_overwrite(daemon, loaded, fake_lens_file):
    ok_result(call(daemon, "lens.import", job=loaded.id, src=str(fake_lens_file), name="other.zmx"))
    assert err_code(call(daemon, "lens.save", job=loaded.id, file="other.zmx")) == ErrorCode.FILE_EXISTS
    ok_result(call(daemon, "lens.save", job=loaded.id, file="other.zmx", overwrite=True))
    ok_result(call(daemon, "lens.save", job=loaded.id))
    assert err_code(call(daemon, "lens.import", job=loaded.id, src=str(fake_lens_file), name="other.zmx", overwrite=True)) == ErrorCode.BAD_ARGS


def test_set_errors(daemon, loaded):
    assert err_code(call(daemon, "lens.set", job=loaded.id, surface=2, param="thickness", value=1)) == ErrorCode.VALUE_NOT_APPLIED
    assert err_code(call(daemon, "lens.set", job=loaded.id, surface=1, param="material", value="NOTAGLASS")) == ErrorCode.BAD_ARGS
    assert err_code(call(daemon, "lens.set", job=loaded.id, surface=9, param="radius", value=1)) == ErrorCode.BAD_ARGS
    assert err_code(call(daemon, "lens.set", job=loaded.id, surface=1, param="radius", value="abc")) == ErrorCode.BAD_ARGS
    assert err_code(call(daemon, "lens.set", job=loaded.id, surface=1, param="tilt", value=1)) == ErrorCode.BAD_ARGS
    assert err_code(call(daemon, "lens.set", job=loaded.id, surface="1", param="radius", value=1)) == ErrorCode.BAD_ARGS
    assert ok_result(call(daemon, "lens.info", job=loaded.id))["dirty"] is False


def test_jobs_cannot_touch_each_others_lens(daemon, loaded, fake_lens_file):
    other = jobs.create_job("b")
    for op, extra in [("lens.info", {}), ("lens.surfaces", {}), ("lens.save", {}), ("lens.operand", {"type": "TOTR"})]:
        assert err_code(call(daemon, op, job=other.id, **extra)) == ErrorCode.JOB_MISMATCH
    assert err_code(call(daemon, "lens.set", job=other.id, surface=1, param="radius", value=1)) == ErrorCode.JOB_MISMATCH
    assert err_code(call(daemon, "lens.load", job=other.id, file="start.zmx")) == ErrorCode.FILE_NOT_FOUND
    assert err_code(call(daemon, "lens.save", job=loaded.id, file=f"../../{other.id}/lenses/x.zmx")) == ErrorCode.PATH_OUTSIDE_JOB
    assert not list(other.lenses_dir.iterdir())


def test_unsaved_changes_block_switching(daemon, loaded, fake_lens_file):
    other = jobs.create_job("b")
    ok_result(call(daemon, "lens.import", job=other.id, src=str(fake_lens_file), name="b.zmx"))
    ok_result(call(daemon, "lens.set", job=loaded.id, surface=1, param="radius", value=40))
    assert err_code(call(daemon, "lens.load", job=other.id, file="b.zmx")) == ErrorCode.UNSAVED_CHANGES
    assert err_code(call(daemon, "shutdown")) == ErrorCode.UNSAVED_CHANGES
    assert daemon.stopping is False
    ok_result(call(daemon, "lens.load", job=other.id, file="b.zmx", discard=True))
    assert ok_result(call(daemon, "ping"))["loaded"] == {"job": other.id, "file": "b.zmx", "dirty": False}


def test_requires_loaded_lens(daemon):
    job = jobs.create_job("a")
    assert err_code(call(daemon, "lens.info", job=job.id)) == ErrorCode.NO_LENS_LOADED
    assert err_code(call(daemon, "lens.info", job="20260101-000000-none")) == ErrorCode.JOB_NOT_FOUND
    assert err_code(call(daemon, "lens.info")) == ErrorCode.BAD_ARGS
    assert err_code(call(daemon, "no.such.op")) == ErrorCode.UNKNOWN_OP


def test_unexpected_exception_keeps_daemon_alive(daemon, loaded):
    response = call(daemon, "lens.operand", job=loaded.id, type="CRASH")
    assert err_code(response) == ErrorCode.ZOS_ERROR
    assert response["error"]["details"]["exception"] == "RuntimeError"
    assert ok_result(call(daemon, "lens.operand", job=loaded.id, type="TOTR"))["value"] == 100.0


def test_connection_lost_stops_daemon(daemon, loaded):
    daemon.backend.started = False
    response = call(daemon, "lens.surfaces", job=loaded.id)
    assert err_code(response) == ErrorCode.ZOS_CONNECTION_LOST
    assert response["error"]["details"]["lost_lens"]["job"] == loaded.id
    assert response["error"]["details"]["daemon_exiting"] is True
    assert daemon.stopping is True and daemon.loaded is None
    assert ok_result(call(daemon, "ping"))["backend_healthy"] is False


def test_connection_lost_during_operation(daemon, loaded):
    original = daemon.backend.operand

    def die(*args):
        daemon.backend.started = False
        return original("CRASH", 0, 0, [])

    daemon.backend.operand = die
    response = call(daemon, "lens.operand", job=loaded.id, type="TOTR")
    assert err_code(response) == ErrorCode.ZOS_CONNECTION_LOST
    assert response["error"]["details"]["exception"] == "RuntimeError"
    assert daemon.stopping is True


def test_operations_are_logged_per_job(daemon, loaded):
    call(daemon, "lens.set", job=loaded.id, surface=1, param="radius", value=45)
    call(daemon, "lens.set", job=loaded.id, surface=2, param="thickness", value=1)
    records = [json.loads(line) for line in loaded.log_file.read_text(encoding="utf-8").splitlines()]
    assert [r["op"] for r in records] == ["job.create", "lens.import", "lens.load", "lens.set", "lens.set"]
    assert records[-2]["ok"] is True and "duration_ms" in records[-2]
    assert records[-1]["ok"] is False and records[-1]["error"]["code"] == ErrorCode.VALUE_NOT_APPLIED


def test_compare_surfaces_detects_changes():
    a = [{"index": 0, "type": "Standard", "comment": "", "material": "", "is_stop": False, "solves": {}, "radius": 1.0, "thickness": float("inf"), "conic": 0.0, "semi_diameter": 2.0}]
    b = [dict(a[0], radius=1.0 + 1e-15)]
    assert compare_surfaces(a, b) == []
    c = [dict(a[0], radius=1.001, material="N-BK7")]
    fields = {d["field"] for d in compare_surfaces(a, c)}
    assert fields == {"radius", "material"}
    assert compare_surfaces(a, a + a)[0]["field"] == "num_surfaces"


def test_unix_daemon_startup_lock_prevents_socket_unlink_on_contention(monkeypatch, tmp_path):
    import json
    from saos import config, daemon
    from saos.protocol import ErrorCode

    sock = tmp_path / "saos.sock"
    sock.write_text("active", encoding="utf-8")
    monkeypatch.setenv("SAOS_HOME", str(tmp_path))
    monkeypatch.setattr(config, "pipe_family", lambda: "AF_UNIX")
    monkeypatch.setattr(config, "pipe_address", lambda: str(sock))

    def contested(_lock_path):
        raise BlockingIOError("already locked")

    started_backend = []
    monkeypatch.setattr(daemon, "_acquire_unix_lock", contested)
    monkeypatch.setattr(daemon, "make_backend", lambda name: started_backend.append(name))

    rc = daemon.serve("tok123")
    assert rc == 1
    assert sock.exists()
    assert started_backend == []
    err = json.loads((config.daemon_dir() / "start_error.json").read_text(encoding="utf-8"))
    assert err["code"] == ErrorCode.DAEMON_ALREADY_RUNNING


def test_acquire_unix_lock_uses_nonblocking_exclusive_flock(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    from saos import daemon

    calls = []
    fake_fcntl = SimpleNamespace(
        LOCK_EX=2,
        LOCK_NB=4,
        flock=lambda fd, op: calls.append((fd, op)),
    )
    monkeypatch.setitem(sys.modules, "fcntl", fake_fcntl)
    lock_path = tmp_path / "sub" / "saos.lock"
    fh = daemon._acquire_unix_lock(lock_path)
    try:
        assert lock_path.is_file()
        assert len(calls) == 1 and calls[0][1] == (2 | 4)
    finally:
        daemon._release_unix_lock(fh)
    assert fh.closed

