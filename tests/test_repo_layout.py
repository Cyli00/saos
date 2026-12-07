from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

from saos import jobs as jobs_mod

ROOT = Path(__file__).resolve().parents[1]

ROOT_FILES = {"README.md", "todo.json", "AGENTS.md", "pyproject.toml", "uv.lock", ".gitignore"}
ROOT_DIRS = {"src", "library", "tests", ".agents", ".claude"}
JUNK = re.compile(r"\.(log|tmp|bak|orig|zda|pyc)$|(^|/)(~\$|\.~)|\.zmx$", re.I)

INSTANCE_ENTRIES = {"daemon", "jobs"}
JOB_ENTRIES = {
    "job.json", "log.jsonl", "ledger.jsonl", "seals.jsonl", "confirmations.jsonl", "stops.jsonl", "ruled_out.jsonl", "progress.json", "view.json", "metrics.json", "cancel.request", "sources", "lenses", "models", "scripts", "analyses", "screens", "evaluations", "rounds", "report", "probes", "parallel", "scans", "runs",
    "notes", "checks", "explore",
    "spec", "eval",
}


def repo_files() -> list[PurePosixPath]:
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [PurePosixPath(p) for p in out.stdout.splitlines() if p and (ROOT / p).exists()]


def test_root_holds_only_the_listed_entries():
    stray = sorted({p.parts[0] for p in repo_files() if (p.parts[0] not in ROOT_DIRS if len(p.parts) > 1 else p.name not in ROOT_FILES)})
    assert stray == [], f"not allowed at the repository root: {stray}"


def test_no_lens_files_logs_or_temp_files_outside_their_places():
    bad = [str(p) for p in repo_files() if JUNK.search(str(p))
           and not (p.suffix.lower() in (".zmx", ".zda") and p.parts[0] in ("library", "tests"))]
    assert bad == [], f"lens/log/temp files belong in work/ or the system temp directory: {bad}"


def test_markdown_lives_only_where_code_cannot_say_it():
    bad = [str(p) for p in repo_files() if p.suffix.lower() == ".md"
           and not (len(p.parts) == 1 or p.parts[0] in (".agents", ".claude"))]
    assert bad == [], f"write this into code, structured JSON or command help instead: {bad}"


def test_library_has_no_loose_files():
    files = [p for p in repo_files() if p.parts[0] == "library"]
    loose = [str(p) for p in files if len(p.parts) == 2]
    assert loose == [], f"library/ has loose files; put them in a subdirectory: {loose}"


def test_local_work_tree_follows_the_job_layout():
    name = os.environ.get("SAOS_INSTANCE")
    if not name:
        pytest.skip("SAOS_INSTANCE is not set; the default instance holds the user's tasks and is not read by tests")
    instance = ROOT / "work" / name
    if not instance.is_dir():
        pytest.skip(f"no local work/{name} directory")
    bad = [f"{instance.name}/{p.name}" for p in instance.iterdir() if p.name not in INSTANCE_ENTRIES]
    jobs = instance / "jobs"
    for job in jobs.iterdir() if jobs.is_dir() else []:
        bad += [f"{instance.name}/jobs/{job.name}/{p.name}" for p in job.iterdir() if p.name not in JOB_ENTRIES]
        for p in jobs_mod.Job(job.name, job).verify_seals():
            bad.append(f"{instance.name}/jobs/{job.name}/{p['path']} ({p['problem']} after sealing)")
        explore = job / "explore"
        for topic in explore.iterdir() if explore.is_dir() else []:
            if topic.is_dir() and topic.name != "__pycache__" and not (topic / "README.md").is_file():
                bad.append(f"{instance.name}/jobs/{job.name}/explore/{topic.name} (no README.md)")
    assert bad == [], "work/ layout: instance = daemon/ + jobs/; job extras only notes/, checks/, explore/<topic>/ with README.md: " + ", ".join(bad)


def test_relative_markdown_links_resolve():
    bad = []
    for p in repo_files():
        if p.suffix != ".md":
            continue
        path = ROOT / p
        for m in re.finditer(r"\]\(([^)#\s]+)(#[^)]*)?\)", path.read_text(encoding="utf-8")):
            target = m.group(1)
            if not re.match(r"[a-z]+:", target) and not (path.parent / target).exists():
                bad.append(f"{p}: {target}")
    assert bad == [], f"broken relative links (fix them after moving files): {bad}"


def test_the_window_frontend_ships_without_a_node_build_chain():
    node = [str(p) for p in repo_files() if p.name in ("package.json", "package-lock.json", "tsconfig.json") or "node_modules" in p.parts
            or p.suffix in (".ts", ".tsx")]
    assert node == [], f"流程图窗口的前端随包分发，不引入 Node 构建链：{node}"


def test_patent_source_files_stay_out_of_the_repository():
    tracked = subprocess.run(["git", "ls-files", "library/patents/seq"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert tracked == [], f"专利 .seq 原文件的出处与再分发条款未核实，只留在本地；版本库只放 index.jsonl：{tracked[:5]}"


TODO_PRIORITIES = ("P0", "P1", "P2", "P3")


def test_todo_items_are_structured_and_sorted_by_priority():
    items = json.loads((ROOT / "todo.json").read_text(encoding="utf-8"))["items"]
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids)) and all(isinstance(i, int) for i in ids)
    bad = [item["id"] for item in items if set(item) - {"id", "priority", "area", "topic", "detail", "subitems"}
           or item.get("priority") not in TODO_PRIORITIES or item.get("area") not in ("saos", "rtc")
           or not str(item.get("detail") or "").strip()]
    assert bad == [], f"todo.json 每条要有 id、priority（P0–P3）、area（saos/rtc）和 detail：{bad}"
    ranks = [TODO_PRIORITIES.index(item["priority"]) for item in items]
    assert ranks == sorted(ranks), "todo.json 按 priority 从 P0 到 P3 排列"
