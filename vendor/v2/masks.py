"""Pixel permissions and quilting, independent of torch and of whole-tile rings."""

from dataclasses import dataclass
import numpy as np
from scipy import ndimage as ndi

FREE, NEW, PINNED = 0, 1, 2


class MissingContext(ValueError):
    """A candidate canvas does not surround all actual writes with real context."""


class NoContinuousCut(ValueError):
    """No permitted path can cross the seam with at most one pixel of lateral motion."""


def runs(flags):
    edges = np.flatnonzero(np.diff(np.r_[False, flags, False]))
    return zip(edges[::2], edges[1::2])


def interfaces(labels):
    """Yield straight pinned/new edges as (axis, coordinate, start, end, inward).

    axis=1 means an x edge (run along y); inward points into the pinned side.
    Pixel labels, rather than tile indices, also cover 512px ring fragments.
    """
    for axis in (0, 1):
        a = labels if axis == 1 else labels.T
        for x in np.flatnonzero(np.any(a[:, 1:] != a[:, :-1], axis=0)) + 1:
            for sign in (-1, 1):
                left, right = (PINNED, NEW) if sign == -1 else (NEW, PINNED)
                for start, end in runs((a[:, x - 1] == left) & (a[:, x] == right)):
                    yield axis, int(x), int(start), int(end), sign


def facing_bands(labels, margin):
    """Only cardinal interfaces with retained NEW pixels open a pinned band."""
    band = np.zeros(labels.shape, bool)
    if margin == 0:
        return band
    for axis, at, start, end, sign in interfaces(labels):
        view = band if axis == 1 else band.T
        lo, hi = (at - margin, at) if sign == -1 else (at, at + margin)
        view[start:end, max(0, lo) : min(view.shape[1], hi)] = True
    return band & (labels == PINNED)


@dataclass
class Permissions:
    labels: np.ndarray
    write: np.ndarray
    immutable: np.ndarray
    margin: int = 192
    context: int = 256

    def validate(self):
        if self.labels.ndim != 2 or not np.isin(self.labels, [FREE, NEW, PINNED]).all():
            raise ValueError("labels must be a 2D free=0/new=1/pinned=2 array")
        if self.margin < 0 or self.context <= 0:
            raise ValueError("nonnegative margin and positive real context required")
        for a in (self.write, self.immutable):
            if a.shape != self.labels.shape or a.dtype != bool:
                raise ValueError("write/immutable must be bool arrays matching labels")
        permitted = (self.labels == NEW) | facing_bands(self.labels, self.margin)
        if np.any(self.write & (~permitted | self.immutable)):
            raise ValueError(
                "write touches free pixels, a closed pinned side, or an immutable core"
            )
        y, x = np.nonzero(self.write)
        h, w = self.labels.shape
        c = self.context
        if len(y) and (
            y.min() < c or x.min() < c or y.max() >= h - c or x.max() >= w - c
        ):
            raise MissingContext(
                "missing real context beyond a write extent or band endpoint"
            )
        return self

    @property
    def latent_core(self):
        # Free context is sampled but discarded. Pinned pixels closed by policy stay conditioned.
        return (self.labels == PINNED) & ~self.write


def make_permissions(labels, authorised, immutable=None, margin=192, context=256):
    labels = np.asarray(labels, dtype=np.uint8)
    immutable = np.zeros(labels.shape, bool) if immutable is None else immutable
    write = ((labels == NEW) | facing_bands(labels, margin)) & authorised & ~immutable
    return Permissions(labels, write, immutable, margin, context).validate()


def validate_sampling(shape, stride=512, steps=8, latent_grid=16):
    if len(shape) != 2 or min(shape) < 1024 or any(n % 512 for n in shape):
        raise ValueError("canvas sides must be >=1024 and multiples of 512")
    if stride <= 0 or stride > 1024 or stride % latent_grid:
        raise ValueError(
            "stride must be positive, <=1024, and aligned to the latent grid"
        )
    if steps <= 0:
        raise ValueError("steps must be positive")


def window_starts(n, stride, win=1024):
    s = list(range(0, n - win + 1, stride))
    return s if s[-1] == n - win else s + [n - win]


