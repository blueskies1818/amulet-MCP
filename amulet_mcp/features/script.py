"""A small language for game logic, turned into rows of commands for command blocks.

Every program becomes one row that runs each tick. What an `if` or `for` finds is stored first (a number for the world, a tag for
players), so a body that changes its own condition still runs to the end. Nothing here touches a world.
"""

from __future__ import annotations

import difflib
import json
import random
import re
import zlib
from dataclasses import dataclass, field, replace
from typing import Optional

from amulet_mcp.features.steps import evaluate

HELP = """\
number wave = 0            a number for the whole world
score coins                a number for each player
let gate = 10 64 5         text used later as $gate; $(i*3+1) is a sum
start:                     once, when the game first runs the machine
every tick:  every 2 seconds:  every 10 ticks:
when powered at 5 64 3:    puts a command block there for a button or plate
when player joins:         once for each player (body runs as that player)
when player enters 0 64 0 to 5 67 5:      when player leaves ...:
when wave >= 3:            once each time it becomes true
to open_gate:              a named block of steps, used with: do open_gate
Steps:
  if ...:  else if ...:  else:      for players where ...:      for each @e[type=zombie]:
  repeat i from 1 to 4:             wait 3 seconds   (only directly under every, when or to; not for players)
  wave += 1   coins = 5   wave = random 1 to 6   wave = count @e[type=zombie]
  message "You have {coins}"   title "Go"   subtitle "..."   actionbar "Wave {wave}"
  any Minecraft command, without / (a leading / skips the spelling check)
Conditions, joined with and / or, each may start with not:
  wave >= 3   coins < wave   block 1 64 2 is stone   exists @e[type=zombie]   any player in 0 64 0 to 5 67 5
  for a player: in 0 64 0 to 5 67 5   tag red   holding diamond   on gold_block   mode creative
"""
BOTH = """clear clone damage difficulty effect enchant execute fill function gamemode gamerule give kill loot me msg particle playsound
recipe reload say scoreboard setblock spawnpoint setworldspawn spreadplayers stopsound summon tag teleport tell tellraw tp w weather
title time xp list"""
KNOWN = {
    "bedrock": set(f"{BOTH} ability alwaysday camera camerashake dialogue event fog hud inputpermission mobevent music playanimation replaceitem ride "
                   "schedule script scriptevent structure testfor testforblock testforblocks tickingarea titleraw toggledownfall aimassist place controlscheme".split()),
    "java": set(f"{BOTH} advancement attribute bossbar data datapack experience fillbiome forceload item locate place random return ride rotate "
                "schedule seed spectate stopwatch swing team teammsg tick trigger worldborder dialog waypoint".split()),
}  # fmt: skip
for _k in KNOWN:
    KNOWN[_k] |= set(BOTH.split())
NOT_HERE = {"op", "deop", "stop", "ban", "kick", "whitelist", "allowlist", "save", "debug", "reload", "pardon", "publish", "permission", "changesetting"}
FOREIGN = {
    "bedrock": [(r"@\w\[[^\]]*\b(distance|limit|sort|gamemode|nbt|level|x_rotation|y_rotation)=", "Java")],
    "java": [(r"@\w\[(?:[^\]]*,)?\s*(r|rm|c|m|l|lm|rx|ry|hasitem|haspermission|family)=", "Bedrock")],
}
INT = r"-?\d+"
SPOT = rf"({INT}) ({INT}) ({INT})"
MAX_COMMANDS = 4000


class ScriptError(ValueError):
    pass


@dataclass
class Node:
    line: int
    text: str
    body: list = field(default_factory=list)
    block: bool = False

    def fail(self, why: str):
        raise ScriptError(f"Line {self.line} ('{self.text}'): {why}")


@dataclass(frozen=True)
class Context:
    """Where a step runs: what goes before 'run', and whose turn it is (nobody, 'player' or 'entity')."""

    prefix: tuple = ()
    who: Optional[str] = None

    def wrap(self, command: str) -> str:
        return f"execute {' '.join(self.prefix)} run {command}" if self.prefix else command

    def plus(self, *more: str, who: Optional[str] = None) -> "Context":
        return replace(self, prefix=(*self.prefix, *more), who=who or self.who)


@dataclass
class Program:
    title: str
    commands: list


@dataclass
class Result:
    programs: list
    triggers: list  # (position, command, title)
    warnings: list


# ---------------------------------------------------------------- reading


