from urllib.parse import unquote, urlsplit

import pandas as pd
import pytest
from flask import url_for

from sameplace.app import PairSegmentConverter, create_app
from sameplace.place_pairs import PAIR_KEY
from sameplace.state import PLACES_LABELS
from tests.conftest import DEFAULT_KEYS, MATCH


@pytest.fixture
def app(pairs_path):
    return create_app(str(pairs_path), annotation_redundancy=0, consensus_margin=1)


@pytest.fixture
def client(app):
    client = app.test_client()
    resp = client.post("/start-session", data={"username": "alice", "labelmode": "remaining", "dataset": "pairs"})
    assert resp.status_code == 200
    return client


def pair_url(app, key, endpoint="labeling.label_pair"):
    first, second = f"{key[1]}:{key[0]}", f"{key[3]}:{key[2]}"
    with app.test_request_context():
        return url_for(endpoint, ft="places", first=first, second=second)


def key_form(key):
    return dict(zip(PAIR_KEY, key))


def hidden_key(html):
    import re
    from html import unescape

    found = dict(re.findall(r'name="(id|provider|base_id|base_provider)" value="([^"]*)"', html))
    return tuple(unescape(found[c]) for c in PAIR_KEY)


@pytest.mark.parametrize("raw", ["osm:osm-4", "rec/10&x", "a:b", "NA", "~2F", "50%~/~7E", "x y?#"])
def test_pair_segment_converter_round_trip(raw):
    converter = PairSegmentConverter(None)
    url_segment = converter.to_url(raw)

    assert "/" not in unquote(url_segment)  # survives WSGI decoding of %2F
    assert converter.to_python(unquote(url_segment)) == raw


def test_pair_urls_are_readable(app):
    assert pair_url(app, ("osm-4", "osm", "gers-04", "osm")) == "/places/label/osm:osm-4/osm:gers-04"
    assert pair_url(app, ("a:b", "osm", "rec/10&x", "meta")) == "/places/label/osm:a:b/meta:rec~2F10&x"
    assert pair_url(app, ("NA", "osm", "gers-4", "osm"), "labeling.review_pair") == "/places/review/osm:NA/osm:gers-4"


@pytest.mark.parametrize("key", DEFAULT_KEYS)
def test_label_pair_url_round_trip(app, client, key):
    resp = client.get(pair_url(app, key))

    assert resp.status_code == 200
    assert hidden_key(resp.get_data(as_text=True)) == key


def test_label_pair_without_key_redirects_to_next_pair_url(app, client):
    resp = client.get("/places/label")

    # The pair URL lands in the browser history, so Back returns to this exact pair
    assert resp.status_code == 302
    next_page = client.get(resp.headers["Location"])
    assert next_page.status_code == 200
    key = hidden_key(next_page.get_data(as_text=True))
    assert key in DEFAULT_KEYS
    assert resp.headers["Location"] == pair_url(app, key)


@pytest.mark.parametrize("new_label", PLACES_LABELS)
def test_back_to_labelled_pair_overrides_label_and_continues(app, client, tmp_path, new_label):
    first = hidden_key(client.get("/places/label", follow_redirects=True).get_data(as_text=True))
    second = hidden_key(client.get(client.post("/places/store-label", data={**key_form(first), "label": MATCH}).headers["Location"]).get_data(as_text=True))
    client.post("/places/store-label", data={**key_form(second), "label": MATCH})

    back = client.get(pair_url(app, first))
    assert back.status_code == 200
    assert hidden_key(back.get_data(as_text=True)) == first

    resp = client.post("/places/store-label", data={**key_form(first), "label": new_label, "notes": "changed my mind"})

    assert resp.status_code == 303
    next_key = hidden_key(client.get(resp.headers["Location"]).get_data(as_text=True))
    assert next_key not in (first, second)

    stored = pd.read_csv(tmp_path / "labels-pairs.csv", dtype=str, keep_default_na=False)
    assert list(stored.columns) == ["id", "provider", "base_id", "base_provider", "label", "notes", "username", "time"]
    rows = stored[stored[list(PAIR_KEY)].apply(tuple, axis=1) == first]
    assert rows[["label", "notes", "username"]].values.tolist() == [[new_label, "changed my mind", "alice"]]
    assert len(stored) == 2


def test_label_pair_with_unknown_or_malformed_path(app, client):
    assert client.get(pair_url(app, ("x", "meta", "gers-1", "meta"))).status_code == 404
    assert client.get("/places/label/osm-4/osm:gers-04").status_code == 400


