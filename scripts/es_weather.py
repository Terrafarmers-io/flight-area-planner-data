#!/usr/bin/env python3
"""Weather of the four Spanish regions (§9.14) for the Flight Area Planner, written in the shapes of IPMA's files
so the page reads them with the same code. Run by the data repository's weather workflow; the AEMET key comes
from the environment (AEMET_API_KEY, a GitHub secret) and is sent only to AEMET, in a header, never printed.

  es_weather.py obs DIR       readings: AEMET's conventional stations (hourly) and MeteoGalicia's (10 min) near
                              the four regions, merged with DIR's previous file to keep the last 24 hours:
                              DIR/es/weather/stations.json      (like IPMA's stations.json)
                              DIR/es/weather/observations.json  (like IPMA's observations.json, plus the gust
                                                                 "rajada" and the direction in degrees "dirGraus")
  es_weather.py forecast DIR  AEMET's forecasts (a rolling refresh, oldest first, ≤ 12 min a run) for one municipality per ~0.35° cell (the most populated seat;
                              municipalities from es_municipalities.json, IGN, CC BY 4.0):
                              DIR/es/weather/places.json        (like IPMA's locations.json; idDistrito 101-104 =
                                                                 Galicia, Asturias, Castilla y León, Extremadura)
                              DIR/es/weather/forecast/<id>.json (like IPMA's aggregate/<id>.json: hourly steps,
                                                                 then daily; Portuguese local time, as IPMA's)

Credits: "© AEMET" (Agencia Estatal de Meteorología) and "MeteoGalicia" (Xunta de Galicia).
"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

UA = 'flight-area-planner-build'
AEMET = 'https://opendata.aemet.es/opendata/api'
MG_LIST = 'https://servizos.meteogalicia.gal/mgrss/observacion/listaEstacionsMeteo.action'
MG_NOW = 'https://servizos.meteogalicia.gal/mgrss/observacion/ultimos10minEstacionsMeteo.action'
# Stations inside this box (the four regions and a margin): the nearest one may be over a regional border.
BOX = (-9.6, 37.8, -1.6, 43.9)
# INE province codes of the four regions → idDistrito of the places.
PROVINCES = {
    **{p: 101 for p in ('15', '27', '32', '36')},
    '33': 102,
    **{p: 103 for p in ('05', '09', '24', '34', '37', '40', '42', '47', '49')},
    **{p: 104 for p in ('06', '10')},
}
CELL = 0.35  # degrees: one forecast place per cell
PLACE_ID = 90_000_000  # + the INE code: never an IPMA globalIdLocal
KEEP_H = 24
BUDGET_S = 12 * 60  # forecast refresh time per run
PAUSE = 1.4  # seconds between AEMET requests (its limit is about 40-50 a minute)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def fetch(url, headers=None, tries=4, timeout=60):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            try:
                return raw.decode('utf-8')
            except UnicodeDecodeError:
                return raw.decode('iso-8859-15')  # AEMET's data files
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            code = getattr(e, 'code', None)
            if i == tries - 1 or code in (401, 403, 404):
                raise RuntimeError(f'{url.split("?")[0]}: {code or type(e).__name__}') from None
            time.sleep(30 if code in (429, 500, 502, 503, 504) else 5)


def fetch_json(url, headers=None):
    text = fetch(url, headers)
    try:
        return json.loads(text)
    except ValueError:
        raise RuntimeError(f'{url.split("?")[0]}: not JSON') from None


def aemet(path):
    """An AEMET OpenData call: the answer points to the data file ("datos")."""
    key = os.environ.get('AEMET_API_KEY', '').strip()
    if not key:
        raise RuntimeError('AEMET_API_KEY is not set')
    time.sleep(PAUSE)
    # The key in the query (as uavmap does; errors and logs print URLs without their query, never the key).
    meta = fetch_json(f'{AEMET}{path}?api_key={urllib.parse.quote(key)}', {'Accept': 'application/json'})
    if isinstance(meta, list):
        return meta
    if meta.get('estado') != 200 or not meta.get('datos'):
        raise RuntimeError(f'AEMET {path.split("/")[1]}: {meta.get("estado")} {meta.get("descripcion", "")}')
    time.sleep(PAUSE)
    return fetch_json(meta['datos'])


def num(v):
    try:
        x = float(str(v).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def inside(lon, lat):
    return lon is not None and lat is not None and BOX[0] <= lon <= BOX[2] and BOX[1] <= lat <= BOX[3]


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


def load(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def hour_key(t):
    """'2026-12-31T11:50:00' (UTC) → '2026-12-31T11:50' (IPMA's key, UTC)."""
    return t[:16]


# ---------- readings ----------

def aemet_readings(stations, obs):
    n = 0
    for r in aemet('/observacion/convencional/todas'):
        lon, lat = num(r.get('lon')), num(r.get('lat'))
        if not inside(lon, lat) or not r.get('idema') or not r.get('fint'):
            continue
        sid = f'es-aemet-{r["idema"]}'
        stations[sid] = {'geometry': {'type': 'Point', 'coordinates': [round(lon, 5), round(lat, 5)]},
                         'properties': {'idEstacao': sid, 'localEstacao': str(r.get('ubi', '')).strip().title(), 'fonte': 'aemet'}}
        dv = num(r.get('dv'))
        obs.setdefault(hour_key(r['fint']), {})[sid] = {
            'intensidadeVento': num(r.get('vv')),
            'dirGraus': dv if dv is not None and 0 <= dv <= 360 else None,
            'rajada': num(r.get('vmax')),
            'temperatura': num(r.get('ta')),
            'humidade': num(r.get('hr')),
            'pressao': num(r.get('pres')),
            'precAcumulada': num(r.get('prec')),
        }
        n += 1
    log(f'AEMET: {n} readings')


def mg_list(url, key, tries=5):
    """MeteoGalicia's lists come back now and then as an HTML error page or empty: ask again."""
    for i in range(tries):
        try:
            items = fetch_json(url).get(key) or []
            if items:
                return items
        except RuntimeError as e:
            if i == tries - 1:
                raise
            log(f'{e}, retrying')
        time.sleep(10)
    raise RuntimeError(f'{url}: empty')


def mg_where(stations):
    """MeteoGalicia's station positions: its list (often refused), else the ones we already have, else the copy
    kept next to the workflow (meteogalicia_stations.json; stations seldom move)."""
    where = {}
    seed = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'meteogalicia_stations.json')
    for s in load(seed, {}).get('listaEstacionsMeteo', []):
        where[s['idEstacion']] = s
    for sid, f in stations.items():
        if sid.startswith('es-mg-'):
            lon, lat = f['geometry']['coordinates']
            where[int(sid[6:])] = {'lat': lat, 'lon': lon}
    try:
        for s in mg_list(MG_LIST, 'listaEstacionsMeteo', tries=3):
            where[s['idEstacion']] = s
    except RuntimeError as e:
        log(f'{e}; using the known positions')
    return where


