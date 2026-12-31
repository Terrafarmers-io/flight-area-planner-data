#!/usr/bin/env python3
"""
Builds the drone zone files of the four Spanish regions FAP covers (SPEC §9.14), for the data site:

Both are cut into 1° tiles by their boxes (a zone is in every tile its box touches), so the page loads only the
tiles of the view or of the exported areas: es/index.json {issued, date, deg, zones: [keys], protected: [keys]},
es/zones/<x>_<y>.json and es/protected/<x>_<y>.json, tile x_y covering lon [x, x+1), lat [y, y+1).

  zones               ENAIRE's UAS geographical zones (aip.enaire.es ZGUAS_Aero, ZGUAS_Infra, ZGUAS_Urbano: ED-318
                      GeoJSON, "© ENAIRE"), only those touching the regions, rewritten in the shape of ANAC's file
                      (so the page reads both with the same code): texts as [{lang: 'ES', text}], the HTML of the
                      messages as plain text, the vertical limits in geometry.layer; outlines simplified to ~2 m.
  protected           The protected areas (ENP) and Natura 2000 sites (LIC/ZEC, ZEPA) of the regions, from the
                      IEPNB GeoServer of MITECO (Banco de Datos de la Naturaleza), as
                      {date, areas: [{kind, name, code, classification, jurisdiction, ha, polygons}]};
                      outlines simplified to ~5 m.

Usage: python3 scripts/es_zones.py regions.poly OUT_DIR   (regions.poly: the Geofabrik outlines of the regions)
Needs: pip install shapely
"""
import html
import io
import json
import math
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

from shapely.geometry import MultiPolygon, Polygon, box, mapping, shape
from shapely.ops import unary_union
from shapely.prepared import prep

UA = 'flight-area-planner-build'
ENAIRE = 'https://aip.enaire.es/recursos/descargas/ZGUAS/ZGUAS_{}.zip'
ENAIRE_FILES = ['Aero', 'Infra', 'Urbano']
IEPNB = 'https://iepnb.gob.es/geoserver/{}'
IEPNB_LAYERS = [('ENP/enp/ows', 'ENP:enp'), ('RN2000/ows', 'RN2000:rn2000')]
CCAA = ['Galicia', 'Asturias', 'Castilla y Le', 'Extremadura']  # ILIKE patterns of nombres_ccaa_filtro
ZONE_TOL = 0.00002  # ~2 m
PROTECTED_TOL = 0.00005  # ~5 m


def get(url, timeout=300):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def read_poly(path):
    lines = [l.strip() for l in open(path, encoding='utf-8')]
    i, outers, holes = 1, [], []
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
    out = unary_union(outers)
    for h in holes:
        out = out.difference(h)
    return out


def plain(text):
    """ENAIRE's HTML message → plain text (paragraphs on their own lines)."""
    t = re.sub(r'(?i)<\s*(br|/?p)\b[^>]*>', '\n', text or '')
    t = re.sub(r'<[^>]+>', '', t)
    t = html.unescape(t)
    t = re.sub(r'[ \t\xa0]+', ' ', t)
    return '\n'.join(l.strip() for l in t.split('\n') if l.strip())


def rounded(g):
    def r(c):
        return [round(c[0], 6), round(c[1], 6)]
    m = mapping(g)
    if m['type'] == 'Polygon':
        return {'type': 'Polygon', 'coordinates': [[r(c) for c in ring] for ring in m['coordinates']]}
    return {'type': 'MultiPolygon', 'coordinates': [[[r(c) for c in ring] for ring in poly] for poly in m['coordinates']]}


def lang(text):
    return [{'lang': 'ES', 'text': text}] if text else []