def test_store_label_persists_contract_columns_and_redirects_to_next_pair(app, client, tmp_path):
    key = DEFAULT_KEYS[0]
    resp = client.post("/places/store-label", data={**key_form(key), "label": MATCH, "notes": "same place"})

    assert resp.status_code == 303
    location = resp.headers["Location"]
    assert urlsplit(location).path.startswith("/places/label/")
    next_page = client.get(location)
    assert next_page.status_code == 200
    next_key = hidden_key(next_page.get_data(as_text=True))
    assert location == pair_url(app, next_key)
    assert next_key in DEFAULT_KEYS and next_key != key

    stored = pd.read_csv(tmp_path / "labels-pairs.csv", dtype=str, keep_default_na=False)
    assert list(stored.columns) == ["id", "provider", "base_id", "base_provider", "label", "notes", "username", "time"]
    assert stored.loc[0, list(PAIR_KEY)].tolist() == list(key)
    assert stored.loc[0, ["label", "notes", "username"]].tolist() == [MATCH, "same place", "alice"]


def test_review_pair_by_path(app, client):
    key = DEFAULT_KEYS[5]
    client.post("/places/store-label", data={**key_form(key), "label": MATCH})

    assert client.get(pair_url(app, key, "labeling.review_pair")).status_code == 200


def test_store_label_rejects_missing_or_unknown_keys(client):
    assert client.post("/places/store-label", data={"label": MATCH}).status_code == 400
    assert client.post("/places/store-label", data={"id": "007", "label": MATCH}).status_code == 400
    assert client.post("/places/store-label", data={**key_form(("x", "meta", "gers-1", "meta")), "label": MATCH}).status_code == 404
    assert client.post("/places/store-label", data={**key_form(DEFAULT_KEYS[0]), "label": "yes"}).status_code == 400


def test_download_results(client, tmp_path):
    for key in DEFAULT_KEYS[:2]:
        client.post("/places/store-label", data={**key_form(key), "label": MATCH})

    resp = client.get("/download-results")

    assert resp.status_code == 200
    labeled = pd.read_csv(tmp_path / "labeled-pairs.csv", dtype=str, keep_default_na=False)
    assert set(labeled[list(PAIR_KEY)].itertuples(index=False, name=None)) == set(DEFAULT_KEYS[:2])


def test_buildings_pair_url_unchanged(tmp_path):
    import shutil

    from tests.conftest import BUILDINGS_ZIP

    shutil.copy(BUILDINGS_ZIP, tmp_path / "buildings.zip")
    app = create_app(str(tmp_path / "buildings.zip"), annotation_redundancy=0, consensus_margin=1)
    client = app.test_client()
    client.post("/start-session", data={"username": "alice", "labelmode": "remaining", "dataset": "buildings"})

    S = app.state_handler.get("buildings")
    id_existing, id_new = S.get_next_pair("remaining")
    with app.test_request_context():
        url = url_for("labeling.label_pair", ft="buildings", first=id_existing, second=id_new)

    assert url == f"/buildings/label/{id_existing}/{id_new}"
    assert client.get(url).status_code == 200


def test_haversine_distance_and_formatting():
    from shapely.geometry import Point
    from sameplace.spatial import format_distance, haversine_distance_m

    same = haversine_distance_m(Point(13.40, 52.52), Point(13.40, 52.52))
    assert same == 0.0
    assert format_distance(same) == "Same spot"

    short = haversine_distance_m(Point(-82.09011, 35.04255), Point(-82.09005, 35.04243))
    assert 10 < short < 20
    assert format_distance(short).endswith(" m")

    far = haversine_distance_m(Point(13.40, 52.52), Point(13.42, 52.52))
    assert 1300 < far < 1400
    assert format_distance(far) == "1.4 km"


def test_compare_place_attrs_normalizes_phones_and_urls():
    from sameplace.app import _compare_place_attrs, _parse_urls

    a = {
        "name": "Kangaroo Express",
        "address": "12020 Asheville Hwy, Inman",
        "taxonomy": "convenience_store",
        "phone": "8644723777",
        "website": "https://www.circlek.com/",
        "socials": "—",
        "brand": "—",
        "operating_status": "open",
        "provider": "microsoft",
    }
    b = {
        "name": "Circle K",
        "address": "12020 Asheville Hwy, Inman",
        "taxonomy": "convenience_store",
        "phone": "+1 864-472-3777",
        "website": "http://circlek.com, https://www.circlek.com/store-locator/1502",
        "socials": "—",
        "brand": "—",
        "operating_status": "open",
        "provider": "DAC",
    }
    status = _compare_place_attrs(a, b)
    assert status["name"] == "diff"
    assert status["address"] == "same"
    assert status["phone"] == "same"
    assert status["website"] == "same"
    assert status["socials"] == "both_missing"

    # Non-http(s) URLs are rejected
    assert _parse_urls("javascript:alert(1), https://example.com/a") == [
        {"href": "https://example.com/a", "label": "example.com/a", "raw": "https://example.com/a"}
    ]