def mg_readings(stations, obs):
    where = mg_where(stations)
    n = 0
    for s in mg_list(MG_NOW, 'listUltimos10min'):
        info = where.get(s.get('idEstacion'))
        if not info or not s.get('instanteLecturaUTC'):
            continue
        sid = f'es-mg-{s["idEstacion"]}'
        stations[sid] = {'geometry': {'type': 'Point', 'coordinates': [round(info['lon'], 5), round(info['lat'], 5)]},
                         'properties': {'idEstacao': sid, 'localEstacao': str(s.get('estacion', '')).strip(), 'fonte': 'meteogalicia'}}
        m = {x.get('codigoParametro'): x.get('valor') for x in s.get('listaMedidas', []) if x.get('lnCodigoValidacion') in (1, 5)}
        pick = lambda *codes: next((num(m[c]) for c in codes if num(m.get(c)) is not None and num(m[c]) > -9000), None)  # noqa: E731
        obs.setdefault(hour_key(s['instanteLecturaUTC']), {})[sid] = {
            'intensidadeVento': pick('VV_AVG_10m', 'VV_AVG_2m'),
            'dirGraus': pick('DV_AVG_10m', 'DV_AVG_2m'),
            'rajada': pick('VV_RACHA_10m', 'VV_RACHA_2m'),
            'temperatura': pick('TA_AVG_1.5m'),
            'humidade': pick('HR_AVG_1.5m'),
            'pressao': pick('PR_AVG_1.5m'),
            'precAcumulada': None,  # MeteoGalicia gives 10 minutes, not the hour
        }
        n += 1
    log(f'MeteoGalicia: {n} readings')


