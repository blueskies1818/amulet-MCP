"""Boolean masks for the shapes that fit inside an inclusive box lo..hi."""

from __future__ import annotations

import numpy as np

SHAPES = (
    "box hollow_box walls frame sphere hollow_sphere cylinder hollow_cylinder "
    "pyramid hollow_pyramid cone hollow_cone spire hollow_spire dome hollow_dome "
    "tube gable_x hollow_gable_x gable_z hollow_gable_z arch_x arch_z line"
).split()


def _box(X, Y, Z, lo, hi):
    return (
        (X >= lo[0]) & (X <= hi[0])
        & (Y >= lo[1]) & (Y <= hi[1])
        & (Z >= lo[2]) & (Z <= hi[2])
    )


def _norm(V, a, b):
    return ((V - (a + b) / 2) / ((b - a + 1) / 2)) ** 2


def _sphere(X, Y, Z, lo, hi):
    return sum(_norm(v, a, b) for v, a, b in zip((X, Y, Z), lo, hi)) <= 1


def _cylinder(X, Y, Z, lo, hi):
    return (
        (_norm(X, lo[0], hi[0]) + _norm(Z, lo[2], hi[2]) <= 1)
        & (Y >= lo[1]) & (Y <= hi[1])
    )


def _pyramid(X, Y, Z, lo, hi):
    k = Y - lo[1]
    return (
        (k >= 0) & (Y <= hi[1])
        & (X >= lo[0] + k) & (X <= hi[0] - k)
        & (Z >= lo[2] + k) & (Z <= hi[2] - k)
    )


def _round_roof(power):
    """Round, full width at the bottom and a point at the top. Higher powers flare out more."""

    def solid(X, Y, Z, lo, hi):
        t = np.clip((Y - lo[1]) / max(1, hi[1] - lo[1]), 0, 1)
        r = np.maximum((1 - t) ** power, 1.2 / max(hi[0] - lo[0] + 1, hi[2] - lo[2] + 1))
        return (
            (_norm(X, lo[0], hi[0]) + _norm(Z, lo[2], hi[2]) <= r * r)
            & (Y >= lo[1]) & (Y <= hi[1])
        )

    return solid


def _dome(X, Y, Z, lo, hi):
    up = np.clip((Y - lo[1]) / (hi[1] - lo[1] + 0.5), 0, None) ** 2
    return (_norm(X, lo[0], hi[0]) + _norm(Z, lo[2], hi[2]) + up <= 1) & (Y >= lo[1]) & (Y <= hi[1])


def _gable(X, Y, Z, lo, hi, across, along, V, W):
    """A pitched roof; the ridge runs along one axis and the sides slope to fit the height."""
    half = (hi[across] - lo[across]) / 2
    k = np.floor((Y - lo[1]) * half / max(1, hi[1] - lo[1]) + 1e-9)
    return (
        (Y >= lo[1]) & (Y <= hi[1]) & (V >= lo[across] + k) & (V <= hi[across] - k)
        & (W >= lo[along]) & (W <= hi[along])
    )


def _gable_x(X, Y, Z, lo, hi):
    return _gable(X, Y, Z, lo, hi, 2, 0, Z, X)


def _gable_z(X, Y, Z, lo, hi):
    return _gable(X, Y, Z, lo, hi, 0, 2, X, Z)


def _arch(X, Y, Z, lo, hi, across, V):
    """A filled doorway shape: straight sides with a round top. Fill it with air to cut an arch."""
    r = (hi[across] - lo[across] + 1) / 2
    spring = hi[1] + 0.5 - r
    d = ((V - (lo[across] + hi[across]) / 2) / r) ** 2
    return _box(X, Y, Z, lo, hi) & ((Y <= spring) | (d + ((Y - spring) / r) ** 2 <= 1))


def _hollow(solid, X, Y, Z, lo, hi, thickness=1, caps=True):
    inner = np.ones(X.shape, bool)
    t = thickness
    steps = [(t, 0, 0), (-t, 0, 0), (0, 0, t), (0, 0, -t)]
    if caps:
        steps += [(0, t, 0), (0, -t, 0)]
    for dx, dy, dz in steps:
        inner &= solid(X + dx, Y + dy, Z + dz, lo, hi)
    return solid(X, Y, Z, lo, hi) & ~inner


def shape_mask(shape: str, X, Y, Z, p1, p2, thickness: int = 1):
    lo = tuple(map(min, p1, p2))
    hi = tuple(map(max, p1, p2))
    if shape == "box":
        return np.ones(X.shape, bool)
    if shape == "hollow_box":
        return _hollow(_box, X, Y, Z, lo, hi, thickness)
    edges = [(v == a) | (v == b) for v, a, b in zip((X, Y, Z), lo, hi)]
    if shape == "walls":
        return _hollow(_box, X, Y, Z, lo, hi, thickness, caps=False)
    if shape == "tube":
        return _hollow(_cylinder, X, Y, Z, lo, hi, thickness, caps=False)
    if shape == "arch_x":
        return _arch(X, Y, Z, lo, hi, 0, X)
    if shape == "arch_z":
        return _arch(X, Y, Z, lo, hi, 2, Z)
    if shape == "frame":
        return sum(e.astype(int) for e in edges) >= 2
    if shape == "line":
        steps = max(abs(b - a) for a, b in zip(p1, p2))
        mask = np.zeros(X.shape, bool)
        for i in range(steps + 1):
            t = i / steps if steps else 0
            x, y, z = (int(np.floor(a + (b - a) * t + 0.5)) for a, b in zip(p1, p2))
            mask |= (X == x) & (Y == y) & (Z == z)
        return mask
    solids = {
        "sphere": _sphere, "cylinder": _cylinder, "pyramid": _pyramid,
        "cone": _round_roof(1), "spire": _round_roof(1.7), "dome": _dome,
        "gable_x": _gable_x, "gable_z": _gable_z,
    }
    solid = solids.get(shape.removeprefix("hollow_"))
    if solid is None:
        raise ValueError(f"Unknown shape '{shape}'. Use one of: {', '.join(SHAPES)}.")
    if shape.startswith("hollow_"):
        return _hollow(solid, X, Y, Z, lo, hi, thickness)
    return solid(X, Y, Z, lo, hi)