def _bare(line: str) -> str:
    """Drop a comment: '#' at the start, or with spaces around it outside quotes."""
    if line.lstrip().startswith("#"):
        return ""
    quoted = False
    for i, c in enumerate(line):
        if c == '"' and line[i - 1 : i] != "\\":
            quoted = not quoted
        elif c == "#" and not quoted and line[i - 1] in " \t" and line[i + 1 : i + 2] in ("", " "):
            return line[:i].rstrip()
    return line.rstrip()


def parse(text: str) -> list[Node]:
    top: list[Node] = []
    stack = [(-1, top)]
    last: Optional[Node] = None
    for n, raw in enumerate(text.replace("\t", "    ").splitlines(), 1):
        line = _bare(raw)
        if not line.strip():
            continue
        depth = len(line) - len(line.lstrip())
        node = Node(n, line.strip())
        if last is not None and depth > stack[-1][0] and stack[-1][0] != -1:
            if not last.block:
                node.fail("it is indented, but the line above does not end with ':'.")
            stack.append((depth, last.body))
        elif stack[-1][0] == -1:
            stack.append((depth, top))
        else:
            while len(stack) > 2 and depth < stack[-1][0]:
                stack.pop()
            if depth != stack[-1][0]:
                node.fail("its indentation matches no line above.")
        if last is not None and last.block and not last.body and stack[-1][1] is not last.body:
            last.fail("nothing is indented under it.")
        if node.text.endswith(":") and re.match(r"(start|every|when|to|if|else|for|repeat)\b", node.text):
            node.block, node.text = True, re.sub(r"\s+", " ", node.text[:-1]).strip()
        stack[-1][1].append(node)
        last = node
    if last is not None and last.block and not last.body:
        last.fail("nothing is indented under it.")
    return top


# ---------------------------------------------------------------- compiling


