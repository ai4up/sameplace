import pandas as pd
import pytest
from shapely.geometry import Point

from sameplace.place_pairs import MISSING, PAIR_KEY, PlacePairs, is_place_pairs_file
from sameplace.state_handler import StateHandler
from tests.conftest import DEFAULT_KEYS, default_rows, pair, place


def test_load_place_pairs(pairs_path):
    data = PlacePairs.load(pairs_path)

    keys = data.pair_keys()
    assert list(keys.columns) == list(PAIR_KEY)
    assert list(keys.itertuples(index=False, name=None)) == DEFAULT_KEYS
    assert data.feature_type == "places"

    key = ("007", "foursquare", "gers-3", "meta")
    assert data.has_pair(key)
    assert not data.has_pair(("007", "foursquare", "gers-4", "meta"))

    geom_existing, geom_new = data.geometries(key)
    assert geom_existing.equals(Point(13.4102, 52.5302))
    assert geom_new.equals(Point(13.41, 52.53))

    attr_existing, attr_new = data.attributes(key)
    assert attr_existing["name"] == "B2"
    assert attr_existing["provider"] == "meta"
    assert attr_new == {
        "name": "B",
        "address": "1 Main St, Springfield, 12345, IL, US",
        "taxonomy": "coffee_shop",
        "phone": "+1 555 0100, +1 555 0101",
        "website": "https://example.com",
        "socials": "https://www.facebook.com/a, https://www.instagram.com/a",
        "brand": "Starbucks",
        "confidence": 0.88,
        "operating_status": "open",
        "provider": "foursquare",
    }
    assert list(attr_new) == [
        "name", "address", "taxonomy", "phone", "website", "socials", "brand", "confidence", "operating_status", "provider",
    ]


def test_missing_display_attributes_are_marked(write_pairs):
    row = pair(
        place("a", "meta", 0, 0, None, phones=None, taxonomy=None, socials=[], brand=None),
        dict(id="b", dataset="meta", lon=0, lat=0, name="B", taxonomy={"primary": None, "hierarchy": None},
             socials=None, brand={"wikidata": "Q37158", "names": None}),
    )

    attr_existing, attr_new = PlacePairs.load(write_pairs([row])).attributes(("a", "meta", "b", "meta"))

    for attrs in (attr_new, attr_existing):
        assert attrs["taxonomy"] == attrs["socials"] == attrs["brand"] == MISSING  # no fallback to basic_category / wikidata
        assert "category" not in attrs
    assert attr_new["name"] == attr_new["phone"] == MISSING


def test_provider_columns_take_precedence_and_blanks_fall_back_to_sources(write_pairs):
    rows = [
        pair(place("a", "meta", 0, 0, "A", provider="explicit"), dict(id="b", dataset="meta", lon=0, lat=0, name="B", provider="base-explicit")),
        pair(place("c", "meta", 0, 0, "C", provider=None), dict(id="d", dataset="osm", lon=0, lat=0, name="D", provider="")),
    ]

    keys = PlacePairs.load(write_pairs(rows)).pair_keys()

    assert list(keys.itertuples(index=False, name=None)) == [("a", "explicit", "b", "base-explicit"), ("c", "meta", "d", "osm")]


def test_missing_provider_fails_naming_rows(write_pairs):
    rows = default_rows()
    rows[2]["base_sources"] = []

    with pytest.raises(ValueError, match=r"'base_provider'.*row 2 \(id='007', base_id='gers-3'\)"):
        PlacePairs.load(write_pairs(rows))


def test_missing_id_fails_naming_rows(write_pairs):
    rows = default_rows()
    rows[1]["base_id"] = None

    with pytest.raises(ValueError, match=r"'base_id'.*row 1 \(id='007', base_id=None\)"):
        PlacePairs.load(write_pairs(rows))


def test_provider_with_separator_fails(write_pairs):
    rows = default_rows()
    rows[3]["sources"] = [{"property": "", "dataset": "osm:v2", "record_id": "NA"}]

    with pytest.raises(ValueError, match=r"':' in 'provider'.*row 3 \(id='NA'"):
        PlacePairs.load(write_pairs(rows))


@pytest.mark.parametrize("key", DEFAULT_KEYS)
def test_path_segments_round_trip(key):
    first, second = PlacePairs.path_segments(key)

    assert first == f"{key[1]}:{key[0]}" and second == f"{key[3]}:{key[2]}"
    assert PlacePairs.key_from_path(first, second) == key


def test_key_from_path_requires_provider():
    with pytest.raises(ValueError, match="<provider>:<id>"):
        PlacePairs.key_from_path("osm-4", "osm:gers-04")


def test_duplicate_pair_keys_fail_naming_rows_and_keys(write_pairs):
    rows = default_rows()
    rows.append(rows[1])

    with pytest.raises(ValueError, match=rf"1 duplicate pair key.*rows \[1, {len(rows) - 1}\].*\('007', 'foursquare', 'gers-2', 'meta'\)"):
        PlacePairs.load(write_pairs(rows))


def test_missing_required_columns_fail(tmp_path):
    path = tmp_path / "pairs.parquet"
    pd.DataFrame({"id": ["a"], "name": ["A"]}).to_parquet(path)

    assert not is_place_pairs_file(path)
    with pytest.raises(ValueError, match=r"missing required columns: \['geometry', 'base_id', 'base_geometry'\]"):
        PlacePairs.load(path)


def test_state_handler_discovers_place_parquets(write_pairs, tmp_path):
    write_pairs(name="My Pairs.parquet")
    pd.DataFrame({"x": [1]}).to_parquet(tmp_path / "unrelated.parquet")

    handler = StateHandler(str(tmp_path), annotation_redundancy=0, consensus_margin=1)

    assert list(handler.datasets) == ["my-pairs"]
    assert handler.get("my-pairs").data.feature_type == "places"
    assert handler.get("my-pairs").results_path.name == "labels-my-pairs.csv"


def test_state_handler_prefers_parquet_over_legacy_zip_of_same_name(write_pairs, tmp_path):
    write_pairs(name="pairs.parquet")
    (tmp_path / "pairs.zip").write_bytes(b"legacy")

    handler = StateHandler(str(tmp_path), annotation_redundancy=0, consensus_margin=1)

    assert list(handler.datasets) == ["pairs"]
    assert handler.get("pairs").data.feature_type == "places"


def test_state_handler_accepts_single_parquet(pairs_path):
    handler = StateHandler(str(pairs_path), annotation_redundancy=0, consensus_margin=1)

    assert list(handler.datasets) == ["pairs"]
