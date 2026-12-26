"""Run many edits as one: variables, sums, loops, conditions and mirror symmetry, with one undo step for the lot."""

from __future__ import annotations

import ast
import itertools
import math
import operator
import random
import re
from typing import Any, Callable

import numpy as np

from amulet_mcp.core.objects import _keys

LIMIT = 2000
OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_,
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}  # fmt: skip
CALLS = {
    "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)), "sqrt": math.sqrt,
    "abs": abs, "min": min, "max": max, "round": round, "floor": math.floor, "ceil": math.ceil, "int": int,
}  # fmt: skip


def evaluate(text: str, names: dict, rnd: random.Random) -> Any:
    """A small calculator: numbers, names, comparisons, 'a if b else c', list[index] and a few functions. Angles are in degrees."""
    if len(text) > 500:
        raise ValueError("That expression is too long.")
    try:
        tree = ast.parse(text.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        raise ValueError(f"Cannot read the expression '{text}'.") from None

    def go(n: ast.AST) -> Any:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float, str, bool)):
            return n.value
        if isinstance(n, ast.Name):
            if n.id == "pi":
                return math.pi
            if n.id not in names:
                raise ValueError(f"'{n.id}' is not known in '{text}'. Known: {', '.join(names) or 'nothing yet'}.")
            return names[n.id]
        if isinstance(n, (ast.List, ast.Tuple)):
            return [go(e) for e in n.elts]
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = go(n.left), go(n.right)
            if isinstance(n.op, ast.Add) and isinstance(a, str) and isinstance(b, str) and len(a) + len(b) < 10_000:
                return a + b
            if not all(isinstance(v, (int, float)) for v in (a, b)):
                raise ValueError(f"'{text}' can only calculate with numbers.")
            if isinstance(n.op, ast.Pow) and (abs(b) > 16 or abs(a) > 1e6) or max(abs(a), abs(b)) > 1e15:
                raise ValueError(f"The numbers in '{text}' get too large.")
            return OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](go(n.operand))
        if isinstance(n, ast.BoolOp):
            values = (go(v) for v in n.values)
            return all(values) if isinstance(n.op, ast.And) else any(values)
        if isinstance(n, ast.Compare) and all(type(o) in OPS for o in n.ops):
            row = [go(n.left), *map(go, n.comparators)]
            return all(OPS[type(o)](a, b) for o, a, b in zip(n.ops, row, row[1:]))
        if isinstance(n, ast.IfExp):
            return go(n.body) if go(n.test) else go(n.orelse)
        if isinstance(n, ast.Subscript):
            row, at = go(n.value), go(n.slice)
            if isinstance(row, (list, str)) and isinstance(at, int) and row:
                return row[at % len(row)]  # runs round, handy for repeating a list of colours
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            args = [go(a) for a in n.args]
            if n.func.id == "rand" and len(args) == 2:
                return rnd.randint(*map(int, args)) if all(isinstance(a, int) for a in args) else rnd.uniform(*args)
            if n.func.id in CALLS:
                return CALLS[n.func.id](*args)
        raise ValueError(f"'{text}' uses something that is not allowed here. Use numbers, names, + - * / // % **, comparisons, a if b else c, rand(a,b), {', '.join(CALLS)}.")

    try:
        return go(tree)
    except (ZeroDivisionError, OverflowError, TypeError, RecursionError) as e:
        raise ValueError(f"'{text}' cannot be worked out: {e}.") from None


def _whole(v: Any) -> Any:
    return int(v) if isinstance(v, float) and v.is_integer() else v


def expand(value: Any, names: dict, rnd: random.Random) -> Any:
    """'=expr' becomes its value; {expr} inside other text is filled in. Text such as {a:1} is left alone."""
    if isinstance(value, dict):
        return {expand(k, names, rnd): expand(v, names, rnd) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, names, rnd) for v in value]
    if not isinstance(value, str):
        return value
    if value.startswith("=") and len(value) > 1:
        return _whole(evaluate(value[1:], names, rnd))

    def fill(m: re.Match) -> str:
        try:
            ast.parse(m[1].strip(), mode="eval")
        except (SyntaxError, ValueError):
            return m[0]
        return str(_whole(evaluate(m[1], names, rnd)))

    return re.sub(r"\{([^{}]+)\}", fill, value)


def _rows(spec: dict, names: dict, rnd: random.Random):
    """Every combination of the loop's variables. A list is walked; {from, to, step} and a plain count are numbers."""
    rows = []
    for name, over in spec.items():
        if not re.fullmatch(r"[A-Za-z_]\w*", name) or name in CALLS:
            raise ValueError(f"'{name}' cannot be a variable name.")
        over = expand(over, names, rnd)
        if isinstance(over, dict):
            step = over.get("step", 1)
            if set(over) - {"from", "to", "step"} or "to" not in over or not step:
                raise ValueError(f"Loop '{name}': use a list, a count, or {{'from': 0, 'to': 10, 'step': 2}} (to is included).")
            start = over.get("from", 0)
            count = math.floor((over["to"] - start) / step + 1e-9) + 1
            if count > LIMIT:
                raise ValueError(f"Loop '{name}' has {count} rounds; the limit is {LIMIT}.")
            over = [_whole(start + i * step) for i in range(max(0, count))]
        elif isinstance(over, int) and not isinstance(over, bool):
            over = list(range(min(over, LIMIT + 1)))
        if not isinstance(over, list):
            raise ValueError(f"Loop '{name}' needs a list, a count, or from/to/step.")
        rows.append([(name, v) for v in over])
    return (dict(row) for row in itertools.product(*rows))


