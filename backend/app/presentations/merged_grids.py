"""Find closed table frames and validate individual ruling segments at scan resolution."""

from itertools import pairwise

import cv2
import numpy as np


def _axes(mask):
    indices = np.flatnonzero(mask.any(axis=1))
    return tuple(int(np.mean(group)) for group in
                 np.split(indices, np.where(np.diff(indices) > 4)[0]+1) if group.size)


def _edges(mask, xs, ys):
    edges = []
    for y in ys:
        strip = mask[max(0, y-4):y+5].max(axis=0)
        row = []
        for left, right in pairwise(xs):
            fraction = strip[left+5:right-4].mean()
            if 0.12 <= fraction <= 0.86:
                return None
            row.append(fraction > 0.86)
        edges.append(row)
    return edges


def _owners(horizontal, vertical):
    """Tile the frame with rectangles. All four edges must agree at every slot."""
    nr, nc = len(horizontal)-1, len(vertical[0])-1
    owners = {}
    for i in range(nr):
        for j in range(nc):
            if (i, j) in owners:
                continue
            right = next((k for k in range(j+1, nc+1) if vertical[i][k]), None)
            bottom = next((k for k in range(i+1, nr+1) if horizontal[k][j]), None)
            if right is None or bottom is None:
                return None
            for r in range(i, bottom):
                for c in range(j, right):
                    if ((r, c) in owners or horizontal[r][c] != (r == i)
                            or vertical[r][c] != (c == j)
                            or horizontal[r+1][c] != (r+1 == bottom)
                            or vertical[r][c+1] != (c+1 == right)):
                        return None
                    owners[r, c] = (i, j)
    return owners


def merged_frames(image):
    """Yield candidate grid and owners. None blocks unsafe fragments inside a broken frame."""
    if min(image.size) < 100 or image.width*image.height > 2500**2:
        return
    ink = (np.asarray(image.convert("L")) < 180).astype(np.uint8)
    h, v = (cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
            for shape in ((1, 42), (35, 1)))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(h | v)
    for label, (x, y, w, height, _) in enumerate(stats[1:], 1):
        if w < max(100, image.width//5) or height < 60:
            continue
        rect = np.s_[y:y+height, x:x+w]
        component = labels[rect] == label
        hm, vm = h[rect] & component, v[rect] & component
        xs, ys = _axes(vm.T), _axes(hm)
        if not (3 <= len(xs) <= 9 and 4 <= len(ys) <= 81):
            continue
        if any(b-a < 15 for axis in (xs, ys) for a, b in pairwise(axis)):
            continue
        hor, ver = _edges(hm, xs, ys), _edges(vm.T, ys, xs)
        grid = tuple(int(x)+i for i in xs), tuple(int(y)+i for i in ys)
        owners = None
        if hor and ver:
            owners = _owners(hor, list(zip(*ver, strict=True)))
            if owners and all(k == val for k, val in owners.items()):
                continue
            # A single full-width title already has a compact representation.
            if owners and all(val == ((0, 0) if not k[0] else k)
                              for k, val in owners.items()):
                continue
        yield grid, owners
