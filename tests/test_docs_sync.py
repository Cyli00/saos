from __future__ import annotations

import inspect
import json
import re
import subprocess
import sys

import pytest

from saos import api_help, cli, cli_help, config
from saos.protocol import SaosError

ROOT = config.REPO_ROOT
DOCS = tuple(sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / ".agents" / "skills" / "saos").rglob("*.md")))
COMMAND_RE = re.compile(r"(?<!from )\bsaos ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?(?: ([a-z][a-z-]*))?")
REMOVED = {"probe", "reverify"}
HISTORY_MARKS = ("原", "并入", "取消", "旧", "removed", "folded", "former")
SKILL_DOCS = tuple(name for name in DOCS if name.startswith(".agents/"))
INTERNAL = {"ctx.child", "saos daemon run", "saos ui serve"} | api_help.HIDDEN


def _signature(obj) -> str:
    try:
        return str(inspect.signature(obj))
    except (TypeError, ValueError):
        return ""


def _subcommands(parser) -> dict:
    for action in parser._actions:
        if action.__class__.__name__ == "_SubParsersAction":
            return action.choices
    return {}


def _code_spans(text: str) -> list[str]:
    return re.findall(r"`([^`\n]+)`", text)


def _help_sources(parser, command="saos") -> list[tuple[str, str, str]]:
    sources = []
    for field in ("description", "epilog"):
        value = getattr(parser, field) or ""
        sources.append((f"{command} --help ({field})", value, value))
    for name, child in _subcommands(parser).items():
        sources.extend(_help_sources(child, f"{command} {name}"))
    if command == "saos":
        sources += [(f"saos {key} --help {slug}", text, text) for key, slug, text in _help_topics()]
    return sources


def _help_topics() -> list[tuple[str, str, str]]:
    return [(key, slug, cli_help.topic_help(key, slug)) for key, topics in cli_help.TOPICS.items() for slug in topics]


def _all_help() -> str:
    def walk(parser):
        yield parser.format_help()
        for child in _subcommands(parser).values():
            yield from walk(child)

    return "\n".join([*walk(cli.build_parser()), *(cli_help.topic_help(key, "all") for key in cli_help.TOPICS)])


def _agent_interface() -> set[str]:
    names = set()
    for group, child in _subcommands(cli.build_parser()).items():
        names |= {f"saos {group} {sub}" for sub in _subcommands(child)} or {f"saos {group}"}
    from saos.scripting import ScriptContext

    names |= {f"ctx.{name}" for klass in ScriptContext.__mro__[:-1] for name in vars(klass) if not name.startswith("_")}
    return names | set(api_help.public_names(hidden=True))


def _documented(text: str, key: str) -> bool:
    if key.startswith("saos "):
        words = key.split()[1:]
        pattern = rf"\b{' '.join(words)}\b" if len(words) == 2 else rf"\bsaos {words[0]}\b|`{words[0]}`"
    elif key.startswith("ctx."):
        pattern = rf"\b{re.escape(key)}\b"
    else:
        name = re.escape(key.rsplit(".", 1)[1])
        pattern = rf"\.{name}\b|\b{name}\(|`{name}`"
    return re.search(pattern, text) is not None


def test_every_saos_command_in_the_docs_exists():
    parser = cli.build_parser()
    sources = [(name, span, text) for name in DOCS for text in [(ROOT / name).read_text(encoding="utf-8")] for span in _code_spans(text)]
    sources += _help_sources(parser)
    assert len(sources) > 200
    unknown = _unknown_commands(parser, sources)
    assert not unknown, sorted(unknown)


def test_the_workflow_window_names_only_existing_commands():
    parser = cli.build_parser()
    sources = []
    for path in (ROOT / "src" / "saos" / "ui" / "static" / "app.js", ROOT / "src" / "saos" / "ui" / "stage.py"):
        text = path.read_text(encoding="utf-8")
        sources += [(path.name, line, text) for line in text.splitlines() if "saos " in line]
    assert sources
    unknown = _unknown_commands(parser, sources)
    assert not unknown, f"命令改名或删除后同步流程图窗口：{sorted(unknown)}"


def _unknown_commands(parser, sources) -> set[str]:
    unknown = set()
    for name, span, text in sources:
        for m in COMMAND_RE.finditer(span):
            cmd = m.group(1)
            if cmd in REMOVED:
                at = text.find(m.group(0))
                context = text[max(0, at - 40): at + 60]
                if not any(mark in context for mark in HISTORY_MARKS):
                    unknown.add(f"{name}: removed command {m.group(0)!r} outside a historical note")
                continue
            current = parser
            for token in m.groups():
                choices = _subcommands(current)
                if token is None or not choices:
                    break
                if token not in choices:
                    unknown.add(f"{name}: {m.group(0)!r}")
                    break
                current = choices[token]
    return unknown


def _has_docstring(key: str) -> bool:
    if key.startswith("saos "):
        return False
    if key.startswith("ctx."):
        member = api_help._ctx_members()[key[4:]]
    else:
        member = api_help.public_names(hidden=True)[key]
    return bool(inspect.getdoc(member))


def test_every_agent_interface_can_be_looked_up_or_is_marked_internal():
    text = "\n".join([_all_help(), *((ROOT / name).read_text(encoding="utf-8") for name in SKILL_DOCS)])
    interface = _agent_interface()
    missing = sorted(key for key in interface - INTERNAL if not _documented(text, key) and not _has_docstring(key))
    assert not missing, f"写进命令帮助或 docstring（saos api 读得到），或标为内部接口：{missing}"
    assert not INTERNAL - interface, f"INTERNAL 里已不存在的接口：{sorted(INTERNAL - interface)}"


