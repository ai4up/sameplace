import pandas as pd
import pytest

from sameplace.place_pairs import PAIR_KEY
from sameplace.state import State
from tests.conftest import BUILDINGS_ZIP, DEFAULT_KEYS, MATCH, NO_MATCH

RESULT_COLUMNS = ["id", "provider", "base_id", "base_provider", "label", "notes", "username", "time"]


def read_csv_str(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def test_state_uses_natural_pair_keys(make_state):
    S = make_state()

    assert S.key_cols == list(PAIR_KEY)
    assert S.label_col == "label"
    assert set(S._all_pairs()) == set(DEFAULT_KEYS)
    assert S.get_next_pair("remaining") in DEFAULT_KEYS
    assert S.key_dict(DEFAULT_KEYS[0]) == dict(zip(PAIR_KEY, DEFAULT_KEYS[0]))


def test_key_from_mapping(make_state):
    S = make_state()

    assert S.key_from({}) is None
    assert S.key_from({"id": "007", "provider": "osm", "base_id": "gers-2", "base_provider": "meta", "x": 1}) == ("007", "osm", "gers-2", "meta")
    with pytest.raises(ValueError, match="Incomplete pair key"):
        S.key_from({"id": "007", "provider": "osm"})


def test_results_round_trip_preserves_string_keys(make_state):
    S = make_state()
    S.add_result(DEFAULT_KEYS[0], MATCH, "alice", "same café")
    S.add_result(DEFAULT_KEYS[3], NO_MATCH, "alice", "")
    S.add_result(DEFAULT_KEYS[1], MATCH, "bob", None)

    stored = read_csv_str(S.results_path)
    assert list(stored.columns) == RESULT_COLUMNS
    assert list(stored[list(PAIR_KEY)].itertuples(index=False, name=None)) == [DEFAULT_KEYS[0], DEFAULT_KEYS[3], DEFAULT_KEYS[1]]

    reloaded = make_state()
    assert [reloaded._result_key(r) for r in reloaded.results] == [DEFAULT_KEYS[0], DEFAULT_KEYS[3], DEFAULT_KEYS[1]]
    assert [r["notes"] for r in reloaded.results] == ["same café", None, None]
    assert reloaded.get_label(DEFAULT_KEYS[3]) == NO_MATCH
    assert reloaded.get_next_pair("all", "alice") not in {DEFAULT_KEYS[0], DEFAULT_KEYS[3]}
    assert set(reloaded._next_pairs("remaining")) == set(DEFAULT_KEYS) - {DEFAULT_KEYS[0], DEFAULT_KEYS[1], DEFAULT_KEYS[3]}


def test_places_results_without_key_columns_are_rejected(pairs_path, tmp_path):
    results_path = tmp_path / "labels-pairs.csv"
    pd.DataFrame({"id_existing": ["A-1"], "id_new": ["B-1"], "match": ["yes"]}).to_csv(results_path, index=False)

    with pytest.raises(ValueError, match=r"missing columns \['id', 'provider', 'base_id', 'base_provider', 'label'\]"):
        State(str(pairs_path), str(results_path), 0, 1, logger=lambda _: None)


def test_download_joins_one_to_one_to_input(make_state, pairs_path, tmp_path):
    S = make_state()
    S.add_result(DEFAULT_KEYS[0], MATCH, "alice", "looks right")
    S.add_result(DEFAULT_KEYS[0], MATCH, "bob", None)
    S.add_result(DEFAULT_KEYS[1], NO_MATCH, "alice", None)
    S.add_result(DEFAULT_KEYS[3], MATCH, "alice", None)

    download = tmp_path / "labeled-pairs.csv"
    S.store_aggregated_results(download)

    labeled = read_csv_str(download)
    assert list(labeled.columns) == [
        *PAIR_KEY, "count_match", "count_no_match", "count_uncertain", "count_moved", "count_renamed", "label", "notes"
    ]
    assert len(labeled) == 3

    source = pd.read_parquet(pairs_path)
    source["provider"] = source["sources"].map(lambda s: s[0]["dataset"])
    source["base_provider"] = source["base_sources"].map(lambda s: s[0]["dataset"])
    joined = source.merge(labeled, on=list(PAIR_KEY), how="inner", validate="one_to_one")

    assert len(joined) == len(labeled)
    assert joined.set_index("id")["label"].to_dict() == {"rec/1&x y?#": MATCH, "007": NO_MATCH, "NA": MATCH}
    assert "alice" in joined.set_index("id").loc["rec/1&x y?#", "notes"]


def test_download_without_results(make_state, tmp_path):
    download = tmp_path / "labeled-pairs.csv"
    make_state().store_aggregated_results(download)

    assert list(read_csv_str(download).columns[:4]) == list(PAIR_KEY)


def test_buildings_keep_legacy_keys(tmp_path):
    S = State(str(BUILDINGS_ZIP), str(tmp_path / "labels-buildings.csv"), 0, 1, logger=lambda _: None)

    assert S.key_cols == ["id_existing", "id_new"]
    assert S.label_col == "match"

    key = S.get_next_pair("remaining")
    S.add_result(key, "yes", "alice", None)

    stored = pd.read_csv(S.results_path, dtype=str)
    assert list(stored.columns) == ["neighborhood", "id_existing", "id_new", "match", "notes", "username", "time"]
    assert tuple(stored.loc[0, ["id_existing", "id_new"]]) == tuple(map(str, key))
    assert S.get_next_pair("remaining") != key