def enaire(region):
    inside = prep(region)
    out, dates = [], []
    for name in ENAIRE_FILES:
        z = zipfile.ZipFile(io.BytesIO(get(ENAIRE.format(name))))
        data = json.loads(z.read(f'ZGUAS_{name}.json').decode('utf-8'))
        for f in data['features']:
            g = shape(f['geometry'])
            if g.is_empty or not inside.intersects(g):
                continue
            p = f['properties']
            z_ = p.get('UASZone') or {}
            layer = p.get('verticalLayer') or {}
            auth = (p.get('zoneAuthority') or [{}])[0]
            src = p.get('dataSource') or {}
            dates.append(src.get('updateDateTime') or src.get('creationDateTime') or '')
            g = g.buffer(0).simplify(ZONE_TOL, preserve_topology=True)
            if g.is_empty:
                continue
            geom = rounded(g)
            geom['layer'] = {
                'lower': layer.get('lower'), 'lowerReference': layer.get('lowerReference', ''),
                'upper': layer.get('upper'), 'upperReference': layer.get('upperReference', ''),
                'uom': (layer.get('UOM') or 'M').lower(),
            }
            windows = [
                {'startDateTime': w.get('startDateTime', ''), 'endDateTime': w.get('endDateTime', '')}
                for w in p.get('limitedApplicability') or []
                if w.get('startDateTime') or w.get('endDateTime')
            ]
            reasons = [r for r in (z_.get('reasons') or '').split(',') if r]
            other = z_.get('extendedProperties') or z_.get('otherReasonInfo') or ''
            out.append({
                'type': 'Feature',
                'properties': {
                    'identifier': z_.get('identifier', ''),
                    'type': z_.get('type', ''),
                    'reason': reasons,
                    'name': lang(z_.get('name') or z_.get('identifier', '')),
                    'otherReasonInfo': lang(other),
                    'message': lang(plain(z_.get('message', ''))),
                    'zoneAuthority': [{'name': lang(auth.get('name') or auth.get('contactName') or ''), 'email': (auth.get('email') or '').replace(';', ', '),
                                       'siteURL': auth.get('siteURL') or '', 'phone': (auth.get('phone') or '').replace(';', ', ')}],
                    'limitedApplicability': windows,
                    'extendedProperties': {},
                },
                'geometry': geom,
            })
        print(f'ENAIRE {name}: {len(out)} zones so far', file=sys.stderr)
    issued = max((d for d in dates if d), default='')
    return {'type': 'FeatureCollection', 'issued': issued, 'source': 'ENAIRE', 'features': out}


def iepnb():
    areas = []
    for path, type_name in IEPNB_LAYERS:
        for ccaa in CCAA:
            q = urllib.parse.urlencode({
                'service': 'WFS', 'version': '2.0.0', 'request': 'GetFeature', 'typeNames': type_name,
                'outputFormat': 'application/json', 'srsName': 'EPSG:4326',
                'CQL_FILTER': f"nombres_ccaa_filtro ILIKE '%{ccaa}%'",
            })
            data = json.loads(get(f'{IEPNB.format(path)}?{q}'))
            for f in data['features']:
                if not f.get('geometry'):
                    continue
                p = f['properties']
                fig = (p.get('desc_figura') or '').upper()
                if type_name == 'ENP:enp':
                    kinds = ['rnap']
                else:
                    kinds = (['sic'] if 'LIC' in fig or 'ZEC' in fig else []) + (['zpe'] if 'ZEPA' in fig else [])
                g = shape(f['geometry']).buffer(0).simplify(PROTECTED_TOL, preserve_topology=True)
                if g.is_empty:
                    continue
                ha = p.get('superficie_oficial') or p.get('sup_oficial_ha')
                for kind in kinds:
                    areas.append({
                        'kind': kind,
                        'name': p.get('nombre') or '',
                        'code': p.get('id_ref_es') or p.get('id_ref') or '',
                        'classification': p.get('designacion') or (fig if kind != 'rnap' else ''),
                        'jurisdiction': p.get('nombre_organismo') or '',
                        'ha': ha if isinstance(ha, (int, float)) and ha > 0 else None,
                        'geom': g,
                    })
            print(f'IEPNB {type_name} {ccaa}: {len(areas)} so far', file=sys.stderr)
    # A site on the border of two regions comes once per region: keep one.
    seen, unique = set(), []
    for a in areas:
        key = (a['kind'], a['code'], a['name'])
        if key not in seen:
            seen.add(key)
            unique.append(a)
    return {'date': datetime.now(timezone.utc).date().isoformat(), 'source': 'IEPNB (MITECO)', 'areas': unique}