def test_every_help_topic_finds_its_section_and_keeps_all_the_text():
    for key, topics in cli_help.TOPICS.items():
        whole = cli_help.topic_help(key, "all")
        for slug in topics:
            assert cli_help.topic_help(key, slug).strip() in whole, (key, slug)
        overview = cli_help.topic_help(key)
        assert all(f"  {slug:<12}" in overview for slug in topics), key


def test_the_rtc_operand_lists_in_help_come_from_the_code():
    from saos.backend import rtc, rtc_merit

    listed = cli_help.topic_help("exec", "rtc")
    assert all(name in listed for name in rtc.RAY_OPERANDS | rtc.SYSTEM_OPERANDS)
    assert "<RTC_" not in listed
    merit = _subcommands(_subcommands(cli.build_parser())["opt"])["merit"].format_help()
    assert all(name in merit for name in rtc_merit.merit_operands() - rtc_merit.INERT)


def test_every_ctx_member_says_in_english_what_it_does():
    members = api_help._ctx_members()
    missing = sorted(name for name, member in members.items() if not api_help.english(inspect.getdoc(member) or ""))
    assert not missing, f"给这些 ctx 成员写 docstring（英文部分进 exec --help）：{missing}"


def test_exec_help_takes_the_ctx_entries_from_the_docstrings():
    whole = cli_help.topic_help("exec", "all")
    assert "<CTX" not in whole
    named = re.findall(r"(?m)^  <CTX ([^>]+)>$", cli_help.EXEC_HELP_EPILOG)
    names = [name for line in named for name in line.split()]
    assert len(names) == len(set(names)), "a ctx member is listed in two topics"
    flat = " ".join(whole.split())
    for name in names:
        opening = ": " + " ".join(api_help.english(inspect.getdoc(api_help._ctx_members()[name])).split()[:6])
        assert any(0 <= flat.find(opening, m.start()) - m.start() < 300 for m in re.finditer(rf"ctx\.{name}\b", flat)), name
    unlisted = set(api_help._ctx_members()) - set(names) - {key[4:] for key in INTERNAL if key.startswith("ctx.")}
    assert unlisted == {"fast"} and "ctx.fast(" in cli_help.topic_help("exec", "fast")


def test_the_english_part_of_a_docstring_is_what_help_shows():
    assert api_help.english("""中文一行。
        中文第二行
        English first.
        English second.""") == "English first.\nEnglish second."
    assert api_help.english("中文。/ English.") == "English."
    assert api_help.english("English first. / 后面是中文。") == "English first."
    assert api_help.english("只有中文。") == ""


def test_a_help_topic_prints_and_an_unknown_one_lists_the_choices(capsys):
    assert cli.main(["exec", "--help", "rtc"]) == 0
    assert "The rtc instance" in capsys.readouterr().out
    assert cli.main(["exec", "--help", "nosuch"]) == 2
    assert '"topics"' in capsys.readouterr().out


def test_saos_api_reads_the_code(capsys):
    assert cli.main(["api", "saos.ctx.rows"]) == 0
    listing = json.loads(capsys.readouterr().out)["result"]
    assert "sag_gap" in {row["name"] for row in listing["names"]}
    assert cli.main(["api", "ctx.make_thermal"]) == 0
    assert "temperatures" in json.loads(capsys.readouterr().out)["result"]["signature"]
    assert cli.main(["api", "saos.nothing"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "BAD_ARGS"


def test_saos_api_answers_every_listed_interface_as_the_full_scan_does():
    known = api_help.modules()
    assert {m: api_help.describe(m)["target"] for m in known} == {m: m for m in known}
    for name, obj in api_help.public_names().items():
        assert api_help.describe(name)["signature"] == _signature(obj)
    for missing in ("saos.nothing", "saos.kit.nothing", "saos.kit.op.nothing", "os.path", "saos.ctx.experts._session", "saos.kit._nothing"):
        with pytest.raises(SaosError) as err:
            api_help.describe(missing)
        assert err.value.details["modules"] == known


def test_saos_api_imports_only_the_package_it_is_asked_about():
    script = ("import sys, saos.api_help as a; a.describe('saos.materials_record'); "
              "print([p for p in a.PACKAGES if p in sys.modules])")
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out.replace("'", '"')) == ["saos.materials_record"]


def test_skill_links_and_help_pointers_resolve():
    skill = ROOT / ".agents" / "skills" / "saos"
    broken = []
    pointer = re.compile(r"saos (exec|scan|lens build) --help ([a-z]+)")
    for path in skill.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for target, anchor in re.findall(r"\]\(([^)#\s]*\.[a-z]+)?(?:#([^)\s]+))?\)", text):
            linked = (path.parent / target) if target else path
            if not linked.is_file():
                broken.append(f"{path.name}: {target}")
            elif anchor:
                headings = re.findall(r"^#+ (.+)$", linked.read_text(encoding="utf-8"), re.M)
                slugs = {re.sub(r"[^\w\- ]", "", h).strip().lower().replace(" ", "-") for h in headings}
                if anchor not in slugs:
                    broken.append(f"{path.name}: {target}#{anchor}")
        for command, topic in pointer.findall(text):
            if topic not in cli_help.TOPICS[command] and topic != "all":
                broken.append(f"{path.name}: {command} --help {topic}")
    for path in (ROOT / "src").rglob("*.py"):
        for name in re.findall(r"references/([a-z-]+\.md)", path.read_text(encoding="utf-8")):
            if not (skill / "references" / name).is_file():
                broken.append(f"{path.name}: references/{name}")
    assert not broken, broken