def test_places_ui_renders_pr143_labels_guide_and_prior_vote(app, client):
    key = DEFAULT_KEYS[0]
    page = client.get(pair_url(app, key)).get_data(as_text=True)

    guide_url = "https://docs.overturemaps.org/guides/places/labeling-guide/"
    for expected in (
        "No match",
        "Match",
        "Renamed / Rebranded",
        "Moved",
        "Unsure",
        f'href="{guide_url}"',
        'target="_blank"',
        'rel="noopener noreferrer"',
        "data-guide-link",
        'id="places-map"',
        'data-layout-mode="horizontal"',
        'data-layout-mode="vertical"',
        'class="sp-cell-name-inner"',
        'class="sp-name-actions"',
        'id="rec-a-name"',
        'id="rec-b-name"',
        'id="rec-a-name-v"',
        'id="rec-b-name-v"',
        'aria-label="Open Record A in Google Maps"',
        'aria-label="Open Street View at Record B"',
    ):
        assert expected in page

    # Both horizontal and vertical tables embed lookup icons inside the Name cell
    assert page.count('class="sp-name-actions"') == 4
    assert "sp-rec-tools-group" not in page
    assert "places-guide-dialog" not in page
    assert "places-shortcuts-dialog" not in page
    assert "data-open-dialog" not in page
    assert "placeholder for public labeling guide url" not in page
    assert "tf-places-labels/pull/143" not in page
    assert "Search pair" not in page
    assert "<th>Lookup</th>" not in page
    assert "·" not in page and "&middot;" not in page

    # Revisiting a pair after labeling shows the previous decision for easy override
    client.post("/places/store-label", data={**key_form(key), "label": "renamed", "notes": "rebranded"})
    revisited = client.get(pair_url(app, key)).get_data(as_text=True)
    assert "Previously labeled: Renamed / Rebranded" in revisited
    assert "rebranded" in revisited


def test_places_ui_state_url_params_preserved_across_redirects(app, client):
    resp = client.get("/places/label?view=vertical&style=openfreemap-liberty&split=60")
    assert resp.status_code == 302
    assert "view=vertical" in resp.headers["Location"]
    assert "style=openfreemap-liberty" in resp.headers["Location"]
    assert "split=60" in resp.headers["Location"]

    key = DEFAULT_KEYS[0]
    post = client.post(
        "/places/store-label?view=vertical&style=esri-hybrid&split=55",
        data={**key_form(key), "label": MATCH},
    )
    assert post.status_code == 303
    assert "view=vertical" in post.headers["Location"]
    assert "style=esri-hybrid" in post.headers["Location"]
    assert "split=55" in post.headers["Location"]


def test_places_review_and_tutorial_render_cleanly(app, client):
    import json
    import re

    guide_url = "https://docs.overturemaps.org/guides/places/labeling-guide/"
    tutorial = client.get("/places/").get_data(as_text=True)
    assert "Common Tricky Cases" in tutorial
    assert f'href="{guide_url}"' in tutorial
    assert "places-guide-dialog" not in tutorial
    assert "placeholder for public labeling guide url" not in tutorial
    assert "tf-places-labels/pull/143" not in tutorial
    assert "/places/batch" not in tutorial

    key = DEFAULT_KEYS[0]
    client.post("/places/store-label", data={**key_form(key), "label": "moved", "notes": "confirmed relocation"})
    review = client.get(pair_url(app, key, "labeling.review_pair")).get_data(as_text=True)
    assert "Moved" in review
    assert "confirmed relocation" in review
    assert 'data-layout-mode="horizontal"' in review
    assert 'data-layout-mode="vertical"' in review
    match = re.search(r"function relabel\(\)\s*\{\s*window\.location\.href\s*=\s*withUiState\((\"[^\"]+\")\)", review)
    assert match is not None
    assert json.loads(match.group(1)) == pair_url(app, key)

