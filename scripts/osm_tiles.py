#!/usr/bin/env python3
"""
Builds the static OpenStreetMap tiles the page reads instead of asking Overpass (inside Portugal).

Input: Geofabrik extracts (.osm.pbf) with their outlines (.poly): Portugal, and the four Spanish regions FAP covers
(Galicia, Asturias, Castilla y León, Extremadura). Each tile is taken from the first extract that covers it, so
the ways the extracts share along their edges are not doubled. Output, in OUT_DIR:
  index2.json          data date, tile size, and which tiles are covered / have data (run-length rows)
  p2/<x>/<y>.json      overhead power lines in tile x:y: [[power, voltage, coords], ...]
  r2/<x>/<y>.json      roads and tracks in tile x:y: {highway: [coords, ...], ...}
  w.json               water points (one file, they are few): {date, points: [[lat, lon, kind, access, name], ...]}
                       lat/lon in millionths of a degree; kind/access are indexes into WATER_KINDS/WATER_ACCESS
Tile x:y covers lon [x*DEG, (x+1)*DEG), lat [y*DEG, (y+1)*DEG), as tileKeysForBounds in src/power.ts.
coords = [lon0, lat0, dlon1, dlat1, ...] in units of 1e-5 degree (~1 m), each point relative to the previous; lines
are simplified to 0.5 m first (OSM itself is good to a few metres). Format 2 (names end in 2): a page still running
the format-1 code (millionths, index.json, p/, r/) finds no index and asks Overpass instead of misreading the tiles.
A way is cut into the segments that touch each tile, so every tile can be drawn on its own.
Only tiles fully inside the outline count as covered; elsewhere the page keeps using Overpass.

Usage: python3 scripts/osm_tiles.py portugal-latest.osm.pbf portugal.poly [more.osm.pbf more.poly ...] public/osm
Needs: pip install osmium shapely
"""
import json
import math
import os
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone

import osmium
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep

DEG = 0.02  # = POWER_TILE_DEG in src/power.ts
SCALE = 1e5  # coordinate unit, = OSM_SCALE in src/osmTiles.ts
SIMPLIFY_M = 0.5
FORMAT = '2'  # suffix of the index and tile folders, = OSM_FORMAT in src/osmStatic.ts
# Must match the keys of KIND in src/roads.ts (checked by tests/osmTiles.test.ts).
HIGHWAYS = [
    'motorway', 'motorway_link', 'trunk', 'trunk_link', 'primary', 'primary_link',
    'secondary', 'secondary_link', 'tertiary', 'tertiary_link',
    'unclassified', 'residential', 'living_street', 'service', 'track',
]
POWER = ('line', 'minor_line')  # cables are underground
# Must match WATER_KINDS / WATER_ACCESS / MAX_POND_M2 and waterKind / waterAccess in src/water.ts
# (checked by tests/poi.test.ts). For filling a spray tank: drinking water and small taps, springs and streams
# are left out on purpose.
WATER_KINDS = ['fountain', 'waterPoint', 'well', 'tank', 'pond', 'reservoir']
WATER_ACCESS = ['unknown', 'public', 'private']
MAX_POND_M2 = 50_000


def water_kind(tags):
    amenity, man_made, natural, water, landuse = (tags.get(k) for k in ('amenity', 'man_made', 'natural', 'water', 'landuse'))
    if amenity == 'fountain':
        return 'fountain'
    if amenity == 'water_point':
        return 'waterPoint'
    if man_made == 'water_well':
        return 'well'
    if man_made == 'reservoir_covered':
        return 'tank'
    if man_made in ('storage_tank', 'water_tank') and tags.get('content', 'water') == 'water':
        return 'tank'
    if landuse == 'reservoir' or (natural == 'water' and water == 'reservoir'):
        return 'reservoir'
    if landuse == 'basin' or (natural == 'water' and water in ('pond', 'basin', 'lake')):
        return 'pond'
    return None


def water_access(tags, kind):
    a = tags.get('access')
    if a in ('private', 'no', 'customers', 'permit', 'agricultural', 'forestry'):
        return 'private'
    if a in ('yes', 'public', 'permissive', 'designated'):
        return 'public'
    return 'public' if kind == 'fountain' else 'unknown'