def run(world, steps: list[dict], variables: dict, mirror: dict, seed: int, call: Callable[[str, dict], Any], tools: list[str]) -> dict:
    rnd = random.Random(seed)
    log: list = []

    def walk(items: list, names: dict, where: str) -> None:
        for n, step in enumerate(items):
            here = f"{where}{n + 1}"
            if not isinstance(step, dict):
                raise ValueError(f"Step {here} must be an object.")
            unknown = set(step) - {"tool", "args", "for", "if", "set", "steps"}
            if unknown:
                raise ValueError(f"Step {here} has unknown keys {sorted(unknown)}. Use tool and args, or steps, with optional for, if and set.")
            if ("tool" in step) == ("steps" in step) and "set" not in step:
                raise ValueError(f"Step {here} needs either a tool or steps.")
            for row in _rows(step.get("for", {}), names, rnd):
                inner = {**names, **row}
                if "if" in step and not evaluate(str(step["if"]).removeprefix("="), inner, rnd):
                    continue
                if "set" in step:
                    new = {k: expand(v, {**inner}, rnd) for k, v in step["set"].items()}
                    inner.update(new)
                    if "tool" not in step and "steps" not in step:
                        names.update(new)  # stays set for the steps after this one
                        continue
                if "steps" in step:
                    walk(step["steps"], inner, f"{here}.")
                    continue
                if step["tool"] not in tools:
                    raise ValueError(f"Step {here}: '{step['tool']}' cannot be used here. Tools: {', '.join(tools)}.")
                if len(log) >= LIMIT:
                    raise ValueError(f"More than {LIMIT} edits in one run. Use larger shapes, or split it up.")
                try:
                    result = call(step["tool"], expand(step.get("args", {}), inner, rnd))
                except Exception as e:
                    at = ", ".join(f"{k}={v}" for k, v in row.items())
                    raise ValueError(f"Step {here} ({step['tool']}{f' with {at}' if at else ''}) failed, so nothing was changed: {e}") from e
                log.append((here, step["tool"], result))

    def work():
        before = set(world.objects.all)
        walk(steps, dict(variables), "")
        if not log:
            raise ValueError("The steps did nothing.")
        out: dict = {"edits": len(log)}
        if mirror:
            out["mirrored"] = [_mirror(world, axis, at, before) for axis, at in mirror.items()]
        made = [k for k in world.objects.all if k not in before]
        if made:
            out["objects"] = made if len(made) <= 40 else [*made[:40], f"... {len(made)} in all"]
        notes = []
        for here, name, result in log:
            if isinstance(result, dict):
                notes += [f"step {here} {name}: {result[k]}" for k in ("warning", "skipped", "note") if result.get(k)]
        if notes:
            out["notes"] = [*dict.fromkeys(notes)][:20]
        if len(log) <= 12:
            out["results"] = [{"step": here, "tool": name, **_short(result)} for here, name, result in log]
        return out

    return world._edit(work)


def _short(result: Any) -> dict:
    if not isinstance(result, dict):
        return {}
    return {k: v for k, v in result.items() if isinstance(v, (int, float, str, bool)) or k in ("from", "to", "flat_top", "anchors")}


def _mirror(world, axis: str, at: float, before: set) -> dict:
    """Copy what this run placed across a line, blocks and new objects alike."""
    if axis not in ("x", "z") or isinstance(at, bool) or not isinstance(at, (int, float)) or at * 2 != int(at * 2):
        raise ValueError("mirror is e.g. {'x': 100} (the middle block) or {'x': 100.5} (between blocks 100 and 101); x, z or both.")
    objects, i, twice = world.objects, 0 if axis == "x" else 2, int(at * 2)
    fresh = [o for k, o in objects.all.items() if k not in before]
    dims = {d for d, _, _ in world.touched.parts}
    points = {d: world.touched.points(d) for d in dims}
    # The side with more on it is the original.
    lean = sum(int(np.sign(p[:, i] * 2 - twice).sum()) for p in points.values())
    side = 1 if lean >= 0 else -1
    copied, twins, left = 0, [], []
    for dim, pos in points.items():
        owned = objects._owned(dim, set())
        pos = pos[(np.sign(pos[:, i] * 2 - twice) == side) & ~np.isin(_keys(pos), owned)]
        if not len(pos):
            continue
        blocks, extras = objects._live(dim, pos)
        turned, blocks = objects._turn(pos.copy(), blocks, 0, axis)
        turned = turned.astype(np.int32)
        turned[:, i] = twice - pos[:, i]
        free = ~np.isin(_keys(turned), owned)
        order = np.nonzero(free)[0]
        extras = {n: extras[k] for n, k in enumerate(order.tolist()) if k in extras}
        objects._write(dim, turned[order], blocks[order], extras, True)
        copied += len(order)
    names: dict = {}
    for o in fresh:
        if len(o.cells.pos):
            share = float((np.sign(o.cells.pos[:, i] * 2 - twice) == side).mean())
            if share < 0.1:
                continue  # already on the far side
            if share < 0.6:
                left.append(o.id)
                continue
        names[o.id] = objects._new_id(f"{o.id}_mirror" if f"{o.id}_mirror" not in objects.all else f"{o.id}_mirror_{axis}")
    for o in fresh:
        if o.id not in names:
            continue
        shift = np.zeros(3, np.int32)
        shift[i] = twice - 2 * o.origin[i]
        o = objects.all[o.id]
        blocks, extras = objects._live(o.dimension, o.cells.pos)
        objects._set(objects._shifted(o, names[o.id], blocks, extras, o.origin, shift, 0, axis, names.get(o.parent, o.parent)))
        twins.append(names[o.id])
    objects.dirty = True
    return {
        "across": f"{axis}={at}", "loose_blocks": copied, "objects": twins,
        **({"not_mirrored": left, "why": "they stand on the line themselves"} if left else {}),
    }  # fmt: skip
