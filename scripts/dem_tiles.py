#!/usr/bin/env python3
"""
Builds the terrain tiles the page reads for the logistics points (relief: height difference and line of sight).

Input: the Copernicus DEM GLO-30 (public bucket on AWS, Cloud-Optimized GeoTIFF, one file per degree) and the
outline of Portugal (the Geofabrik .poly, as scripts/osm_tiles.py). Output, in OUT_DIR:
  index.json           tile size, samples per tile, height step, the tiles covered (`tiles`) and those with a
                       file (`data`; a covered tile without one is all sea, height 0), as run-length rows
  <x>/<y>.bin          heights of tile x:y, gzip-compressed (see below)
  LICENSE.txt          the notices the Copernicus licence asks for

The DEM has one height per whole arcsecond of longitude and latitude (south of 50°). Global sample (gx, gy) is at
lon = gx / 3600, lat = gy / 3600; tile x:y holds gx in [x*N, (x+1)*N), gy in [y*N, (y+1)*N), N = DEG * 3600,
so tile x:y covers lon [x*DEG, (x+1)*DEG), lat [y*DEG, (y+1)*DEG) like the OSM tiles. Inside a tile: N rows from
south to north, N values per row from west to east, each the height in steps of STEP m, stored as the difference
to the previous value (the first of a row: to the first of the row below; the very first: to 0) as little-endian
int16, wrapping around (the page decodes with the same wrap). Seas have no DEM file: height 0.
Only tiles that touch the outline grown by BUFFER_DEG are kept (a point may sit up to 3 km from a field near the
border). Heights are of the surface (some trees and buildings included),
EGM2008 geoid.

Usage: python3 scripts/dem_tiles.py portugal.poly public/dem [lon_min lat_min lon_max lat_max]
       (the optional box limits the build, e.g. for a local test)
Needs: pip install rasterio numpy shapely
"""
import gzip
import json
import math
import os
import shutil
import sys
import urllib.request
from collections import defaultdict

import numpy as np
import rasterio
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep

DEG = 0.05  # tile side in degrees (the page reads n from index.json)
N = round(DEG * 3600)  # samples per tile side (= DEM_N)
STEP = 0.5  # metres per unit (read by the page from index.json)
BUFFER_DEG = 0.03  # ~3 km = MAX_RADIUS_M of the logistics points
BUCKET = 'https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com/'
NOTICE = """Terrain tiles of the Flight Area Planner (heights for the logistics points), adapted from the
Copernicus DEM GLO-30: heights rounded to 0.5 m and cut into tiles of 0.05 degrees.

produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018
provided under COPERNICUS by the European Union and ESA; all rights reserved.

The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any
use of the Copernicus WorldDEM-30.

Any further distribution or communication to the public of these tiles must keep these notices
(Licence for the use of the Copernicus WorldDEM-30, article 6).
"""


def read_poly(path):
    """Osmosis .poly: name, then sections of 'lon lat' lines ending in END ('!' marks a hole); final END."""
    lines = [l.strip() for l in open(path, encoding='utf-8')]
    i = 1
    outers, holes = [], []
    while i < len(lines):
        head = lines[i]
        i += 1
        if head == 'END':
            break
        if not head:
            continue
        ring = []
        while lines[i] != 'END':
            lon, lat = map(float, lines[i].split()[:2])
            ring.append((lon, lat))
            i += 1
        i += 1
        (holes if head.startswith('!') else outers).append(Polygon(ring))
    shape = unary_union(outers)
    for h in holes:
        shape = shape.difference(h)
    return shape


def rle_rows(tiles):
    """{y: [x_start, run_length, ...]} for a set of (x, y) (as in scripts/osm_tiles.py)."""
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


def touching_tiles(shape, limit=None):
    """Tiles whose square touches the outline (and the optional box)."""
    inside = prep(shape)
    lim = box(*limit) if limit else None
    out = set()
    for part in getattr(shape, 'geoms', [shape]):
        minx, miny, maxx, maxy = part.bounds
        for x in range(math.floor(minx / DEG), math.floor(maxx / DEG) + 1):
            for y in range(math.floor(miny / DEG), math.floor(maxy / DEG) + 1):
                sq = box(x * DEG, y * DEG, (x + 1) * DEG, (y + 1) * DEG)
                if inside.intersects(sq) and (lim is None or lim.intersects(sq)):
                    out.add((x, y))
    return out


