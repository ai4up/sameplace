# Labeling Tool for Buildings and Places Matching

A web app for labeling matching building and place pairs from two datasets. Runs locally as a Flask app, displaying Folium-generated maps of potential matching pairs.

🔗 Live demo: [matching-demo.eubucco.com](https://matching-demo.eubucco.com)

📍 Supported feature types: Buildings & Places (POIs)

## Install
```bash
pip install git+https://github.com/ai4up/sameplace@main
```

## Usage
Step 1: Create a dataset of potential matching pairs from two datasets:
```bash
sameplace create-labeling-dataset dataset1.parquet dataset2.parquet
```

Step 2: Start browser-based labeling of pairs:
```bash
sameplace label
```

## Demo
Create a dataset of potential matches of [government buildings](https://eubucco.com/data/) and [Microsoft buildings](https://github.com/microsoft/GlobalMLBuildingFootprints) for a small region in France that require manual labeling  using the [demo data](data/) in the repository. Include only buildings which overlap slightly (0-10%).
```bash
sameplace create-labeling-dataset \
    --min-intersection=0.1 \ # Minimum relative overlap for new buildings to be included in labeling dataset [0,1)
    --max-intersection=0.2 \ # Maximum relative overlap for new buildings to be included in labeling dataset (0,1]
    data/demo-gov.parquet data/demo-microsoft.parquet
```
The resulting dataset is locally stored as `candidate-pairs.zip`. To initiate the browser-based labeling, run:
```bash
sameplace label
```
![Example of Building Footprint Matching Tool](example.png)

## Places
Places are labeled directly from an Overture-shaped pair parquet file, as used in [tf-places-labels](https://github.com/OvertureMaps/tf-places-labels). No preprocessing step is needed:
```bash
sameplace label pairs.parquet   # or a directory containing *.parquet (places) and *.zip (buildings) files
```

Each row is one candidate pair: the Overture place columns (`id`, `geometry` as WKB, `names`, `addresses`, `taxonomy`, `phones`, `websites`, `socials`, `brand`, `confidence`, `operating_status`, `sources`, ...) and the same columns prefixed with `base_`. Required columns are `id`, `geometry`, `base_id` and `base_geometry`.

A pair is identified by its natural key `(id, provider, base_id, base_provider)`. The `provider` / `base_provider` columns are used if present, otherwise they are derived from `sources[0].dataset` / `base_sources[0].dataset`. Loading fails if a provider is missing or a key is not unique.

A pair's URL is `/places/label/<provider>:<id>/<base_provider>:<base_id>` (and `/places/review/...`), e.g. `/places/label/osm:osm-4/osm:gers-04`. Each segment is split on its first `:`, so providers must not contain `:` (loading fails otherwise). Ids may contain any character: `/` is written as `~2F` and `~` as `~7E`, everything else is percent-encoded as usual.

Labels are stored in `labels-<dataset>.csv` next to the input (one row per vote: `id, provider, base_id, base_provider, label, notes, username, time`). The aggregated download (`/download-results`, `labeled-pairs.csv`) has one row per labeled pair with the four key columns, per-label counts, the consensus `label` and annotator `notes`, so it joins 1:1 back to the input data on the key columns.

Each places vote is `match` or `no_match`, or `uncertain` / `moved` / `renamed` when neither is clear (see the [labeling guide](https://github.com/OvertureMaps/tf-places-labels/pull/143)). For the consensus, `uncertain`, `moved` and `renamed` count as one unsure vote; if that group wins, the consensus is its most common value (ties give `uncertain`).

Places label files from earlier versions (with synthetic `id_existing` / `id_new` ids) are not supported.


## Dockerized approach
> Prerequisites
> * Ensure a dataset of candidate pairs (`candidate-pairs.zip`) is present in the `data` directory.
> * For production deployment, set a [Flask session](https://flask.palletsprojects.com/en/stable/quickstart/#sessions) `SECRET_KEY` environment variable.
> * To use the CARTO basemap, set a [CARTO API key](https://carto.com/basemaps/apikey) `CARTO_API_KEY` environment variable.

Serve the dockerized Flask app with an Nginx proxy at `http://localhost:80`:
```bash
docker-compose up
```

## Development

Install dev dependencies using [poetry](https://python-poetry.org/):
```bash
poetry install --only dev
```

Run the tests:
```bash
poetry install --with dev
poetry run pytest
```

Install git pre-commit hooks:
```bash
pre-commit install
```

Build from source:
```bash
poetry build
pip install dist/sameplace-*.whl
```
