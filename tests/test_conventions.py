from __future__ import annotations

import ast
import importlib
import io
import re
import subprocess
import tokenize
from pathlib import Path

from saos.ui import stage

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents" / "skills" / "saos"
HAN = re.compile(r"[㐀-鿿]")
TOOL_DIRECTIVE = re.compile(r"#\s*(noqa|type:|pragma|fmt:|ruff:|-\*-|!)")
GLOSSARY = SKILL / "references" / "terms.md"
DOCSTRING_POINTER = re.compile(r"\b((?:saos|rtc)\.[a-z_.]*[a-z_])(?:'s module docstring| 模块说明)")


def _python_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [ROOT / p for p in out.stdout.splitlines() if (ROOT / p).is_file()]


def test_code_comments_are_written_in_chinese():
    bad = []
    for path in _python_files():
        for tok in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline):
            if tok.type == tokenize.COMMENT and not TOOL_DIRECTIVE.match(tok.string) and not HAN.search(tok.string):
                bad.append(f"{path.relative_to(ROOT)}:{tok.start[0]}")
    assert bad == [], f"注释用中文，事件经过写进提交信息：{bad}"


def test_docstrings_are_chinese_or_bilingual():
    bad = []
    for path in _python_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node)
                if doc and not HAN.search(doc):
                    bad.append(f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', 1)}")
    assert bad == [], f"docstring 写中文，或中英并列（英文部分进 exec --help）：{bad}"


def test_skill_and_command_help_are_english():
    skill = [str(p.relative_to(ROOT)) for p in SKILL.rglob("*.md") if p != GLOSSARY and HAN.search(p.read_text(encoding="utf-8"))]
    help_module = ROOT / "src" / "saos" / "cli_help.py"
    help_lines = sorted({node.lineno for node in ast.walk(ast.parse(help_module.read_text(encoding="utf-8")))
                         if isinstance(node, ast.Constant) and isinstance(node.value, str) and HAN.search(node.value)})
    assert skill == [] and help_lines == [], f"agent 读的技能和命令帮助用英文（术语表除外）：{skill}, cli_help.py lines {help_lines}"


def test_module_docstring_pointers_name_a_module_that_has_one():
    texts = [(p, p.read_text(encoding="utf-8")) for p in [*(ROOT / "src").rglob("*.py"), *SKILL.rglob("*.md")]]
    broken = []
    for path, text in texts:
        for module in DOCSTRING_POINTER.findall(text):
            try:
                doc = importlib.import_module(module).__doc__
            except ImportError:
                doc = None
            if not (doc or "").strip():
                broken.append(f"{path.relative_to(ROOT)} -> {module}")
    assert broken == [], f"指向的模块说明不存在：{broken}"


def test_the_skill_routes_every_workflow_step_and_reference_file():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    table = re.search(r"^\| `workflow\.current` \|.*?\n\n", text, re.M | re.S)
    assert table, "SKILL.md lost its routing table"
    routed = {name for row in table.group(0).strip().splitlines()[2:] for name in re.findall(r"`([a-z_]+)`", row.split("|")[1])}
    assert routed == set(stage.STEPS) | set(stage.ANALYSE_STEPS), "流程图窗口的步骤与技能路由表不一致"
    unrouted = sorted(p.name for p in (SKILL / "references").glob("*.md") if f"references/{p.name}" not in text)
    assert unrouted == [], f"在 SKILL.md 写明何时读这些参考文件：{unrouted}"