def dp_cut(cost):
    """One continuous minimum-cost path, no per-tile path jumps."""
    h, w = cost.shape
    acc = cost[0].copy()
    back = np.zeros((h, w), np.int32)
    for row in range(1, h):
        choices = np.stack([np.r_[np.inf, acc[:-1]], acc, np.r_[acc[1:], np.inf]])
        choice = choices.argmin(0)
        back[row] = np.arange(w) + choice - 1
        acc = cost[row] + choices[choice, np.arange(w)]
    if not np.isfinite(acc).any():
        raise NoContinuousCut("no continuous cut inside authorised band")
    path = np.zeros(h, np.int32)
    path[-1] = acc.argmin()
    for row in range(h - 1, 0, -1):
        path[row - 1] = back[row, path[row]]
    return path


def quilt(base, drawn, permissions, *, report=None, skipped=None):
    """Composite only the explicit write mask. Everything else is byte-for-byte base."""
    p = permissions.validate()
    if base.shape != drawn.shape or base.shape != p.labels.shape + (3,):
        raise ValueError("RGB canvas/mask dimensions differ")
    if report is None:
        report = {}
    report.update(splits=[], unpasted=[])
    if skipped is None:
        skipped = np.zeros(p.labels.shape, bool)
    if skipped.shape != p.labels.shape or skipped.dtype != bool:
        raise ValueError("skipped mask must be bool and match the canvas")
    skipped[:] = False
    cost = ndi.uniform_filter(
        np.abs(base.astype(np.float32) - drawn.astype(np.float32)).sum(-1), 9
    )
    alpha = (p.labels == NEW).astype(np.float32)
    for axis, at, start, end, sign in interfaces(p.labels):
        av, cv, wr, sv = (
            (a if axis == 1 else a.T)
            for a in (alpha, cost, p.write & (p.labels == PINNED), skipped)
        )
        lo, hi = (at - p.margin, at) if sign == -1 else (at, at + p.margin)
        lo, hi = max(0, lo), min(av.shape[1], hi)
        if hi <= lo:
            continue
        # Policy holes (infrastructure, immutable island sides) split the seam into runs.
        opened = wr[start:end, lo:hi].any(1)
        for r0, r1 in runs(opened):
            y0, y1 = start + r0, start + r1
            allowed = wr[y0:y1, lo:hi]
            previous = allowed[:-1]
            reachable = previous.copy()
            reachable[:, 1:] |= previous[:, :-1]
            reachable[:, :-1] |= previous[:, 1:]
            breaks = np.flatnonzero(~(reachable & allowed[1:]).any(1)) + y0 + 1

            def bounds(a, b):
                return (
                    [lo, int(a), hi, int(b)] if axis == 1 else [int(a), lo, int(b), hi]
                )

            for split in breaks:
                report["splits"].append(
                    {
                        "axis": int(axis),
                        "edge_px": at,
                        "bounds_px": bounds(split - 1, split + 1),
                    }
                )
            ends = [y0, *map(int, breaks), y1]
            for a, b in zip(ends, ends[1:]):
                c = cv[a:b, lo:hi].copy()
                c[~wr[a:b, lo:hi]] = np.inf
                try:
                    path = dp_cut(c)
                except NoContinuousCut:
                    sv[a:b, lo:hi] |= wr[a:b, lo:hi]
                    report["unpasted"].append(
                        {
                            "axis": int(axis),
                            "edge_px": at,
                            "bounds_px": bounds(a, b),
                            "pixels": int(wr[a:b, lo:hi].sum()),
                            "reason": "no_continuous_cut",
                        }
                    )
                    continue
                for y, x in enumerate(path, a):
                    if sign == -1:
                        av[y, lo + x : hi] = 1
                    else:
                        av[y, lo : lo + x + 1] = 1
    alpha = ndi.uniform_filter(alpha, 7) * p.write
    alpha[p.labels == NEW] = p.write[p.labels == NEW]
    # Apply after feathering and all perpendicular interfaces, so neither can
    # leak a nonzero paste into a segment deliberately left as the base.
    alpha[skipped] = 0
    report.update(split_count=len(report["splits"]), unpasted_pixels=int(skipped.sum()))
    out = base.copy()
    out[p.write] = (
        np.clip(
            base[p.write] * (1 - alpha[p.write, None])
            + drawn[p.write] * alpha[p.write, None],
            0,
            255,
        )
        .round()
        .astype(np.uint8)
    )
    if not np.array_equal(out[~p.write], base[~p.write]):
        raise AssertionError("protected pixels changed")
    return out, alpha