class Compiler:
    def __init__(self, id: str, platform: str, version):
        self.id, self.platform, self.version = id, platform, version
        self.numbers: dict[str, int] = {}
        self.scores: dict[str, Optional[int]] = {}
        self.names: dict = {}
        self.blocks: dict[str, Node] = {}
        self.constants: set[int] = set()
        self.programs: list[Program] = []
        self.triggers: list = []
        self.warnings: list = []
        self.waits: list[int] = []
        self.used = 0
        self.made = 0

    # -- small helpers

    def fresh(self, letter: str) -> str:
        self.used += 1
        return f".{letter}{self.used}"

    def fresh_tag(self) -> str:
        self.used += 1
        return f"{self.id}_{self.used}"

    def put(self, holder: str, value: int) -> str:
        return f"scoreboard players set {holder} {self.id} {value}"

    def is_(self, holder: str, value) -> str:
        return f"if score {holder} {self.id} matches {value}"

    def where(self, m: list, node: Node) -> str:
        a = [int(v) for v in m]
        lo, hi = [min(p) for p in zip(a[:3], a[3:])], [max(p) for p in zip(a[:3], a[3:])]
        return ",".join(f"{k}={v}" for k, v in zip(("x", "y", "z", "dx", "dy", "dz"), [*lo, *(h - l for l, h in zip(lo, hi))]))

    # -- expansion: let, $names, repeat and do

    def fill(self, node: Node, names: dict) -> str:
        values = {k: int(v) if re.fullmatch(INT, str(v)) else v for k, v in names.items()}

        def total(m):
            try:
                v = evaluate(m[1], values, random.Random(0))
            except ValueError as e:
                node.fail(str(e))
            return str(int(v) if isinstance(v, float) and v.is_integer() else v)

        def name(m):
            if m[1] not in names:
                node.fail(f"${m[1]} is not known. Known: {', '.join(names) or 'nothing yet; write let ' + m[1] + ' = ...'}.")
            return str(names[m[1]])

        text = re.sub(r"\$\(((?:[^()]|\([^()]*\))*)\)", total, node.text)
        return re.sub(r"\$([A-Za-z_]\w*)", name, text)

    def expand(self, nodes: list[Node], names: dict, depth: int = 0) -> list[Node]:
        out: list[Node] = []
        for node in nodes:
            text = self.fill(node, names)
            here = replace(node, text=text)
            self.made += 1
            if depth > 20 or self.made > 20_000:
                here.fail("this repeats itself too often. A 'to' block cannot use itself.")
            if m := re.fullmatch(r"let ([A-Za-z_]\w*) = (.+)", text):
                names[m[1]] = m[2]
            elif text.startswith("repeat ") and node.block:
                m = re.fullmatch(rf"repeat ([A-Za-z_]\w*) from ({INT}) to ({INT})", text) or here.fail("write 'repeat i from 1 to 4:'.")
                for i in range(int(m[2]), int(m[3]) + 1):
                    out += self.expand(node.body, {**names, m[1]: i}, depth + 1)
            elif m := re.fullmatch(r"to ([A-Za-z_]\w*)", text) if node.block else None:
                self.blocks[m[1]] = node
            elif m := re.fullmatch(r"do ([A-Za-z_]\w*)", text):
                if m[1] not in self.blocks:
                    here.fail(f"there is no 'to {m[1]}:' above it.")
                out += self.expand(self.blocks[m[1]].body, dict(names), depth + 1)
            else:
                here.body = self.expand(node.body, dict(names), depth + 1)
                if node.block and not here.body:
                    here.fail("nothing is left under it.")
                out.append(here)
        return out

    # -- conditions

    def condition(self, text: str, ctx: Context, node: Node) -> list[list[str]]:
        """Alternatives (or), each a list of execute subcommands that must all hold (and)."""
        return [[self.term(t.strip(), ctx, node) for t in re.split(r"\s+and\s+", part)] for part in re.split(r"\s+or\s+", text)]

    def value(self, word: str, ctx: Context, node: Node) -> Optional[str]:
        """'holder objective' of a number or score."""
        if word in self.numbers:
            return f".{word} {self.id}"
        if word in self.scores:
            if not ctx.who:
                node.fail(f"'{word}' is a score that each player has. Use it under 'for players:' or an event of a player.")
            return f"@s {word}"
        return None

    def term(self, text: str, ctx: Context, node: Node) -> str:
        yes = not text.startswith("not ")
        text = text if yes else text[4:].strip()
        word, other = ("if", "unless") if yes else ("unless", "if")
        old = self.platform == "bedrock"
        if m := re.fullmatch(r"(\w+)\s*(==|=|!=|>=|<=|>|<)\s*(\S+)", text):
            left = self.value(m[1], ctx, node)
            if left is None:
                node.fail(f"'{m[1]}' is not a number or score. Declare it at the top: number {m[1]} = 0, or: score {m[1]}.")
            op = m[2]
            if re.fullmatch(INT, m[3]):
                n = int(m[3])
                span = {"=": n, "==": n, "!=": n, ">=": f"{n}..", ">": f"{n + 1}..", "<=": f"..{n}", "<": f"..{n - 1}"}[op]
                return f"{other if op == '!=' else word} score {left} matches {span}"
            right = self.value(m[3], ctx, node) or node.fail(f"'{m[3]}' is not a whole number, number or score.")
            return f"{other if op == '!=' else word} score {left} {'=' if op in ('==', '!=') else op} {right}"
        if m := re.fullmatch(rf"block {SPOT} is (.+)", text):
            return f"{word} block {m[1]} {m[2]} {m[3]} {m[4]}"
        if m := re.fullmatch(r"exists (@[aepn].*)", text):
            self.lint(m[1], node)
            return f"{word} entity {m[1]}"
        if m := re.fullmatch(rf"(any|no) player in {SPOT} to {SPOT}", text):
            return f"{word if m[1] == 'any' else other} entity @a[{self.where(m.groups()[1:], node)}]"
        mine = None
        if m := re.fullmatch(rf"in {SPOT} to {SPOT}", text):
            mine = f"{word} entity @s[{self.where(m.groups(), node)}]"
        elif m := re.fullmatch(r"tag ([\w.:-]+)", text):
            mine = f"{word} entity @s[tag={m[1]}]"
        elif m := re.fullmatch(r"on ([\w:]+)", text):
            mine = f"{word} block ~ ~-1 ~ {m[1]}"
        elif m := re.fullmatch(r"mode (survival|creative|adventure|spectator)", text):
            mine = f"{word} entity @s[{'m' if old else 'gamemode'}={m[1]}]"
        elif m := re.fullmatch(r"holding ([\w:]+)", text):
            item = m[1] if ":" in m[1] else f"minecraft:{m[1]}"
            if old:
                mine = f"{word} entity @s[hasitem={{item={item},location=slot.weapon.mainhand}}]"
            elif self.version >= 3837:
                mine = f"{word} items entity @s weapon.mainhand {item}"
            else:
                mine = f'{word} entity @s[nbt={{SelectedItem:{{id:"{item}"}}}}]'
        if mine is None:
            node.fail(f"cannot read the condition '{text}'. Conditions: wave >= 3, block X Y Z is NAME, exists @e[...], any player in A to B; for a player: in A to B, tag NAME, holding ITEM, on BLOCK, mode NAME.")
        if not ctx.who:
            node.fail(f"'{text}' needs a player. Put it in 'for players where {text}:', or use 'any player in ...' or 'exists @a[...]'.")
        return mine

    # -- steps

    def lint(self, text: str, node: Node) -> None:
        for pattern, edition in FOREIGN[self.platform]:
            if m := re.search(pattern, text):
                node.fail(f"'{m[1]}=' in a selector is {edition}'s way. This is a {self.platform.capitalize()} world.")

    def raw(self, node: Node, ctx: Context) -> str:
        text = node.text
        if sure := text.startswith("/"):
            text = text[1:]
        word = text.split()[0].removeprefix("minecraft:") if text.split() else ""
        if word in NOT_HERE:
            node.fail(f"command blocks are not allowed to use '{word}'.")
        if not sure and word not in KNOWN[self.platform]:
            other = "java" if self.platform == "bedrock" else "bedrock"
            near = difflib.get_close_matches(word, [*KNOWN[self.platform], "message", "title", "wait", "if", "for", "repeat", "do", *self.numbers, *self.scores], 3)
            hint = f"It exists only in {other.capitalize()}." if word in KNOWN[other] else f"Did you mean {' or '.join(near)}?" if near else "Start it with / if it really is a command."
            node.fail(f"'{word}' is not a step or a command. {hint}")
        self.lint(text, node)
        if not ctx.who and not text.startswith("execute"):
            if "@s" in text:
                node.fail("@s has nobody to point at here. Put it under 'for players:', or use @a or @p.")
            if re.search(r"(^|\s)[~^]", text):
                self.warnings.append(f"Line {node.line}: ~ is measured from the command block here, not from a player.")
        return ctx.wrap(text)

    def speak(self, kind: str, text: str, ctx: Context, node: Node) -> str:
        if ctx.who == "entity":
            node.fail("only players can see text. Use it outside 'for each'.")
        parts: list = []
        for i, piece in enumerate(re.split(r"\{(\w+)\}", text)):
            if i % 2:
                holder, objective = (self.value(piece, ctx, node) or node.fail(f"{{{piece}}} is not a number or score.")).split()
                parts.append({"score": {"name": holder, "objective": objective}})
            elif piece:
                parts.append({"text": piece})
        who = "@s" if ctx.who else "@a"
        write = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        body = write({"rawtext": parts}) if self.platform == "bedrock" else write(["", *parts])
        if kind == "message":
            return ctx.wrap(f"tellraw {who} {body}")
        return ctx.wrap(f"{'titleraw' if self.platform == 'bedrock' else 'title'} {who} {kind} {body}")

    def change(self, name: str, op: str, value: str, ctx: Context, node: Node) -> list[str]:
        target = self.value(name, ctx, node)
        if m := re.fullmatch(rf"random ({INT}) to ({INT})", value):
            if op != "=" or int(m[1]) > int(m[2]):
                node.fail("write it as 'x = random 1 to 6'.")
            if self.platform == "bedrock":
                return [ctx.wrap(f"scoreboard players random {target} {m[1]} {m[2]}")]
            if self.version < 3578:
                node.fail("random numbers need Java 1.20.2 or newer.")
            return [ctx.plus(f"store result score {target}").wrap(f"random value {m[1]}..{m[2]}")]
        if m := re.fullmatch(r"count (@[ae].*)", value):
            if op != "=" or name not in self.numbers:
                node.fail("only a number can count, written 'x = count @e[...]'.")
            self.lint(m[1], node)
            return [ctx.wrap(f"scoreboard players set {target} 0"), ctx.plus(f"as {m[1]}").wrap(f"scoreboard players add {target} 1")]
        if re.fullmatch(INT, value):
            n = int(value)
            if op == "=":
                return [ctx.wrap(f"scoreboard players set {target} {n}")]
            if op in ("+=", "-="):
                word = "add" if (op == "+=") == (n >= 0) else "remove"
                return [ctx.wrap(f"scoreboard players {word} {target} {abs(n)}")]
            if n == 0 and op != "*=":
                node.fail("nothing can be divided by 0.")
            self.constants.add(n)
            source = f".n{n} {self.id}".replace("-", "m", 1) if n < 0 else f".n{n} {self.id}"
        else:
            source = self.value(value, ctx, node) or node.fail(f"'{value}' is not a whole number, number, score, 'random 1 to 6' or 'count @e[...]'. Only one sum per line.")
        return [ctx.wrap(f"scoreboard players operation {target} {op} {source}")]

    def steps(self, nodes: list[Node], ctx: Context) -> list[str]:
        out: list[str] = []
        i = 0
        while i < len(nodes):
            node, text = nodes[i], nodes[i].text
            i += 1
            if text.startswith("if ") and node.block:
                chain = [(text[3:], node)]
                while i < len(nodes) and nodes[i].block and re.match(r"else\b", nodes[i].text):
                    chain.append((nodes[i].text[4:].strip(), nodes[i]))
                    i += 1
                    if not chain[-1][0]:
                        break
                    if not chain[-1][0].startswith("if "):
                        chain[-1][1].fail("write 'else:' or 'else if ...:'.")
                    chain[-1] = (chain[-1][0][3:], chain[-1][1])
                out += self.choose(chain, ctx)
            elif text.startswith("else") and node.block:
                node.fail("there is no 'if' right above it.")
            elif (m := re.fullmatch(r"for (players|each (@[aen].*?))(?: where (.+))?", text)) and node.block:
                if ctx.who:
                    node.fail("a 'for' cannot stand inside another 'for' or a player's event. Use 'if' there.")
                self.lint(text, node)
                inner = ctx.plus(f"as {m[2] or '@a'}", "at @s", who="entity" if m[2] and not m[2].startswith("@a") else "player")
                ways = self.condition(m[3], inner, node) if m[3] else [[]]
                out += self.guard(ways, node, None, inner)
            elif node.block:
                node.fail("this can only stand at the left edge, not inside another block.")
            elif re.match(r"wait\b", text):
                node.fail("wait only works directly under every, when or to, and not for players. For a player's event, use 'when any player in ... :' instead.")
            elif re.match(r"(number|score) ", text) and not text.startswith("scoreboard"):
                node.fail("declare it at the left edge.")
            elif (m := re.fullmatch(r"(\w+)\s*(=|\+=|-=|\*=|/=|%=)\s*(.+)", text)) and (m[1] in self.numbers or m[1] in self.scores):
                out += self.change(m[1], m[2], m[3], ctx, node)
            elif m := re.fullmatch(r'(message|title|subtitle|actionbar) "(.*)"', text):
                out.append(self.speak(m[1], m[2].replace('\\"', '"'), ctx, node))
            elif m := re.match(r"(\w+)\s*(=|\+=|-=|\*=|/=|%=)", text):
                node.fail(f"'{m[1]}' was not declared. Write at the top: number {m[1]} = 0, or: score {m[1]}.")
            else:
                out.append(self.raw(node, ctx))
        return out

    def choose(self, chain: list, ctx: Context) -> list[str]:
        (text, node), rest = chain[0], chain[1:]
        if not text:
            return self.steps(node.body, ctx)
        return self.guard(self.condition(text, ctx, node), node, rest or None, ctx)

    def guard(self, ways: list, node: Node, rest: Optional[list], ctx: Context) -> list[str]:
        """The body under a condition, and what else is to happen when it does not hold."""
        if len(ways) == 1 and not rest:
            saved = self.used
            body = self.steps(node.body, ctx.plus(*ways[0]))
            if len(body) == 1:
                return body
            self.used = saved
        if not ctx.who:
            flag = self.fresh("f")
            out = [self.put(flag, 0), *(ctx.plus(*w).wrap(self.put(flag, 1)) for w in ways)]
            out += self.steps(node.body, Context((self.is_(flag, 1),)))
            if rest:
                out += self.choose(rest, ctx.plus(self.is_(flag, 0)))
            return out
        yes, everyone = self.fresh_tag(), "@a" if ctx.who == "player" else "@e"
        out = [ctx.plus(*w).wrap(f"tag @s add {yes}") for w in ways]
        clean = [f"tag {everyone}[tag={yes}] remove {yes}"]
        other = None
        if rest:
            other = self.fresh_tag()
            out.append(ctx.plus(f"unless entity @s[tag={yes}]").wrap(f"tag @s add {other}"))
            clean.append(f"tag {everyone}[tag={other}] remove {other}")
        out += self.steps(node.body, Context((f"as {everyone}[tag={yes}]", "at @s"), ctx.who))
        if rest:
            out += self.choose(rest, Context((f"as {everyone}[tag={other}]", "at @s"), ctx.who))
        return out + clean

    # -- programs

    def timed(self, title: str, nodes: list[Node], ctx: Context, first: list[str], last: list[str], period: Optional[int]) -> None:
        """Steps with waits in between; each part after a wait is a row of its own with a countdown."""
        parts: list = [[]]
        for node in nodes:
            m = re.fullmatch(r"wait (\d+) (tick|second|minute)s?", node.text)
            if not m:
                parts[-1].append(node)
                continue
            ticks = max(1, int(m[1]) * {"tick": 1, "second": 20, "minute": 1200}[m[2]])
            if period and ticks >= period:
                node.fail("the wait is as long as the time between two runs, so it would start over before it ends.")
            parts += [ticks, []]
        out = [*first, *self.steps(parts[0], ctx)]
        for n in range(1, len(parts), 2):
            clock = self.fresh("w")
            self.waits.append(clock)
            out.append(ctx.wrap(self.put(clock, parts[n])))
            if n == 1:
                out += last
            self.programs.append(Program(title, out))
            title = f"{title.split(' (part')[0]} (part {n // 2 + 2})"
            ctx = Context((self.is_(clock, 0),))
            out = [f"execute {self.is_(clock, '0..')} run scoreboard players remove {clock} {self.id} 1", *self.steps(parts[n + 1], ctx)]
        if len(parts) == 1:
            out += last
        self.programs.append(Program(title, out))

    def event(self, title: str, select: list[str], tag: str, body: list[Node], after: list[str]) -> None:
        ctx = Context((f"as @a[tag={tag}]", "at @s"), "player")
        self.programs.append(Program(title, [*select, *self.steps(body, ctx), *after, f"tag @a[tag={tag}] remove {tag}"]))

    def top(self, node: Node) -> None:
        text, body = node.text, node.body
        if text == "every tick":
            for n in body:
                if n.text.startswith("wait"):
                    n.fail("something that runs every tick cannot wait.")
            self.programs.append(Program(text, self.steps(body, Context())))
        elif m := re.fullmatch(r"every (\d+)? ?(tick|second|minute)s?", text):
            period = int(m[1] or 1) * {"tick": 1, "second": 20, "minute": 1200}[m[2]]
            if period < 2:
                node.fail("write 'every tick:'.")
            clock = self.fresh("e")
            self.timed(text, body, Context((self.is_(clock, f"{period}.."),)), [f"scoreboard players add {clock} {self.id} 1"],
                       [f"execute {self.is_(clock, f'{period}..')} run {self.put(clock, 0)}"], period)  # fmt: skip
        elif m := re.fullmatch(rf"when powered at {SPOT}", text):
            signal = self.fresh("t")
            self.triggers.append(((int(m[1]), int(m[2]), int(m[3])), self.put(signal, 1), text))
            self.timed(text, body, Context((self.is_(signal, 1),)), [], [self.put(signal, 0)], None)
        elif text == "when player joins":
            new, known = self.fresh_tag(), f"{self.id}_known"
            self.event(text, [f"tag @a[tag=!{known}] add {new}"], new, body, [f"tag @a[tag={new}] add {known}"])
        elif m := re.fullmatch(rf"when player (enters|leaves) {SPOT} to {SPOT}", text):
            box, now, inside = self.where(m.groups()[1:], node), self.fresh_tag(), self.fresh_tag()
            came = f"execute as @a[tag=!{inside}] at @s if entity @s[{box}] run tag @s add "
            went = f"execute as @a[tag={inside}] at @s unless entity @s[{box}] run tag @s "
            if m[1] == "enters":
                self.event(text, [came + now], now, body, [f"tag @a[tag={now}] add {inside}", f"{went}remove {inside}"])
            else:
                self.event(text, [f"{went}add {now}", f"tag @a[tag={now}] remove {inside}"], now, body, [came + inside])
        elif text.startswith("when "):
            now, before = self.fresh("c"), self.fresh("l")
            ways = self.condition(text[5:], Context(), node)
            first = [self.put(now, 0), *(Context().plus(*w).wrap(self.put(now, 1)) for w in ways)]
            keep = f"scoreboard players operation {before} {self.id} = {now} {self.id}"
            self.timed(text, body, Context((self.is_(now, 1), self.is_(before, 0))), first, [keep], None)
        else:
            node.fail("start a program with start, every ..., when ... or to NAME.")

    def compile(self, source: str, loaded: list = ()) -> Result:
        starts: list[Node] = []
        tops = self.expand(parse(source), self.names)
        jobs = []
        for node in tops:
            if m := re.fullmatch(rf"(number|score) ([a-z_]\w*)(?: = ({INT}))?", node.text):
                name = m[2]
                if name in self.numbers or name in self.scores or name == self.id:
                    node.fail(f"the name '{name}' is already used.")
                if re.fullmatch(r"[a-z]\d+|go|ready", name):
                    node.fail("names like a1, go and ready are used by the machine itself. Pick a longer one.")
                if m[1] == "number":
                    self.numbers[name] = int(m[3] or 0)
                else:
                    self.scores[name] = int(m[3]) if m[3] else 0
            elif not node.block:
                node.fail("steps go under a program such as 'every tick:' or 'when powered at 5 64 3:'. At the left edge only number, score and let can stand alone.")
            elif node.text == "start":
                starts += node.body
            else:
                jobs.append(node)
        for node in jobs:
            self.top(node)
        begin, extra = [], self.programs
        if starts:
            self.programs = []
            self.timed("start", starts, Context((self.is_(".go", 1),)), [], [], None)
            begin, later = self.programs[0].commands, self.programs[1:]
            self.programs = [*extra, *later]
        self.programs.insert(0, Program("setup", self.setup(source, begin, loaded)))
        total = sum(len(p.commands) for p in self.programs)
        if total > MAX_COMMANDS:
            raise ScriptError(f"That makes {total} command blocks; the limit is {MAX_COMMANDS}.")
        limit = 32_500
        for p in self.programs:
            for c in p.commands:
                if len(c) > limit:
                    raise ScriptError(f"A command in '{p.title}' is longer than {limit} characters.")
        return Result(self.programs, self.triggers, list(dict.fromkeys(self.warnings)))

    def setup(self, source: str, begin: list[str], loaded: list) -> list[str]:
        """Makes the scoreboards, and gives the numbers their first value once per version of the script."""
        stamp = zlib.crc32(source.encode()) % 2_000_000_000 + 1
        # Otherwise every run is reported in chat. Java renamed the rule; the name a version does not know just fails.
        rules = ["commandblockoutput"] if self.platform == "bedrock" else ["commandBlockOutput", "minecraft:command_block_output"]
        once = [f"gamerule {r} false" for r in rules]
        once += [f"scoreboard objectives add {s} dummy" for s in self.scores] + list(loaded)
        once += [self.put(f".{k}", v) for k, v in self.numbers.items()]
        once += [self.put(f".n{'m' if n < 0 else ''}{abs(n)}", n) for n in sorted(self.constants)]
        once += [self.put(w, -1) for w in self.waits]
        once += [self.put(h, 0) for h in self.zeroed()]
        go = Context((self.is_(".go", 1),))
        return [
            f"scoreboard objectives add {self.id} dummy",
            f"scoreboard players add .ready {self.id} 0",
            self.put(".go", 0),
            f"execute unless score .ready {self.id} matches {stamp} run {self.put('.go', 1)}",
            *map(go.wrap, once), *begin,
            go.wrap(self.put(".ready", stamp)),
            *(f"scoreboard players add @a {s} 0" if not v else f"execute as @a unless score @s {s} matches ..2147483647 run scoreboard players set @s {s} {v}" for s, v in self.scores.items()),
        ]  # fmt: skip

    def zeroed(self) -> list[str]:
        """Counters and signals, which must exist before something is compared with them."""
        text = "\n".join(c for p in self.programs for c in p.commands) + "\n".join(t[1] for t in self.triggers)
        return sorted(set(re.findall(rf"(\.[elt]\d+) {self.id}\b", text)))


def compile_script(source: str, id: str, platform: str, version, loaded: list = ()) -> Result:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,19}", id):
        raise ScriptError("The id may have up to 20 small letters, digits and _, starting with a letter, as it is used in scoreboard names.")
    return Compiler(id, platform, version if isinstance(version, int) else 0).compile(source, loaded)
