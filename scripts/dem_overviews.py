#!/usr/bin/env python3
"""
Builds coarser copies of the terrain tiles (scripts/dem_tiles.py) for the 3D view, so a view of a whole region
doesn't fetch thousands of 30 m tiles.

Input: the terrain tiles in DEM_DIR (index.json, <x>/<y>.bin). Output: DEM_DIR/o<s>/ for s in SPACINGS, each with
the same layout and format as the 30 m tiles (index.json, <x>/<y>.bin), but one height every s arcseconds instead
of every one: sample (gx, gy) is at lon = gx * s / 3600, lat = gy * s / 3600, tiles of N samples per side (so
N * s arcseconds). Heights are taken from the 30 m sample at the same place (no averaging: the 3D view
interpolates between them anyway). The index also has `s`. Samples whose 30 m tile isn't covered (past ~3 km
outside Portugal) hold NODATA_M, so the page reads them as unknown and uses the layer past the border
(scripts/dem_wide.py) there, instead of dropping the ground to sea level.

Fast (it only reads the tiles already built), so the deploy runs it every time.

Usage: python3 scripts/dem_overviews.py public/dem
Needs: pip install numpy
"""

import gzip
import json
import os
import shutil
import sys
from collections import defaultdict

import numpy as np

SPACINGS = (4, 16, 64)  # arcseconds: ~120 m, ~480 m, ~1.9 km
NODATA_M = -16000  # no height here (the page: anything below -15000 m is unknown)


def rle_rows(tiles):
    """{y: [x_start, run_length, ...]} for a set of (x, y) (as dem_tiles.py)."""
    rows = defaultdict(list)
    for x, y in tiles:
        rows[y].append(x)
    out = {}
    for y, xs in sorted(rows.items()):
        xs.sort()
        runs = []
        start = prev = xs[0]
        for x in xs[1:]:
            if x != prev + 1:
                runs += [start, prev - start + 1]
                start = x
            prev = x
        runs += [start, prev - start + 1]
        out[str(y)] = runs
    return out


def encode(h, step):
    """Heights (m) → gzip of the wrapped int16 differences (as dem_tiles.py)."""
    v = np.round(h / step).astype(np.int64)
    d = v.copy()
    d[:, 1:] = v[:, 1:] - v[:, :-1]
    d[1:, 0] = v[1:, 0] - v[:-1, 0]
    raw = (d & 0xFFFF).astype('<u2').tobytes()
    return gzip.compress(raw, compresslevel=9, mtime=0)


def in_rows(rows, x, y):
    runs = rows.get(str(y), [])
    return any(runs[i] <= x < runs[i] + runs[i + 1] for i in range(0, len(runs), 2))


def all_tiles(rows):
    for y, runs in rows.items():
        for i in range(0, len(runs), 2):
            for x in range(runs[i], runs[i] + runs[i + 1]):
                yield x, int(y)


def decode(blob, n, step):
    """Inverse of dem_tiles.encode: heights (m), rows from south to north."""
    d = np.frombuffer(gzip.decompress(blob), dtype='<i2').astype(np.int64).reshape(n, n)
    first = np.cumsum(d[:, 0])
    v = np.cumsum(np.concatenate([first[:, None], d[:, 1:]], axis=1), axis=1)
    v = (v + 0x8000) % 0x10000 - 0x8000  # the builder wraps around as int16
    return v * step


def samples(start, n, s):
    """Overview sample indices o (o * s in [start, start + n)) and their offsets inside the base range."""
    o0 = -(-start // s)
    o1 = (start + n - 1) // s
    o = np.arange(o0, o1 + 1)
    return o, o * s - start


def main(dem_dir):
    with open(os.path.join(dem_dir, 'index.json')) as f:
        idx = json.load(f)
    n, step = idx['n'], idx['step']
    covered = list(all_tiles(idx['tiles']))
    for s in SPACINGS:
        out_dir = os.path.join(dem_dir, f'o{s}')
        if os.path.isdir(out_dir):
            shutil.rmtree(out_dir)
        os.makedirs(out_dir)
        grids = defaultdict(lambda: np.full((n, n), float(NODATA_M)))
        tiles = set()
        for x, y in covered:
            ox, cols = samples(x * n, n, s)
            oy, rows = samples(y * n, n, s)
            if not len(ox) or not len(oy):
                continue
            tiles |= {(tx, ty) for tx in {int(g) // n for g in ox} for ty in {int(g) // n for g in oy}}
            if in_rows(idx['data'], x, y):
                with open(os.path.join(dem_dir, str(x), f'{y}.bin'), 'rb') as f:
                    part = decode(f.read(), n, step)[np.ix_(rows, cols)]
            else:
                part = np.zeros((len(rows), len(cols)))  # covered, all sea
            for j, gy in enumerate(oy):
                ty, r = divmod(int(gy), n)
                for tx in {int(g) // n for g in ox}:
                    sel = (ox // n) == tx
                    grids[(tx, ty)][r, (ox[sel] - tx * n)] = part[j, sel]
        total = 0
        data = set()
        for (x, y), g in grids.items():
            if not g.any():
                continue  # all sea: covered without a file
            data.add((x, y))
            os.makedirs(os.path.join(out_dir, str(x)), exist_ok=True)
            blob = encode(g, step)
            with open(os.path.join(out_dir, str(x), f'{y}.bin'), 'wb') as f:
                f.write(blob)
            total += len(blob)
        with open(os.path.join(out_dir, 'index.json'), 'w') as f:
            json.dump({'deg': n * s / 3600, 'n': n, 'step': step, 's': s, 'tiles': rle_rows(tiles), 'data': rle_rows(data)}, f, separators=(',', ':'))
        licence = os.path.join(dem_dir, 'LICENSE.txt')
        if os.path.isfile(licence):
            shutil.copy(licence, out_dir)
        print(f'o{s}: {len(tiles)} tiles covered, {len(data)} files, {total / 1e6:.1f} MB')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