DEG = 1  # tile side, degrees (= ES_TILE_DEG in src/esZones.ts)


def bounds_of(coords):
    xs, ys = [], []

    def walk(c):
        if isinstance(c[0], (int, float)):
            xs.append(c[0])
            ys.append(c[1])
        else:
            for k in c:
                walk(k)
    walk(coords)
    return min(xs), min(ys), max(xs), max(ys)


def tiles_of(coords):
    x0, y0, x1, y1 = bounds_of(coords)
    return [(x, y) for x in range(math.floor(x0 / DEG), math.floor(x1 / DEG) + 1) for y in range(math.floor(y0 / DEG), math.floor(y1 / DEG) + 1)]


def write_tiles(base, items, coords_of, wrap):
    tiles = {}
    for it in items:
        for t in tiles_of(coords_of(it)):
            tiles.setdefault(t, []).append(it)
    os.makedirs(base, exist_ok=True)
    size = 0
    for (x, y), its in tiles.items():
        path = os.path.join(base, f'{x}_{y}.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(wrap(its), f, ensure_ascii=False, separators=(',', ':'))
        size += os.path.getsize(path)
    print(f'{base}: {len(tiles)} tiles, {size / 1e6:.1f} MB', file=sys.stderr)
    return sorted(f'{x}_{y}' for x, y in tiles)


def write_clipped(base, areas, date):
    """Protected areas cut to each tile (large sites would fill many tiles whole). The page doesn't stroke the
    edges that lie on the tile's border (`tile`), so the cuts don't show."""
    tiles = {}
    for n, a in enumerate(areas):
        g = a['geom']
        x0, y0, x1, y1 = g.bounds
        for x in range(math.floor(x0 / DEG), math.floor(x1 / DEG) + 1):
            for y in range(math.floor(y0 / DEG), math.floor(y1 / DEG) + 1):
                cell = box(x * DEG, y * DEG, (x + 1) * DEG, (y + 1) * DEG)
                piece = g.intersection(cell)
                polys = [p for p in getattr(piece, 'geoms', [piece]) if p.geom_type == 'Polygon' and not p.is_empty]
                if not polys:
                    continue
                geom = rounded(MultiPolygon(polys))
                item = {k: v for k, v in a.items() if k != 'geom'}
                item['id'] = f"{a['kind']}:{a['code'] or n}"
                item['polygons'] = [[[[round(x, 5), round(y, 5)] for x, y in r] for r in poly] for poly in geom['coordinates']]
                item['tile'] = [x, y]
                tiles.setdefault((x, y), []).append(item)
    os.makedirs(base, exist_ok=True)
    size = 0
    for (x, y), its in tiles.items():
        path = os.path.join(base, f'{x}_{y}.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'date': date, 'areas': its}, f, ensure_ascii=False, separators=(',', ':'))
        size += os.path.getsize(path)
    print(f'{base}: {len(tiles)} tiles, {size / 1e6:.1f} MB', file=sys.stderr)
    return sorted(f'{x}_{y}' for x, y in tiles)


def main(poly, out_dir):
    region = read_poly(poly).buffer(0.02)
    base = os.path.join(out_dir, 'es')
    if os.path.isdir(base):
        shutil.rmtree(base)
    zones = enaire(region)
    prot = iepnb()
    index = {
        'issued': zones['issued'],
        'date': prot['date'],
        'deg': DEG,
        'zones': write_tiles(os.path.join(base, 'zones'), zones['features'], lambda f: f['geometry']['coordinates'],
                             lambda fs: {'type': 'FeatureCollection', 'issued': zones['issued'], 'features': fs}),
        'protected': write_clipped(os.path.join(base, 'protected'), prot['areas'], prot['date']),
    }
    with open(os.path.join(base, 'index.json'), 'w', encoding='utf-8') as f:
        json.dump(index, f, separators=(',', ':'))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
