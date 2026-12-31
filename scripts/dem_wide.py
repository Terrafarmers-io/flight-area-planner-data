#!/usr/bin/env python3
"""
Builds a coarse terrain layer that reaches well past the border, for the 3D view: the 30 m tiles
(scripts/dem_tiles.py) stop ~3 km outside Portugal, and without this the ground beyond them would drop to sea
level (a wall along the border, seen from Montalegre or Bragança). Used only where the detailed tiles have no
height.

Input: the Copernicus DEM GLO-30 (as dem_tiles.py). Output: OUT_DIR (public/dem/w16): the same layout and format
as the 30 m tiles (index.json, <x>/<y>.bin, see dem_tiles.py), one height every S arcseconds (~480 m), sample
(gx, gy) at lon = gx * S / 3600, lat = gy * S / 3600, over BOX (mainland Portugal and ~100 km around it; the
islands are surrounded by sea). Heights are the DEM sample at the same place.

Usage: python3 scripts/dem_wide.py public/dem/w16 [lon_min lat_min lon_max lat_max]
       (the optional box replaces BOX, e.g. for a local test)
Needs: pip install rasterio numpy shapely (as dem_tiles.py)
"""

import json
import math
import os
import shutil
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dem_tiles import NOTICE, N, STEP, Sources, encode, rle_rows  # noqa: E402

S = 16  # arcseconds between samples
BOX = (-10.0, 36.0, -0.5, 44.5)  # lon_min, lat_min, lon_max, lat_max: Portugal, the four Spanish regions and ~100 km around
PER_DEG = 3600 // S  # samples per degree (whole: each degree file gives the same columns)


def main(out_dir, box=BOX):
    lon0, lat0, lon1, lat1 = box
    gx0, gx1 = math.floor(lon0 * PER_DEG), math.ceil(lon1 * PER_DEG)
    gy0, gy1 = math.floor(lat0 * PER_DEG), math.ceil(lat1 * PER_DEG)
    tiles = {(x, y) for x in range(gx0 // N, (gx1 - 1) // N + 1) for y in range(gy0 // N, (gy1 - 1) // N + 1)}
    grids = {t: np.zeros((N, N)) for t in tiles}
    src = Sources()
    for lat_deg in range(math.floor(lat0), math.ceil(lat1)):
        for lon_deg in range(math.floor(lon0), math.ceil(lon1)):
            data = src.get(lat_deg, lon_deg)
            if data is None:
                continue  # sea
            # Samples of this degree: rows lat (lat_deg, lat_deg + 1], columns lon [lon_deg, lon_deg + 1).
            gxs = np.arange(lon_deg * PER_DEG, (lon_deg + 1) * PER_DEG)
            gys = np.arange(lat_deg * PER_DEG + 1, (lat_deg + 1) * PER_DEG + 1)
            cols = gxs * S - lon_deg * 3600
            rows = (lat_deg + 1) * 3600 - gys * S
            part = data[np.ix_(rows, cols)]
            for j, gy in enumerate(gys):
                ty, r = divmod(int(gy), N)
                txs = gxs // N
                for tx in np.unique(txs):
                    if (int(tx), ty) not in grids:
                        continue
                    sel = txs == tx
                    grids[(int(tx), ty)][r, gxs[sel] - tx * N] = part[j, sel]
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    data, total = set(), 0
    for (x, y), g in grids.items():
        if not g.any():
            continue
        blob = encode(g)
        os.makedirs(os.path.join(out_dir, str(x)), exist_ok=True)
        with open(os.path.join(out_dir, str(x), f'{y}.bin'), 'wb') as f:
            f.write(blob)
        data.add((x, y))
        total += len(blob)
    with open(os.path.join(out_dir, 'index.json'), 'w') as f:
        json.dump({'deg': N * S / 3600, 'n': N, 'step': STEP, 's': S, 'tiles': rle_rows(tiles), 'data': rle_rows(data)}, f, separators=(',', ':'))
    with open(os.path.join(out_dir, 'LICENSE.txt'), 'w', encoding='utf-8') as f:
        f.write(NOTICE)
    print(f'w{S}: {len(tiles)} tiles covered, {len(data)} files, {total / 1e6:.1f} MB')


if __name__ == '__main__':
    if len(sys.argv) not in (2, 6):
        raise SystemExit(__doc__)
    main(sys.argv[1], tuple(map(float, sys.argv[2:6])) if len(sys.argv) == 6 else BOX)
