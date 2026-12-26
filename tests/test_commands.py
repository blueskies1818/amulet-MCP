"""The command script: what it compiles to is run on a small model of the game, then written to real worlds."""

import re

import pytest
from amulet_mcp import server as s
from amulet_mcp.features import commands
from amulet_mcp.features.script import ScriptError, compile_script
from mcp.server.mcpserver.exceptions import ToolError
from test_worlds import CASES, isolated, make, reopen  # noqa: F401


class Game:
    """Just enough of Minecraft: scoreboards, tags, players in places, and execute."""

    def __init__(self, source, platform="bedrock", version=0):
        self.made = compile_script(source, "m", platform, version)
        self.objectives, self.scores, self.tags, self.at, self.blocks, self.log = set(), {}, {}, {}, {}, []

    def join(self, name, x=0, y=64, z=0):
        self.at[name], self.tags[name] = (x, y, z), set()

    def pick(self, selector, me):
        kind, _, args = selector.rstrip("]").partition("[")
        names = [me] if kind == "@s" else list(self.at)
        args = [a.split("=", 1) for a in args.split(",") if a]
        for k, v in args:
            if k == "tag":
                names = [n for n in names if (v.lstrip("!") in self.tags[n]) != v.startswith("!")]
        box = {k: int(v) for k, v in args if k in ("x", "y", "z", "dx", "dy", "dz")}
        if box:
            names = [n for n in names if all(box[a] <= p <= box[a] + box["d" + a] for a, p in zip("xyz", self.at[n]))]
        return names

    def test(self, words, me):
        """One condition; returns (holds, how many words it took)."""
        key = lambda holder, objective: (me if holder == "@s" else holder, objective)
        if words[0] == "entity":
            return bool(self.pick(words[1], me)), 2
        if words[0] == "block":
            return self.blocks.get(tuple(map(int, words[1:4]))) == words[4], 5
        a = self.scores.get(key(*words[1:3]))
        if words[3] == "matches":
            lo, dots, hi = words[4].partition("..")
            ok = a is not None and (int(lo) == a if not dots else (not lo or a >= int(lo)) and (not hi or a <= int(hi)))
            return ok, 5
        b = self.scores.get(key(*words[4:6]))
        return a is not None and b is not None and {"=": a == b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[words[3]], 6

    def run(self, command, me=None):
        if command.startswith("execute "):
            w = command.split(" ")[1:]
            if w[0] == "run":
                return self.run(" ".join(w[1:]), me)
            if w[0] == "as":
                for n in self.pick(w[1], me):
                    self.run("execute " + " ".join(w[2:]), n)
                return
            if w[0] == "at":
                return self.run("execute " + " ".join(w[2:]), me)
            ok, used = self.test(w[1:], me)
            if ok == (w[0] == "if"):
                self.run("execute " + " ".join(w[1 + used :]), me)
            return
        w = command.split(" ")
        if w[0] == "tag":
            for n in self.pick(w[1], me):
                (self.tags[n].add if w[2] == "add" else self.tags[n].discard)(w[3])
        elif w[:3] == ["scoreboard", "objectives", "add"]:
            self.objectives.add(w[3])
        elif w[:2] == ["scoreboard", "players"]:
            holders = self.pick(w[3], me) if w[3][0] == "@" else [w[3]]
            for n in holders:
                assert w[4] in self.objectives, command
                old = self.scores.get((n, w[4]), 0)
                if w[2] == "operation":
                    b = self.scores[(me if w[6] == "@s" else w[6], w[7])]
                    new = {"=": b, "+=": old + b, "-=": old - b, "*=": old * b, "/=": old // (b or 1), "%=": old % (b or 1)}[w[5]]
                else:
                    new = {"set": int(w[5]), "add": old + int(w[5]), "remove": old - int(w[5])}[w[2]]
                self.scores[(n, w[4])] = new
        elif w[0] not in ("gamerule",):
            self.log.append(f"{me or '-'}: {command}")

    def tick(self, count=1):
        for _ in range(count):
            for p in self.made.programs:
                for c in p.commands:
                    self.run(c)

    def press(self, n=0):
        self.run(self.made.triggers[n][1])

    def heard(self):
        out, self.log = self.log, []
        return out

    def number(self, name, holder=None):
        return self.scores.get((holder or f".{name}", name if holder else "m"))


def test_start_numbers_and_timer():
    g = Game("number wave = 3\nstart:\n    say hi\n    wait 3 ticks\n    say later\nevery 5 ticks:\n    wave += 1\n    wave *= 2")
    g.tick(2)
    assert g.heard() == ["-: say hi"]
    g.tick(20)
    assert g.heard() == ["-: say later"]
    n = [g.number("wave")]
    for _ in range(10):
        g.tick()
        n.append(g.number("wave"))
    assert len(set(n)) == 3  # changes twice in ten ticks


def test_button_with_waits():
    g = Game('when powered at 5 64 3:\n    say one\n    wait 1 second\n    say two\n    wait 5 ticks\n    say three')
    g.tick(3)
    assert not g.heard()
    g.press()
    g.tick(2)
    assert g.heard() == ["-: say one"]
    g.tick(16)
    assert not g.heard()
    g.tick(4)
    assert g.heard() == ["-: say two"]
    g.tick(30)
    assert g.heard() == ["-: say three"]
    assert g.made.triggers[0][0] == (5, 64, 3)


def test_body_may_change_its_own_condition():
    g = Game("number a = 1\nevery tick:\n    if a = 1:\n        a = 2\n        say first\n    else if a = 2 or a = 7:\n        a = 3\n        say second\n    else:\n        say rest")
    g.tick()
    assert g.heard() == ["-: say first"]
    g.tick(2)
    assert g.heard() == ["-: say second", "-: say rest"]


def test_players_scores_and_tags():
    source = """
score coins = 5
when player joins:
    coins += 1
    say welcome
every tick:
    for players where in 0 60 0 to 4 70 4 and not tag rich:
        coins += 10
        if coins >= 20:
            tag @s add rich
            say rich now
        else if tag poor:
            say poor
        else:
            say more
"""
    g = Game(source)
    g.tick()
    g.join("ann"), g.join("bob", 50)
    g.tags["ann"].add("poor")
    g.tick(5)
    heard = g.heard()
    assert heard.count("ann: say welcome") == heard.count("bob: say welcome") == 1
    assert heard.count("ann: say poor") >= 1 and heard.count("ann: say rich now") == 1 and not [h for h in heard if h.startswith("bob") and "welcome" not in h]
    assert "rich" in g.tags["ann"] and g.scores[("ann", "coins")] >= 20
    assert not [t for t in g.tags["ann"] | g.tags["bob"] if re.fullmatch(r"m_\d+", t)]  # nothing left behind


def test_enter_leave_and_edges():
    g = Game("number n = 0\nwhen player enters 0 60 0 to 4 70 4:\n    n += 1\n    say in\nwhen player leaves 0 60 0 to 4 70 4:\n    say out\nwhen n >= 2:\n    say twice\nwhen any player in 10 60 0 to 12 70 4:\n    say there")
    g.join("ann", 20)
    g.tick(3)
    assert not g.heard()
    for spot, want in ((1, ["ann: say in"]), (20, ["ann: say out"]), (2, ["ann: say in", "-: say twice"]), (11, ["ann: say out", "-: say there"])):
        g.at["ann"] = (spot, 64, 1)
        g.tick(4)
        assert g.heard() == want


def test_repeat_let_and_do():
    g = Game("let base = 10\nto greet:\n    say hello $base\nrepeat i from 1 to 2:\n    when powered at $(base + i*3) 64 0:\n        do greet\n        setblock $(base+i) 64 1 stone # comment")
    assert [t[0] for t in g.made.triggers] == [(13, 64, 0), (16, 64, 0)]
    g.tick()
    g.press(1)
    g.tick()
    assert g.heard() == ["-: say hello 10", "-: setblock 12 64 1 stone"]


@pytest.mark.parametrize(
    "source,why",
    [
        ("every tick:\n    syy hi", "Did you mean say"),
        ("every tick:\n    wave += 1", "not declared"),
        ("every tick:\n    give @s stone", "nobody"),
        ("every tick:\n    kill @e[distance=..5]", "Java's way"),
        ("every tick:\n    data get entity @p", "only in Java"),
        ("every tick:\n    if tag red:\n        say x", "needs a player"),
        ("every tick:\n    wait 5 ticks", "cannot wait"),
        ("every 5 ticks:\n    wait 1 second\n    say x", "start over"),
        ("when player joins:\n    wait 1 second", "wait only works"),
        ("every tick:\nsay x", "nothing is indented"),
        ("say x", "At the left edge"),
        ("to a:\n    do a\nevery tick:\n    do a", "too often"),
        ("score c\nevery tick:\n    c += 1", "each player has"),
        ("every tick:\n    else:\n        say x", "no 'if'"),
        ("every tick:\n    op @a", "not allowed"),
        ("every tick:\n    say $x", "not known"),
        ("number go = 1", "used by the machine"),
        ("every tick:\n    say a\n      say b", "does not end"),
        ("every tick:\n    if a b c:\n        say x", "cannot read the condition"),
    ],
)
def test_mistakes_are_explained(source, why):
    with pytest.raises(ScriptError, match=why) as e:
        compile_script(source, "m", "bedrock", 0)
    assert "Line" in str(e.value)


def test_editions_write_their_own_way():
    source = 'number w = 0\nevery tick:\n    w = random 1 to 6\n    w = count @e[type=zombie]\n    actionbar "Wave {w}"\n    for players where holding stick:\n        say x'
    text = lambda *a: "\n".join(c for p in compile_script(source, "m", *a).programs for c in p.commands)
    bedrock, new, old = text("bedrock", 0), text("java", 4440), text("java", 3578)
    assert "scoreboard players random .w m 1 6" in bedrock and 'titleraw @a actionbar {"rawtext":' in bedrock and "hasitem=" in bedrock
    assert "random value 1..6" in new and "if items entity @s" in new and 'title @a actionbar ["",' in new and "SelectedItem" in old


def test_rows_follow_their_arrows():
    programs = compile_script("every tick:\n" + "    say x\n" * 23, "m", "bedrock", 0).programs
    for along in "xz":
        for width in (2, 5, 16):
            blocks = commands.layout(programs, (3, 10, -4), along, width)
            step = {"east": (1, 0, 0), "west": (-1, 0, 0), "south": (0, 0, 1), "north": (0, 0, -1)}
            ahead = lambda b: tuple(p + d for p, d in zip(b[0], step[b[2]]))
            places = {b[0]: b[1] for b in blocks}
            assert len(places) == len(blocks)
            for a, b in zip(blocks, blocks[1:]):
                if b[1] == "chain_command_block":
                    assert ahead(a) == b[0]
                else:  # the last of a program must not start another row
                    assert places.get(ahead(a)) != "chain_command_block"


SCRIPT = 'number doors = 0\nwhen powered at 20 -60 5:\n    doors += 1\n    message "Say \\"hi\\" {doors}"\nevery tick:\n    say x\n'


@pytest.mark.parametrize("platform,version", CASES)
def test_machine_survives_a_save(tmp_path, platform, version):
    path, w = make(tmp_path, platform, version)
    s._open["w"] = w
    shown = s.build_commands("door", SCRIPT, [2, -60, 2], preview=True)
    assert shown["preview"] and not w.unsaved
    made = s.build_commands("door", SCRIPT, [2, -60, 2])
    assert made["command_blocks"] == shown["command_blocks"] and made["put_a_button_on"] == [[20, -60, 5]]
    assert s.build_commands("door", SCRIPT, [2, -60, 2])["command_blocks"] == made["command_blocks"]  # again, in place
    with pytest.raises(ToolError, match="not empty"):
        s.build_commands("other", SCRIPT.replace("20", "30"), [2, -60, 2])
    assert s.list_objects("door")["objects"][0]["params"]["script"] == SCRIPT
    heads = [tuple(p["starts_at"]) for p in made["programs"]]
    del s._open["w"]
    w = reopen(path, w)
    try:
        cells = w.find("overworld", (0, -60, 0), (40, -60, 40), ["command_block", "chain_command_block", "repeating_command_block"], 1000)
        assert cells["total"] == made["command_blocks"]
        nbt = lambda p: w._block_at("overworld", p)[2].nbt.compound
        assert int(nbt((20, -60, 5))["auto"]) == 0 and "scoreboard players set" in str(nbt((20, -60, 5))["Command"])
        assert all(int(nbt(h)["auto"]) == 1 for h in heads)
        spoken = [str(nbt(tuple(c["pos"]))["Command"]) for c in cells["blocks"]]
        assert any('Say \\"hi\\" ' in c for c in spoken)
        if platform == "bedrock":
            assert int(nbt(heads[0])["LPCommandMode"]) == 1 and int(nbt((20, -60, 5))["LPRedstoneMode"]) == 1
        else:
            due = {k: v for x, z in {(h[0] >> 4, h[2] >> 4) for h in heads} for k, v in w.level.get_chunk(x, z, "minecraft:overworld").misc["block_ticks"].items()}
            assert {h: "minecraft:repeating_command_block" for h in heads} == {k: v[0] for k, v in due.items()}
    finally:
        w.close()


def test_machine_undo_and_remove(tmp_path):
    w = make(tmp_path, "java", None)[1]
    s._open["w"] = w
    w.fill("overworld", (0, -61, 0), (47, -61, 47), "grass_block", "box", None, True)
    look = lambda: w.read("overworld", (0, -60, 0), (40, -60, 40), "counts")["counts"]
    before = look()
    s.build_commands("door", SCRIPT, [2, -60, 2])
    s.undo()
    assert look() == before and "door" not in w.objects.all
    s.build_commands("door", SCRIPT, [2, -60, 2])
    s.remove_object("door")
    assert look() == before