def source_name(lat_deg, lon_deg):
    ns = f'N{lat_deg:02d}' if lat_deg >= 0 else f'S{-lat_deg:02d}'
    ew = f'E{lon_deg:03d}' if lon_deg >= 0 else f'W{-lon_deg:03d}'
    return f'Copernicus_DSM_COG_10_{ns}_00_{ew}_00_DEM'


class Sources:
    """The degree files, read whole when first needed; the last few are kept (a tile may need two)."""

    KEEP = 4

    def __init__(self):
        listing = urllib.request.urlopen(BUCKET + 'tileList.txt', timeout=120).read().decode()
        self.exists = set(listing.split())
        self.cache = {}

    def get(self, lat_deg, lon_deg):
        """Heights of the degree whose rows are lat (lat_deg, lat_deg + 1], columns lon [lon_deg, lon_deg + 1)."""
        key = (lat_deg, lon_deg)
        if key in self.cache:
            self.cache[key] = self.cache.pop(key)  # most recent last
            return self.cache[key]
        name = source_name(lat_deg, lon_deg)
        data = None  # sea
        if name in self.exists:
            with rasterio.open(f'{BUCKET}{name}/{name}.tif') as ds:
                t = ds.transform
                if ds.width != 3600 or ds.height != 3600:
                    raise SystemExit(f'{name}: {ds.width}x{ds.height}, expected 3600x3600 (south of 50°)')
                # Pixel centres on whole arcseconds: the first column at lon_deg, the first row at lat_deg + 1.
                if abs(t.c + t.a / 2 - lon_deg) > 1e-6 or abs(t.f + t.e / 2 - (lat_deg + 1)) > 1e-6:
                    raise SystemExit(f'{name}: unexpected grid {t}')
                data = ds.read(1).astype(np.float64)
            print(f'read {name}', flush=True)
        self.cache[key] = data
        while len(self.cache) > self.KEEP:
            self.cache.pop(next(iter(self.cache)))
        return data


def tile_heights(src, x, y):
    """N x N heights (south to north rows) of tile x:y, in metres."""
    out = np.zeros((N, N))
    gx = x * N + np.arange(N)
    lon_deg = math.floor(gx[0] / 3600)  # a tile never spans two degrees of longitude (3600 / N is whole)
    col = gx - lon_deg * 3600
    for r in range(N):
        gy = y * N + r
        lat_deg = math.ceil(gy / 3600) - 1  # row lat_deg + 1 (top) belongs to that degree's file
        data = src.get(lat_deg, lon_deg)
        if data is not None:
            out[r] = data[(lat_deg + 1) * 3600 - gy, col]
    return out


def encode(h):
    """Heights (m) → gzip of the wrapped int16 differences."""
    v = np.round(h / STEP).astype(np.int64)
    d = v.copy()
    d[:, 1:] = v[:, 1:] - v[:, :-1]
    d[1:, 0] = v[1:, 0] - v[:-1, 0]
    raw = (d & 0xFFFF).astype('<u2').tobytes()
    return gzip.compress(raw, compresslevel=9, mtime=0)


def main(poly, out_dir, limit=None):
    shape = read_poly(poly).buffer(BUFFER_DEG)
    tiles = touching_tiles(shape, limit)
    src = Sources()
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    total = 0
    data = set()
    # Degree column by degree column, from the north down, so each file is read once.
    for x, y in sorted(tiles, key=lambda t: (math.floor(t[0] * N / 3600), -t[1], t[0])):
        h = tile_heights(src, x, y)
        if not h.any():
            continue  # all sea (the outline takes in a lot of sea around the islands)
        blob = encode(h)
        os.makedirs(os.path.join(out_dir, str(x)), exist_ok=True)
        with open(os.path.join(out_dir, str(x), f'{y}.bin'), 'wb') as f:
            f.write(blob)
        total += len(blob)
        data.add((x, y))
    with open(os.path.join(out_dir, 'index.json'), 'w') as f:
        json.dump({'deg': DEG, 'n': N, 'step': STEP, 'tiles': rle_rows(tiles), 'data': rle_rows(data)}, f, separators=(',', ':'))
    with open(os.path.join(out_dir, 'LICENSE.txt'), 'w', encoding='utf-8') as f:
        f.write(NOTICE)
    print(f'{len(tiles)} terrain tiles covered, {len(data)} files, {total / 1e6:.1f} MB')


if __name__ == '__main__':
    if len(sys.argv) not in (3, 7):
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], tuple(map(float, sys.argv[3:7])) if len(sys.argv) == 7 else None)