def readings(out):
    base = os.path.join(out, 'es', 'weather')
    stations = {f['properties']['idEstacao']: f for f in load(os.path.join(base, 'stations.json'), [])}
    obs = load(os.path.join(base, 'observations.json'), {})
    errors = []
    for part in (aemet_readings, mg_readings):
        try:
            part(stations, obs)
        except Exception as e:  # noqa: BLE001 - one source down must not stop the other
            errors.append(f'{part.__name__}: {e}')
            log(errors[-1])
    oldest = (datetime.now(timezone.utc) - timedelta(hours=KEEP_H)).strftime('%Y-%m-%dT%H:%M')
    obs = {k: v for k, v in sorted(obs.items()) if k >= oldest}
    used = {sid for v in obs.values() for sid in v}
    save(os.path.join(base, 'stations.json'), [f for sid, f in sorted(stations.items()) if sid in used])
    save(os.path.join(base, 'observations.json'), obs)
    if len(errors) == 2:
        raise SystemExit('no readings from either source')


# ---------- forecast ----------

# AEMET sky states → IPMA weather types (the page's icons and words). Night variants end in "n".
SKY = {
    '11': 1, '12': 2, '13': 3, '14': 4, '15': 4, '16': 4, '17': 5,
    '23': 6, '24': 9, '25': 9, '26': 9,
    '33': 28, '34': 18, '35': 18, '36': 18,
    '43': 7, '44': 10, '45': 10, '46': 10,
    '51': 19, '52': 23, '53': 23, '54': 23,
    '61': 20, '62': 20, '63': 20, '64': 20,
    '71': 28, '72': 18, '73': 18, '74': 18,
    '81': 17, '82': 16, '83': 16,
}


def sky(v):
    return SKY.get(str(v or '').strip().rstrip('n'))


def lisbon(day, hour):
    """AEMET's Spanish local time → Portuguese local time (always one hour behind), 'YYYY-MM-DDTHH:MM'."""
    t = datetime.strptime(day[:10], '%Y-%m-%d') + timedelta(hours=int(hour) - 1)
    return t.strftime('%Y-%m-%dT%H:%M')


def rain_class(mm):
    if mm is None:
        return None
    return 0 if mm <= 0 else 1 if mm < 2.5 else 2 if mm < 10 else 3


def by_period(items, key='value'):
    out = {}
    for x in items or []:
        if isinstance(x, dict) and x.get('periodo') is not None:
            out[str(x['periodo'])] = x.get(key)
    return out


def in_period(h, a, b):
    """Hour h in AEMET's period "aabb" (it may wrap past midnight: "2002")."""
    return a <= h < b if a < b else h >= a or h < b


def hourly_steps(answer):
    steps = []
    for day in (answer[0].get('prediccion', {}).get('dia', []) if answer else []):
        fecha = day.get('fecha', '')
        sky_h, rain_h = by_period(day.get('estadoCielo')), by_period(day.get('precipitacion'))
        temp_h, hum_h = by_period(day.get('temperatura')), by_period(day.get('humedadRelativa'))
        prob = by_period(day.get('probPrecipitacion'))
        wind = {str(x['periodo']): x for x in day.get('vientoAndRachaMax', []) if isinstance(x, dict) and 'direccion' in x}
        for h in sorted(temp_h, key=int):
            p = next((num(v) for k, v in prob.items() if len(k) == 4 and in_period(int(h), int(k[:2]), int(k[2:]))), None)
            w = wind.get(h, {})
            d = (w.get('direccion') or [''])[0]
            rain = 0.0 if str(rain_h.get(h, '')).strip().lower() == 'ip' else num(rain_h.get(h))
            steps.append({
                'idPeriodo': 1, 'dataPrev': lisbon(fecha, h), 'idTipoTempo': sky(sky_h.get(h)),
                'tMed': num(temp_h.get(h)), 'hR': num(hum_h.get(h)),
                'ffVento': num((w.get('velocidad') or [None])[0]), 'ddVento': '' if d == 'C' else d,
                'probabilidadePrecipita': p, 'idIntensidadePrecipita': rain_class(rain),
            })
    return steps


