#!/usr/bin/env python3
"""Fuel stations and today's prices of the four Spanish regions (§9.14), for the Flight Area Planner's data site.

From MITECO's open REST service (energia.serviciosmin.gob.es) (Geoportal de Gasolineras, Ministerio para la Transición Ecológica y el Reto
Demográfico: every station must report its prices), one request per region. Writes es/fuel.json:

  {"date": "YYYY-MM-DD HH:MM", "source": "...", "stations": [[id, lat, lon, brand, address, g95, diesel, g95premium,
   dieselpremium], ...]}

prices in €/L or null. The page shows a premium grade only where the station has no plain one, as for DGEG.

Usage: es_fuel.py OUT_DIR
"""
import json
import os
import sys
import time
import urllib.request

# The service moved from sedeaplicaciones.minetur.gob.es (down since late December 2026) to this host.
BASE = 'https://energia.serviciosmin.gob.es/ServiciosRestCarburantes/PreciosCarburantes/EstacionesTerrestres/FiltroCCAA/'
# MITECO's own ids of the autonomous communities (Listados/ComunidadesAutonomas; not INE's): Asturias, Castilla y
# León, Extremadura, Galicia.
CCAA = ['03', '08', '11', '12']
UA = 'flight-area-planner-build'


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode('utf-8-sig'))
        except Exception as e:  # noqa: BLE001 - retried, then raised
            if i == tries - 1:
                raise
            print(f'{url}: {e}, retrying', file=sys.stderr)
            time.sleep(30)


def num(s):
    """'1,459' → 1.459; '' → None."""
    try:
        v = float(str(s).replace(',', '.').strip())
    except ValueError:
        return None
    return v if v > 0 else None


def iso_date(s):
    """'31/12/2026 13:05:12' → '2026-12-31 13:05'."""
    try:
        d, t = s.strip().split(' ')
        dd, mm, yy = d.split('/')
        return f'{yy}-{mm.zfill(2)}-{dd.zfill(2)} {t[:5].zfill(5)}'
    except ValueError:
        return ''


def stations(answer):
    out = []
    for r in answer.get('ListaEESSPrecio') or []:
        lat = num(r.get('Latitud'))
        lon = r.get('Longitud (WGS84)')
        lon = None if lon is None else float(str(lon).replace(',', '.') or 'nan')
        if lat is None or lon is None or lon != lon:
            continue
        address = ', '.join(x.strip().title() for x in (r.get('Dirección') or '', r.get('Localidad') or '') if x.strip())
        prices = [num(r.get(k)) for k in ('Precio Gasolina 95 E5', 'Precio Gasoleo A', 'Precio Gasolina 95 E5 Premium', 'Precio Gasoleo Premium')]
        if not any(prices):
            continue
        out.append([str(r.get('IDEESS', '')).strip(), round(lat, 6), round(lon, 6), (r.get('Rótulo') or '').strip(), address, *prices])
    return out


def main(out_dir):
    result, date = [], ''
    for c in CCAA:
        a = get(BASE + c)
        if a.get('ResultadoConsulta', 'OK') != 'OK':
            raise RuntimeError(f'MITECO {c}: {a.get("ResultadoConsulta")}')
        date = date or iso_date(a.get('Fecha', ''))
        result += stations(a)
    if not result:
        raise RuntimeError('no stations')
    os.makedirs(os.path.join(out_dir, 'es'), exist_ok=True)
    path = os.path.join(out_dir, 'es', 'fuel.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'date': date, 'source': 'MITECO, Geoportal de Gasolineras', 'stations': result}, f, ensure_ascii=False, separators=(',', ':'))
    print(f'{path}: {len(result)} stations, {os.path.getsize(path) / 1e3:.0f} kB', file=sys.stderr)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