def ring_area_centre(pts):
    """Area (m²) and centre of a closed ring of (lon, lat) degrees, on a local flat projection."""
    lat0 = sum(p[1] for p in pts) / len(pts)
    kx = 111_320 * math.cos(math.radians(lat0))
    ky = 110_540
    a = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        c = (x0 * kx) * (y1 * ky) - (x1 * kx) * (y0 * ky)
        a += c
        cx += (x0 + x1) * c
        cy += (y0 + y1) * c
    if a == 0:
        return 0.0, (sum(p[0] for p in pts) / len(pts), lat0)
    return abs(a) / 2, (cx / (3 * a), cy / (3 * a))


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


def covered_tiles(shape):
    """Tiles whose whole square lies inside the outline."""
    inside = prep(shape)
    out = set()
    parts = getattr(shape, 'geoms', [shape])
    for part in parts:
        minx, miny, maxx, maxy = part.bounds
        for x in range(math.floor(minx / DEG), math.floor(maxx / DEG) + 1):
            for y in range(math.floor(miny / DEG), math.floor(maxy / DEG) + 1):
                if inside.contains(box(x * DEG, y * DEG, (x + 1) * DEG, (y + 1) * DEG)):
                    out.add((x, y))
    return out


def rle_rows(tiles):
    """{y: [x_start, run_length, x_start, run_length, ...]} for a set of (x, y)."""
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


def tile_pieces(points):
    """Splits a polyline of (x, y) ints (units of 1/SCALE degree) into {tile: [piece, ...]}."""
    unit = DEG * SCALE
    pieces = defaultdict(list)
    for a, b in zip(points, points[1:]):
        if a == b:
            continue
        for tx in range(math.floor(min(a[0], b[0]) / unit), math.floor(max(a[0], b[0]) / unit) + 1):
            for ty in range(math.floor(min(a[1], b[1]) / unit), math.floor(max(a[1], b[1]) / unit) + 1):
                runs = pieces[(tx, ty)]
                if runs and runs[-1][-1] == a:
                    runs[-1].append(b)
                else:
                    runs.append([a, b])
    return pieces


def simplified(pts):
    """(lon, lat) floats → (x, y) ints in 1/SCALE degree, simplified to SIMPLIFY_M metres, no repeated points."""
    if len(pts) > 2:
        k = math.cos(math.radians(pts[0][1]))
        line = LineString([(x * k, y) for x, y in pts]).simplify(SIMPLIFY_M / 111320, preserve_topology=False)
        pts = [(x / k, y) for x, y in line.coords]
    out = []
    for x, y in pts:
        pt = (round(x * SCALE), round(y * SCALE))
        if not out or out[-1] != pt:
            out.append(pt)
    return out


def encode(piece):
    out = [piece[0][0], piece[0][1]]
    for (x0, y0), (x1, y1) in zip(piece, piece[1:]):
        out += [x1 - x0, y1 - y0]
    return out


def write_tiles(base, tiles):
    for (x, y), data in tiles.items():
        d = os.path.join(base, str(x))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f'{y}.json'), 'w', encoding='utf-8') as f:
            json.dump(data, f, separators=(',', ':'), ensure_ascii=False)


def main(pairs, out_dir):
    power = defaultdict(list)  # tile -> [[power, voltage, coords], ...]
    roads = defaultdict(lambda: defaultdict(list))  # tile -> highway -> [coords, ...]
    water = []  # [lon, lat, kind, access, name] (degrees)
    cover = set()
    stamps = []
    for pbf, poly in pairs:
        # Tiles of this extract: covered by its outline and not already taken by an earlier one.
        own = covered_tiles(read_poly(poly)) - cover
        cover |= own
        header = osmium.io.Reader(pbf, osmium.osm.osm_entity_bits.NOTHING).header()
        stamps.append(header.get('osmosis_replication_timestamp') or datetime.fromtimestamp(os.path.getmtime(pbf), timezone.utc).isoformat())
        read_extract(pbf, own, power, roads, water)
        print(f'{pbf}: {len(own)} tiles', file=sys.stderr)
    stamp = min(stamps)
    write_all(out_dir, cover, power, roads, water, stamp)


