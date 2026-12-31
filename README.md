# Flight Area Planner data

Data files read by the Terrafarmers Flight Area Planner (https://flight-area-planner.terrafarmers.io/),
built here on a schedule and served by GitHub Pages at
https://terrafarmers-io.github.io/flight-area-planner-data/

This repository is written automatically from the planner's private source repository: do not edit it by hand.
It holds only the scripts that fetch and prepare public data, never the planner's own code.

What is published (all built by `.github/workflows/publish.yml`):

- `osm/`: power lines, roads and water points of mainland Portugal and of the Spanish regions of Galicia,
  Asturias, Castilla y León and Extremadura, from OpenStreetMap, © OpenStreetMap contributors, available under
  the Open Database License (ODbL): https://www.openstreetmap.org/copyright. Extracted weekly from the Geofabrik
  downloads of those regions (`scripts/osm_tiles.py`).
- `dem/`: terrain heights of the same regions adapted from the Copernicus DEM GLO-30 (rounded to 0.5 m and cut
  into tiles): produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH
  2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved. The organisations in
  charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the
  Copernicus WorldDEM-30. See `dem/LICENSE.txt`. Coarser copies (`dem/o4`, `dem/o16`, `dem/o64`) and a coarse
  layer reaching ~100 km further (`dem/w16`) come from the same source under the same notices.
- `es/`: drone zones of the four Spanish regions, cut into 1° tiles (`scripts/es_zones.py`, daily): the UAS
  geographical zones of ENAIRE (Zonas geográficas UAS © ENAIRE, https://drones.enaire.es/; rewritten in the shape
  of ANAC's file, outlines simplified to ~2 m) and the protected areas and Natura 2000 sites of the Inventario
  Español del Patrimonio Natural y de la Biodiversidad (IEPNB – MITECO; outlines simplified to ~5 m). Informative
  only: check ENAIRE's official map before flying; temporary restrictions (NOTAMs) are not included.
- `es/fuel.json`: fuel stations and prices of the four Spanish regions (`scripts/es_fuel.py`, daily), from the
  Geoportal de Gasolineras of the Ministerio para la Transición Ecológica y el Reto Demográfico (MITECO).
- `anac/zones.json`: the UAS geographical zones published by ANAC, the Portuguese Civil Aviation Authority
  (https://dnt.anac.pt/), copied unchanged once a day. Informative only: check the official ANAC map before flying.

© Terrafarmers · https://www.terrafarmers.io

## Weather branch

The `weather` branch holds the weather of the four Spanish regions, rewritten every hour by
`.github/workflows/weather.yml` (`scripts/es_weather.py`) as a single commit, and read raw by the planner:
readings of AEMET's stations (Agencia Estatal de Meteorología, © AEMET) and MeteoGalicia's (Xunta de Galicia),
the last 24 hours, and AEMET's forecasts for one municipality per ~35 km, the oldest refreshed every hour (each renewed every few hours). The AEMET key is
the repository secret `AEMET_API_KEY`, used only by that workflow.