def daily_steps(answer):
    days = []
    for day in (answer[0].get('prediccion', {}).get('dia', []) if answer else []):
        fecha = day.get('fecha', '')[:10]
        skies = by_period(day.get('estadoCielo'))
        probs = by_period(day.get('probPrecipitacion'))
        winds = {str(x.get('periodo', '00-24')): x for x in day.get('viento', []) if isinstance(x, dict)}
        w = winds.get('00-24') or (next(iter(winds.values())) if winds else {})
        t = day.get('temperatura') or {}
        hr = day.get('humedadRelativa') or {}
        hmax, hmin = num(hr.get('maxima')), num(hr.get('minima'))
        days.append({
            'idPeriodo': 24, 'dataPrev': f'{fecha}T00:00', 'idTipoTempo': sky(skies.get('00-24') or next((v for v in skies.values() if v), None)),
            'tMin': num(t.get('minima')), 'tMax': num(t.get('maxima')),
            'hR': None if hmax is None or hmin is None else round((hmax + hmin) / 2),
            'ffVento': num(w.get('velocidad')), 'ddVento': '' if w.get('direccion') in (None, 'C') else w.get('direccion'),
            'probabilidadePrecipita': max([num(v) for v in probs.values() if num(v) is not None], default=None),
            'idIntensidadePrecipita': None,
        })
    return days


def forecasts(out):
    base = os.path.join(out, 'es', 'weather')
    # AEMET's own list (/maestro/municipios) times out (2026-12-31): the municipalities of the four regions from the
    # IGN instead (es_municipalities.json next to the workflow: INE code, the seat's name and position, its people).
    seed = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'es_municipalities.json')
    best = {}
    for m in load(seed, {}).get('municipios', []):
        code = str(m.get('id', ''))
        lat, lon = num(m.get('lat')), num(m.get('lon'))
        if len(code) != 5 or code[:2] not in PROVINCES or lat is None or lon is None:
            continue
        cell = (math.floor(lon / CELL), math.floor(lat / CELL))
        pop = num(m.get('hab')) or 0
        if cell not in best or pop > best[cell][0]:
            best[cell] = (pop, code, str(m.get('nombre', '')).strip(), lat, lon)
    places = sorted(best.values(), key=lambda x: x[1])
    log(f'{len(places)} forecast places')
    # A rolling refresh (all of them take ~50 min): the oldest first, for at most BUDGET_S per run, so every run
    # ends in time to publish and each forecast is renewed every few hours.
    times_path = os.path.join(base, 'forecast_times.json')
    times = load(times_path, {})
    start = time.monotonic()
    order = sorted(places, key=lambda p: times.get(p[1], 0))
    fresh = 0
    for pop, code, name, lat, lon in order:
        if time.monotonic() - start > BUDGET_S:
            break
        pid = PLACE_ID + int(code)
        try:
            steps = hourly_steps(aemet(f'/prediccion/especifica/municipio/horaria/{code}'))
            days = daily_steps(aemet(f'/prediccion/especifica/municipio/diaria/{code}'))
        except Exception as e:  # noqa: BLE001 - keep the previous file of this place
            log(f'{code} {name}: {e}')
            continue
        if steps or days:
            save(os.path.join(base, 'forecast', f'{pid}.json'), steps + days)
            times[code] = int(time.time())
            fresh += 1
    save(times_path, times)
    done = [(PLACE_ID + int(code), code, name, lat, lon) for pop, code, name, lat, lon in places
            if os.path.exists(os.path.join(base, 'forecast', f'{PLACE_ID + int(code)}.json'))]
    log(f'{fresh} forecasts refreshed, {len(done)} of {len(places)} places have one')
    if not done:
        raise SystemExit('no forecasts')
    save(os.path.join(base, 'places.json'), [
        {'globalIdLocal': pid, 'local': name, 'latitude': f'{lat:.4f}', 'longitude': f'{lon:.4f}', 'idDistrito': PROVINCES[code[:2]]}
        for pid, code, name, lat, lon in done
    ])
    if not fresh:
        raise SystemExit('no forecast refreshed')

if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('obs', 'forecast'):
        sys.exit(__doc__)
    (readings if sys.argv[1] == 'obs' else forecasts)(sys.argv[2])