def read_extract(pbf, own, power, roads, water):
    """Adds what the extract has in its own tiles."""
    highways = set(HIGHWAYS)
    unit = DEG
    fp = (
        osmium.FileProcessor(pbf, osmium.osm.NODE | osmium.osm.WAY)
        .with_locations()
        .with_filter(osmium.filter.KeyFilter('power', 'highway', 'amenity', 'man_made', 'natural', 'landuse').enable_for(osmium.osm.WAY))
        .with_filter(osmium.filter.EmptyTagFilter().enable_for(osmium.osm.NODE))
    )
    for obj in fp:
        if obj.is_node():
            tags = dict(obj.tags)
            kind = water_kind(tags)
            if kind and obj.location.valid() and not (kind == 'pond' and tags.get('water') == 'lake') \
                    and (math.floor(obj.location.lon / unit), math.floor(obj.location.lat / unit)) in own:
                water.append([obj.location.lon, obj.location.lat, kind, water_access(tags, kind), tags.get('name', '')])
            continue
        if not obj.is_way():
            continue
        tags = dict(obj.tags)
        kind = water_kind(tags)
        if kind:
            ring = [(n.location.lon, n.location.lat) for n in obj.nodes if n.location.valid()]
            if len(ring) >= 2:
                if len(ring) >= 4 and ring[0] == ring[-1]:
                    area, (lon, lat) = ring_area_centre(ring)
                else:
                    area, lon, lat = 0.0, ring[len(ring) // 2][0], ring[len(ring) // 2][1]
                if (kind not in ('pond', 'reservoir') or area <= MAX_POND_M2) and (math.floor(lon / unit), math.floor(lat / unit)) in own:
                    water.append([lon, lat, kind, water_access(tags, kind), tags.get('name', '')])
        p = obj.tags.get('power')
        h = obj.tags.get('highway')
        if p not in POWER and h not in highways:
            continue
        pts = []
        for n in obj.nodes:
            if not n.location.valid():
                pts = []
                break
            pt = (n.location.lon, n.location.lat)
            if not pts or pts[-1] != pt:
                pts.append(pt)
        pts = simplified(pts)
        if len(pts) < 2:
            continue
        for tile, pieces in tile_pieces(pts).items():
            if tile not in own:
                continue
            for piece in pieces:
                if p in POWER:
                    power[tile].append([p, obj.tags.get('voltage', ''), encode(piece)])
                if h in highways:
                    roads[tile][h].append(encode(piece))



def write_all(out_dir, cover, power, roads, water, stamp):
    # Only covered tiles are published: outside them the page asks Overpass.
    power = {t: v for t, v in power.items() if t in cover}
    roads = {t: v for t, v in roads.items() if t in cover}
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    write_tiles(os.path.join(out_dir, 'p' + FORMAT), power)
    write_tiles(os.path.join(out_dir, 'r' + FORMAT), roads)
    unit = DEG
    points = []
    for lon, lat, kind, access, name in water:
        if (math.floor(lon / unit), math.floor(lat / unit)) not in cover:
            continue
        row = [round(lat * 1e6), round(lon * 1e6), WATER_KINDS.index(kind), WATER_ACCESS.index(access)]
        if name:
            row.append(name)
        points.append(row)
    with open(os.path.join(out_dir, 'w.json'), 'w', encoding='utf-8') as f:
        json.dump({'date': stamp[:10], 'points': points}, f, separators=(',', ':'), ensure_ascii=False)
    index = {
        'date': stamp[:10],
        'deg': DEG,
        'cover': rle_rows(cover),
        'p': rle_rows(power.keys()),
        'r': rle_rows(roads.keys()),
    }
    with open(os.path.join(out_dir, f'index{FORMAT}.json'), 'w', encoding='utf-8') as f:
        json.dump(index, f, separators=(',', ':'))
    print(f'{len(cover)} covered tiles, {len(power)} with power lines, {len(roads)} with roads, {len(points)} water points, data of {index["date"]}')


if __name__ == '__main__':
    args = sys.argv[1:]
    if len(args) < 3 or len(args) % 2 != 1:
        sys.exit(__doc__)
    main(list(zip(args[:-1:2], args[1:-1:2])), args[-1])
