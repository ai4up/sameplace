from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mode
from typing import Callable, Dict, List, Optional, Union

from geopandas import GeoDataFrame
from pandas import DataFrame, Series, Index
from shapely.geometry import Point
from sklearn import metrics
import numpy as np
import pandas as pd

from sameplace.candidate_pairs import CandidatePairs
from sameplace.place_pairs import PlacePairs
from sameplace import spatial

PairKey = tuple

BUILDINGS_LABELS = ["yes", "no", "unsure"]
PLACES_LABELS = ["match", "no_match", "uncertain", "moved", "renamed"]
# Places labels that count as one "unsure" vote when resolving consensus
UNSURE_GROUP = ["uncertain", "moved", "renamed"]


class State:
    """
    Manage the state of the labeling process.

    Handles loading data, tracking progress, and storing results for
    individual candidate pairs and neighborhood-level matches.

    Candidate pairs are identified by a key tuple whose columns depend on the feature type:
    (id_existing, id_new) for buildings and (id, provider, base_id, base_provider) for places.
    """

    def __init__(self, data_path: str, results_path: str, annotation_redundancy: int, consensus_margin: int, logger: Callable[[str], None] = print, random_state: int = 42) -> None:
        """
        Initialize the labeling state for a given candidate pair dataset, taking into account previously labeled pairs.
        """
        self.logger = logger
        self.random_state = random_state
        self.annotation_redundancy = annotation_redundancy
        self.consensus_margin = consensus_margin
        self.results_path = Path(results_path)
        self.data = self._load_data(data_path)
        self.key_cols = list(self.data.key_cols)
        self.label_col = self.data.label_col
        self.result_cols = (
            (["neighborhood"] if self.data.feature_type == "buildings" else [])
            + self.key_cols
            + [self.label_col, "notes", "username", "time"]
        )
        self.results = self._load_results()
        self.kappa = None

        # Add pointers to improve readability (building datasets only)
        self.data_a = getattr(self.data, "dataset_a", None)
        self.data_b = getattr(self.data, "dataset_b", None)
        self.pairs = self.data.pairs

    def key_dict(self, key: PairKey) -> Dict[str, str]:
        """
        Return the pair key as a mapping of key column to value.
        """
        return dict(zip(self.key_cols, key))

    def key_from(self, values: Dict[str, any]) -> Optional[PairKey]:
        """
        Build a pair key from a mapping (e.g. request args), or None if no key column is given.

        Raises ValueError if the key is only partially given.
        """
        key = tuple(values.get(c) for c in self.key_cols)
        if all(v in (None, "") for v in key):
            return None
        if any(v in (None, "") for v in key):
            raise ValueError(f"Incomplete pair key, expected all of: {self.key_cols}")

        return key

    def get_existing_features(self, neighborhood: str) -> GeoDataFrame:
        """
        Return features from dataset A in or linked to the given neighborhood.
        """
        nbh_a = self.data_a[self.data_a["neighborhood"] == neighborhood]

        # Edge case: also get the existing features of candidate pairs, where only the new feature is in the neighborhood of interest
        nbh_b = self.data_b[self.data_b["neighborhood"] == neighborhood]
        candidate_ids = self.pairs[self.pairs["id_new"].isin(nbh_b.index)]["id_existing"]
        candidates = self.data_a.loc[candidate_ids]

        return pd.concat([nbh_a, candidates]).drop_duplicates()

    def get_new_features(self, iteration: str) -> GeoDataFrame:
        """
        Return features from dataset B in the given neighborhood.
        """
        return self.data_b[self.data_b["neighborhood"] == iteration]

    def get_existing_features_near(self, loc: Point) -> GeoDataFrame:
        """
        Return features from dataset A within 150 meters of the given location.
        """
        return spatial.within(self.data_a, loc, dis=150)

    def get_new_features_near(self, loc: Point) -> GeoDataFrame:
        """
        Return features from dataset B within 150 meters of the given location.
        """
        return spatial.within(self.data_b, loc, dis=150)

    def get_candidate_attr(self, key: PairKey) -> List[Dict[str, any]]:
        """
        Return attributes of both features of a candidate pair (existing first).
        """
        return self.data.attributes(key)

    def get_candidate_pair(self, key: PairKey) -> Series:
        """
        Return a candidate pair including the geometries of both features.
        """
        geometry_existing, geometry_new = self.data.geometries(key)
        return Series({
            **self.key_dict(key),
            "geometry_existing": geometry_existing,
            "geometry_new": geometry_new,
        })

    def get_candidate_pairs(self, neighborhood: str) -> Union[DataFrame, GeoDataFrame]:
        """
        Return all candidate pairs in the given neighborhood including their geometries.
        """
        new = self.get_new_features(neighborhood)
        pairs = self.pairs[self.pairs["id_new"].isin(new.index)]

        pairs = GeoDataFrame(pairs)
        pairs["geometry_existing"] = pairs["id_existing"].map(self.data_a.geometry)
        pairs["geometry_new"] = pairs["id_new"].map(self.data_b.geometry)

        return pairs

    def get_label(self, key: PairKey) -> str:
        """
        Return the majority label for a candidate pair, or "unsure" if not yet labeled; ties return first.
        """
        labels = [result[self.label_col] for result in self.results if (
            self._result_key(result) == tuple(key)
            and result[self.label_col] != "unsure"
        )]

        return mode(labels) if labels else "unsure"

    def get_labeling_details(self, key: PairKey) -> tuple[dict, dict]:
        """
        Return the majority label (places: consensus label or None), label counts, and notes for a candidate pair.
        """
        labels = [result for result in self.results if self._result_key(result) == tuple(key)]

        counts = Counter([label[self.label_col] for label in labels])
        if self._is_places:
            consensus = self._majority_vote(DataFrame([counts]).reindex(columns=PLACES_LABELS, fill_value=0))
            majority_label = consensus.iloc[0] if not consensus.empty else None
        else:
            majority_label = counts.most_common(1)[0][0] if labels else "unsure"
        notes = {label["username"]: label["notes"] for label in labels if label["notes"]}

        return majority_label, counts, notes

    def add_result(self, key: PairKey, label: str, username: str, notes: str) -> None:
        """
        Store a labeling decision for a candidate pair, replacing the user's earlier decision for it.
        """
        labels = PLACES_LABELS if self._is_places else BUILDINGS_LABELS
        if label not in labels:
            raise ValueError(f"Label '{label}' must be one of: {', '.join(labels)}.")

        result = {
            "neighborhood": None,
            **self.key_dict(key),
            self.label_col: label,
            "notes": notes or None,
            "username": username,
            "time": datetime.now().isoformat(timespec="milliseconds")
        }
        self.results = [
            r for r in self.results
            if not (self._result_key(r) == tuple(key) and r["username"] == username)
        ]
        self.results.append({c: result[c] for c in self.result_cols})
        self.store_results()

        if len(self.results) % 10 == 0:
            frequency = dict(Counter([e[self.label_col] for e in self.results]))
            self.logger(f"Progress: {len(self.results)} features labeled ({frequency})")

    def add_bulk_results(self, df: DataFrame) -> None:
        """
        Store multiple labeling decisions from a DataFrame.
        """
        if not df["match"].isin(["yes", "no", "unsure"]).all():
            raise ValueError("Match label must be one of: 'yes', 'no', 'unsure'.")

        results = df[["neighborhood", "id_existing", "id_new", "match", "username"]]
        results["time"] = datetime.now().isoformat(timespec="milliseconds")
        self.results.extend(results.to_dict(orient="records"))
        self.store_results()

    def valid_pair(self, key: PairKey) -> bool:
        """
        Check whether a given pair key exists in the candidate pairs.
        """
        return self.data.has_pair(key)

    def get_n_left(self, label_mode: str, user: str = None) -> int:
        """
        Return the number of candidate pairs left to label.
        """
        return len(self._next_pairs(label_mode, user))

    def get_next_pair(self, label_mode: str, user: str = None, i: int = 0) -> Optional[PairKey]:
        """
        Return the next candidate pair to be labeled based on the selected labeling mode.

        Args:
            label_mode: Determines the labeling strategy. One of:
                - 'all': Pairs not yet labeled by this user.
                - 'remaining': Pairs not yet labeled (enough times) by any user.
                - 'cross-validate': Pairs labeled by others but not enough times, or with conflicting labels.
                - 'resolve-inconsistencies': Pairs with conflicting labels.
                - 'review': Pairs already labeled by any user.
            user: The current user's identifier (optional).
            i: Position of the pair in the candidate list (default: 0).

        Returns:
            The key of the next pair to be labeled, or None if no suitable pair is found.
        """
        try:
            return tuple(self._next_pairs(label_mode, user)[i])

        except IndexError:
            return None

    def get_all_neighborhoods(self) -> Index:
        """
        Return the unique list of neighborhoods in the dataset.
        """
        return Index(self.pairs["id_new"].map(self.data_b["neighborhood"]).unique())

    def get_next_neighborhood(self, label_mode: str, user: str = None, i: int = 0) -> Optional[str]:
        """
        Return the next neighborhood to be labeled based on the selected labeling mode.

        Args:
            label_mode: Determines the labeling strategy. One of:
                - 'all': Neighborhoods not yet labeled by this user.
                - 'remaining': Neighborhoods not yet labeled enough times by any user.
                - 'cross-validate': Neighborhoods labeled by others but not enough times.
            user: Optional. The current user's identifier.
            i: Position of the neighborhood in the list (default: 0).

        Returns:
            The ID of the next neighborhood to be labeled, or None if no suitable neighborhood is found.
        """
        try:
            return self._next_neighborhoods(label_mode, user)[i]

        except IndexError:
            return None

    def get_top_labelers(self) -> List[Dict[str, any]]:
        """
        Return a dictionary with the number of labeled pairs per user and their inter-annotator agreement score (Cohen's kappa).
        """
        results = self._unique_results(include_unsure=True)
        user_counts = results["username"].value_counts().to_frame().head(5)
        top_users = set(user_counts.index)

        needs_refresh = (
            self.kappa is None
            or (len(self.results) % 10 == 0)
            or self.kappa.keys() != top_users
        )
        if needs_refresh:
            self.kappa = self._inter_annotator_agreement(top_users)

        user_counts["kappa"] = self.kappa
        return user_counts.reset_index().to_dict(orient="records")

    def store_results(self) -> None:
        """
        Save all labeled candidate pairs to disk as a CSV file.
        """
        self._unique_results(include_unsure=True).to_csv(self.results_path, index=False)
        self.logger(
            f"Labeled candidate pairs stored in {self.results_path}."
        )

    def store_aggregated_results(self, path: str) -> None:
        """
        Aggregate pair labels and export results to CSV.

        For each pair (identified by the key columns):
        - Count the votes per label value (count_<label>).
        - Assign the majority-vote label (see _majority_vote), or NaN if
          the pair lacks enough annotations or a clear consensus.
        - Collect annotator notes (if any) keyed by username.
        """
        results = self._unique_results(include_unsure=True)
        label_counts = self._label_counts(results)
        label_counts[self.label_col] = self._majority_vote(label_counts)
        if self._is_places:
            label_counts = label_counts.rename(columns={label: f"count_{label}" for label in PLACES_LABELS})
        else:
            label_counts = label_counts.rename(columns={"yes": "count_match", "no": "count_no_match", "unsure": "count_unsure"})

        notes_agg = (
            results
            .dropna(subset=["notes"])
            .groupby(self.key_cols)
            .apply(lambda g: dict(zip(g["username"], g["notes"])))
        )

        label_counts["notes"] = notes_agg if not notes_agg.empty else None
        label_counts.reset_index().to_csv(path, index=False)

    def _load_data(self, data_path: str) -> Union[CandidatePairs, PlacePairs]:
        if Path(data_path).suffix == ".parquet":
            return PlacePairs.load(data_path)

        data = CandidatePairs.load(data_path)
        data.preliminary_matching_estimate()
        return data

    def _load_results(self) -> List[Dict[str, any]]:
        if self.results_path.exists():
            if self.data.feature_type == "places":
                df = self._read_places_results()
            else:
                df = pd.read_csv(self.results_path)
            return df.where(pd.notna(df), None).to_dict("records")

        self.results_path.parent.mkdir(parents=True, exist_ok=True)
        return []

    def _read_places_results(self) -> DataFrame:
        header = pd.read_csv(self.results_path, nrows=0).columns
        missing = [c for c in self.key_cols + [self.label_col] if c not in header]
        if missing:
            raise ValueError(
                f"{self.results_path} is missing columns {missing}. "
                f"Places results must have the columns: {self.result_cols}."
            )

        # Read keys as strings and never interpret ids such as "NA" or "123" as missing / numeric
        return pd.read_csv(
            self.results_path,
            dtype={c: str for c in self.key_cols},
            keep_default_na=False,
            na_values={c: [""] for c in header if c not in self.key_cols},
        )

    def _result_key(self, result: Dict[str, any]) -> PairKey:
        return tuple(result[c] for c in self.key_cols)

    def _unique_results(self, include_unsure: bool = False) -> DataFrame:
        if len(self.results) == 0:
            return pd.DataFrame(columns=self.result_cols)

        results = pd.DataFrame(self.results).drop_duplicates(subset=self.key_cols + ["username"], keep="last")
        # Buildings 'unsure' is a skip; every places label is a vote
        if not include_unsure:
            results = results[results[self.label_col] != "unsure"]

        return results

    @property
    def _is_places(self) -> bool:
        return self.data.feature_type == "places"

    def _label_counts(self, results: DataFrame) -> DataFrame:
        """
        Count the votes per label value for each pair.
        """
        return (
            results
            .groupby(self.key_cols)[self.label_col]
            .value_counts()
            .unstack(fill_value=0)
            .reindex(columns=PLACES_LABELS if self._is_places else BUILDINGS_LABELS, fill_value=0)
        )

    def _vote_counts(self, label_counts: DataFrame) -> DataFrame:
        """
        Count the competing votes per pair: yes / no for buildings;
        match / no_match / unsure (uncertain + moved + renamed) for places.
        """
        if not self._is_places:
            return label_counts[["yes", "no"]]

        votes = label_counts[["match", "no_match"]].copy()
        votes["unsure"] = label_counts[UNSURE_GROUP].sum(axis=1)
        return votes

    @staticmethod
    def _vote_margin(votes: DataFrame) -> Series:
        """
        Difference between the most and second most common vote per pair.
        """
        top_two = np.sort(votes.to_numpy(), axis=1)[:, -2:]
        return Series(top_two[:, 1] - top_two[:, 0], index=votes.index)

    def _majority_vote(self, label_counts: DataFrame) -> Series:
        """
        Compute majority vote labels, filtering out pairs that do not meet
        the redundancy or consensus margin requirements.

        For places, if the unsure group wins, the label is its most common
        value (uncertain, moved or renamed); ties resolve to 'uncertain'.
        """
        votes = self._vote_counts(label_counts)
        sufficient_annotations = votes.sum(axis=1) >= self.annotation_redundancy + 1
        sufficient_margin = self._vote_margin(votes) >= self.consensus_margin
        majority = votes[sufficient_annotations & sufficient_margin].idxmax(axis=1)

        if self._is_places:
            unsure = label_counts.loc[majority.index[majority == "unsure"], UNSURE_GROUP]
            tied = unsure.eq(unsure.max(axis=1), axis=0).sum(axis=1) > 1
            majority.loc[unsure.index] = np.where(tied, "uncertain", unsure.idxmax(axis=1))

        return majority

    def _next_pairs(self, label_mode: str, user: str = None) -> List[PairKey]:
        if label_mode == "all":
            remaining = self._all_pairs()
        elif label_mode == "remaining":
            remaining = self._ambiguously_labeled_pairs().union(self._insufficiently_labeled_pairs(), sort=False).union(self._unlabeled_pairs(), sort=False)
        elif label_mode == "cross-validate":
            remaining = self._ambiguously_labeled_pairs().union(self._insufficiently_labeled_pairs(), sort=False)
        elif label_mode == "resolve-inconsistencies":
            remaining = self._ambiguously_labeled_pairs()
        elif label_mode == "review":
            return self._labeled_pairs().to_list()
        else:
            raise ValueError(f"Labeling mode '{label_mode}' is not supported.")

        remaining = remaining.drop(self._labeled_pairs(user), errors="ignore").to_list()

        return remaining

    def _next_neighborhoods(self, label_mode: str, user: str = None) -> List[Optional[str]]:
        if label_mode == "all":
            remaining = self.get_all_neighborhoods()
        elif label_mode == "remaining":
            remaining = self._insufficiently_labeled_neighborhoods().union(self._unlabeled_neighborhoods())
        elif label_mode == "cross-validate":
            remaining = self._insufficiently_labeled_neighborhoods()
        else:
            raise ValueError(f"Labeling mode '{label_mode}' is not supported.")

        remaining = remaining.drop(self._labeled_neighborhoods(user), errors="ignore")

        return remaining

    def _unlabeled_pairs(self) -> Index:
        labeled_pairs = set(self._result_key(result) for result in self.results if result[self.label_col] != "unsure")
        all_pairs = self._all_pairs()
        unlabeled = all_pairs.drop(labeled_pairs, errors="ignore")

        return unlabeled

    def _unlabeled_neighborhoods(self) -> Index:
        labeled_nbh = set(result["neighborhood"] for result in self.results if result[self.label_col] != "unsure")
        all_nbh = set(self.get_all_neighborhoods())
        unlabeled = Index(all_nbh - labeled_nbh)

        return unlabeled

    def _insufficiently_labeled_pairs(self) -> Index:
        labeling_count = self._unique_results().groupby(self.key_cols)["username"].nunique()
        insufficiently_labeled = labeling_count[labeling_count < self.annotation_redundancy + 1].index

        return insufficiently_labeled

    def _insufficiently_labeled_neighborhoods(self) -> Index:
        labeling_count = self._unique_results().groupby("neighborhood")["username"].nunique()
        insufficiently_labeled = labeling_count[labeling_count < self.annotation_redundancy + 1].index

        return insufficiently_labeled

    def _ambiguously_labeled_pairs(self) -> Index:
        votes = self._vote_counts(self._label_counts(self._unique_results()))

        # Select pairs where the difference in votes is below an ambiguity threshold
        ambiguous_pairs = votes[self._vote_margin(votes) < self.consensus_margin].index

        return ambiguous_pairs

    def _all_pairs(self) -> Index:
        return self._shuffled(pd.MultiIndex.from_frame(self.data.pair_keys()[self.key_cols]))

    def _labeled_pairs(self, user: str = None) -> Index:
        results = self._unique_results(include_unsure=True)
        if user:
            results = results[results["username"] == user]
        labeled_pairs = pd.MultiIndex.from_frame(results[self.key_cols]).unique()

        return labeled_pairs

    def _labeled_neighborhoods(self, user: str) -> Index:
        results = self._unique_results(include_unsure=True)
        user_results = results[results["username"] == user]
        user_neighborhoods = pd.Index(user_results["neighborhood"].unique())

        return user_neighborhoods

    def _inter_annotator_agreement(self, users: set[str]) -> Dict[str, float]:
        """
        Calculate Cohen's Kappa score for each user compared to the consensus of all other users.
        Votes are compared as yes / no for buildings and match / no_match / unsure group for places.

        Returns:
            A dictionary mapping username to Cohen's Kappa score.
        """
        df = self._unique_results().copy()
        df["vote"] = df[self.label_col].replace(dict.fromkeys(UNSURE_GROUP, "unsure"))

        kappas = {}
        for user in users:
            user_df = df[df["username"] == user]
            other_df = df[df["username"] != user]
            votes = self._vote_counts(self._label_counts(other_df))
            votes = votes[self._vote_margin(votes) > 0]
            consensus = Series(votes.columns[votes.to_numpy().argmax(axis=1)], index=votes.index, name="consensus").reset_index()

            user_df = user_df.merge(consensus, on=self.key_cols, how="inner")

            if user_df.empty:
                kappas[user] = float("nan")
            else:
                kappas[user] = metrics.cohen_kappa_score(user_df["vote"].values, user_df["consensus"].values)

        return kappas

    def _shuffled(self, index: Index) -> Index:
        return index.to_series().sample(frac=1, random_state=self.random_state).index
