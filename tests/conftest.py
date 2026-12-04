from pathlib import Path

import pandas as pd
import pytest
import shapely
from shapely.geometry import Point

BUILDINGS_ZIP = Path(__file__).parents[1] / "sameplace" / "data" / "tutorial-neighborhood.zip"


def place(id, dataset, lon, lat, name, prefix="", **extra):
    """One side of a pair in the Overture places schema (the subset used by the labeling tool)."""
    record = {
        "id": id,
        "geometry": shapely.to_wkb(Point(lon, lat)),
        "names": {"primary": name, "common": None},
        "basic_category": "cafe",
        "taxonomy": {"primary": "coffee_shop", "hierarchy": ["food_and_drink", "coffee_shop"]},
        "confidence": 0.87654,
        "websites": ["https://example.com"],
        "socials": ["https://www.facebook.com/a", "https://www.instagram.com/a"],
        "brand": {"wikidata": "Q37158", "names": {"primary": "Starbucks", "rules": None}},
        "phones": ["+1 555 0100", "+1 555 0101"],
        "addresses": [{"freeform": "1 Main St", "locality": "Springfield", "postcode": "12345", "region": "IL", "country": "US"}],
        "operating_status": "open",
        "sources": [{"property": "", "dataset": dataset, "record_id": id}],
        **extra,
    }
    return {f"{prefix}{k}": v for k, v in record.items()}


def pair(candidate, base):
    return {**candidate, **place(**base, prefix="base_")}


def default_rows():
    return [
        # URL-hostile candidate id
        pair(place("rec/1&x y?#", "meta", 13.40, 52.52, "Café A"), dict(id="gers-1", dataset="meta", lon=13.4001, lat=52.5201, name="Cafe A")),
        # numeric-looking id with a leading zero, paired with two base records
        pair(place("007", "foursquare", 13.41, 52.53, "B"), dict(id="gers-2", dataset="meta", lon=13.4101, lat=52.5301, name="B")),
        pair(place("007", "foursquare", 13.41, 52.53, "B"), dict(id="gers-3", dataset="meta", lon=13.4102, lat=52.5302, name="B2")),
        # id that pandas parses as missing by default; same id as row 1 but a different provider
        pair(place("NA", "osm", 13.42, 52.54, "C"), dict(id="gers-4", dataset="osm", lon=13.4201, lat=52.5401, name="C")),
        pair(place("007", "osm", 13.42, 52.54, "D"), dict(id="gers-2", dataset="meta", lon=13.4101, lat=52.5301, name="B")),
        # ids with the provider separator, "/" and the URL escape character
        pair(place("a:b", "osm", 13.43, 52.55, "E"), dict(id="rec/10&x", dataset="meta", lon=13.4301, lat=52.5501, name="E")),
        pair(place("50%~2F~/", "osm", 13.44, 52.56, "F"), dict(id="NA", dataset="meta", lon=13.4401, lat=52.5601, name="F")),
    ]


DEFAULT_KEYS = [
    ("rec/1&x y?#", "meta", "gers-1", "meta"),
    ("007", "foursquare", "gers-2", "meta"),
    ("007", "foursquare", "gers-3", "meta"),
    ("NA", "osm", "gers-4", "osm"),
    ("007", "osm", "gers-2", "meta"),
    ("a:b", "osm", "rec/10&x", "meta"),
    ("50%~2F~/", "osm", "NA", "meta"),
]


@pytest.fixture
def write_pairs(tmp_path):
    def _write(rows=None, name="pairs.parquet"):
        path = tmp_path / name
        pd.DataFrame(rows if rows is not None else default_rows()).to_parquet(path)
        return path

    return _write


@pytest.fixture
def pairs_path(write_pairs):
    return write_pairs()


MATCH, NO_MATCH = "match", "no_match"


@pytest.fixture
def make_state(pairs_path, tmp_path):
    from sameplace.state import State

    def _make(annotation_redundancy=0, consensus_margin=1):
        return State(
            data_path=str(pairs_path),
            results_path=str(tmp_path / "labels-pairs.csv"),
            annotation_redundancy=annotation_redundancy,
            consensus_margin=consensus_margin,
            logger=lambda _: None,
        )

    return _make
