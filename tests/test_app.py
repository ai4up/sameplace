from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest

from sameplace.app import create_app
from sameplace.place_pairs import PAIR_KEY
from tests.conftest import DEFAULT_KEYS, MATCH


@pytest.fixture
def client(pairs_path):
    app = create_app(str(pairs_path), annotation_redundancy=0, consensus_margin=1)
    client = app.test_client()
    resp = client.post("/start-session", data={"username": "alice", "labelmode": "remaining", "dataset": "pairs"})
    assert resp.status_code == 200
    return client


def key_query(key):
    return dict(zip(PAIR_KEY, key))


def test_label_pair_by_natural_key(client):
    key = DEFAULT_KEYS[0]
    resp = client.get("/places/label", query_string=key_query(key))

    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    for col, value in key_query(key).items():
        assert f'name="{col}" value="{value.replace("&", "&amp;")}"' in html


def test_label_pair_without_key_shows_next_pair(client):
    resp = client.get("/places/label")

    assert resp.status_code == 200
    assert 'name="base_provider"' in resp.get_data(as_text=True)


def test_label_pair_with_unknown_or_partial_key(client):
    assert client.get("/places/label", query_string=key_query(("x", "meta", "gers-1", "meta"))).status_code == 404
    assert client.get("/places/label", query_string={"id": "007"}).status_code == 400


def test_store_label_persists_contract_columns_and_redirects_to_next_pair(client, tmp_path):
    key = DEFAULT_KEYS[0]
    resp = client.post("/places/store-label", data={**key_query(key), "match": MATCH, "notes": "same place"})

    assert resp.status_code == 303
    location = urlsplit(resp.headers["Location"])
    assert location.path == "/places/label"
    next_key = tuple(parse_qs(location.query)[c][0] for c in PAIR_KEY)
    assert next_key in DEFAULT_KEYS and next_key != key

    stored = pd.read_csv(tmp_path / "labels-pairs.csv", dtype=str, keep_default_na=False)
    assert list(stored.columns) == ["id", "provider", "base_id", "base_provider", "label", "notes", "username", "time"]
    assert stored.loc[0, list(PAIR_KEY)].tolist() == list(key)
    assert stored.loc[0, ["label", "notes", "username"]].tolist() == [MATCH, "same place", "alice"]

    assert client.get(resp.headers["Location"]).status_code == 200


def test_store_label_rejects_missing_or_unknown_keys(client):
    assert client.post("/places/store-label", data={"match": MATCH}).status_code == 400
    assert client.post("/places/store-label", data={"id": "007", "match": MATCH}).status_code == 400
    assert client.post("/places/store-label", data={**key_query(("x", "meta", "gers-1", "meta")), "match": MATCH}).status_code == 404


def test_download_results(client, tmp_path):
    for key in DEFAULT_KEYS[:2]:
        client.post("/places/store-label", data={**key_query(key), "match": MATCH})

    resp = client.get("/download-results")

    assert resp.status_code == 200
    labeled = pd.read_csv(tmp_path / "labeled-pairs.csv", dtype=str, keep_default_na=False)
    assert set(labeled[list(PAIR_KEY)].itertuples(index=False, name=None)) == set(DEFAULT_KEYS[:2])
