"""The skill that ships with the repository: valid format, complete on its own, and true to the server."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
SKILL = ROOT / ".agents/skills/amulet-worlds"
POINTER = ROOT / ".claude/skills/amulet-worlds/SKILL.md"


def header(file):
    lines = file.read_text("utf-8").split("---")[1].strip().splitlines()
    return dict(line.split(": ", 1) for line in lines)


def pages():
    return {f: f.read_text("utf-8") for f in SKILL.rglob("*.md")}


def test_header_follows_the_agent_skills_format():
    h = header(SKILL / "SKILL.md")
    assert h["name"] == SKILL.name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", h["name"])
    assert len(h["description"]) <= 1024 and len(h["compatibility"]) <= 500
    assert ": " not in h["description"]  # would break strict YAML readers


def test_files_it_mentions_are_in_the_skill():
    found = set()
    for text in pages().values():
        found |= set(re.findall(r"(?:references|scripts|assets)/[\w.-]+\.\w+", text))
    assert found and all((SKILL / f).is_file() for f in found)


def test_not_tied_to_one_assistant_or_computer():
    for file, text in pages().items():
        assert not re.search(r"claude|C:\\|/Users/", text, re.I), file


def test_pointer_and_copy_match():
    assert header(POINTER)["description"] == header(SKILL / "SKILL.md")["description"]
    assert (SKILL / "assets/wave-arena.txt").read_text() == (ROOT / "examples/wave arena.txt").read_text()


def test_tools_it_names_exist():
    server = (ROOT / "amulet_mcp/server.py").read_text("utf-8")
    tools = set(re.findall(r"@tool\ndef (\w+)", server))
    verbs = {t.split("_")[0] for t in tools}
    named = set()
    for text in pages().values():
        named |= {n for n in re.findall(r"`([a-z]+(?:_[a-z0-9]+)+)`", text) if n.split("_")[0] in verbs}
    assert len(named) > 20 and named <= tools, named - tools
