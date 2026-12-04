from pathlib import Path
from typing import Any, Optional

from pandas import DataFrame, Series
from shapely.geometry.base import BaseGeometry
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import shapely

PAIR_KEY = ("id", "provider", "base_id", "base_provider")
LABEL_COL = "label"
REQUIRED_COLUMNS = ("id", "geometry", "base_id", "base_geometry")
MAX_REPORTED_ROWS = 10
MISSING = "—"


class PlacePairs:
    """
    Candidate place pairs loaded from an Overture-shaped pair parquet (one row per pair).

    Each row holds a candidate place (unprefixed columns) and a base place (columns prefixed with
    "base_"). Pairs are identified by their natural key (id, provider, base_id, base_provider), where
    the provider is taken from the provider / base_provider columns if present, else from the first
    entry of sources / base_sources.
    """

    feature_type = "places"
    key_cols = PAIR_KEY
    label_col = LABEL_COL

    def __init__(self, pairs: DataFrame):
        self.pairs = pairs

    @staticmethod
    def load(filepath: str) -> "PlacePairs":
        filepath = Path(filepath)
        if not filepath.exists():
            raise FileNotFoundError(f"File not found: {filepath}")

        return PlacePairs.from_frame(pd.read_parquet(filepath))

    @staticmethod
    def from_frame(df: DataFrame) -> "PlacePairs":
        missing_cols = [c for c in REQUIRED_COLUMNS if c not in df.columns]
        if missing_cols:
            raise ValueError(f"Place pairs are missing required columns: {missing_cols}")

        df = df.reset_index(drop=True)
        df["provider"] = _derive_provider(df, prefix="")
        df["base_provider"] = _derive_provider(df, prefix="base_")
        _validate_keys(df)

        keys = df[list(PAIR_KEY)].astype(str)
        records = df.to_dict("records")
        pairs = DataFrame(
            {
                "geometry_existing": [_to_geometry(g) for g in df["base_geometry"]],
                "geometry_new": [_to_geometry(g) for g in df["geometry"]],
                "attr_existing": [_display_attrs(r, prefix="base_") for r in records],
                "attr_new": [_display_attrs(r, prefix="") for r in records],
            },
            index=pd.MultiIndex.from_frame(keys),
        )

        return PlacePairs(pairs)

    def pair_keys(self) -> DataFrame:
        return self.pairs.index.to_frame(index=False)

    def has_pair(self, key: tuple) -> bool:
        return tuple(key) in self.pairs.index

    def geometries(self, key: tuple) -> tuple[BaseGeometry, BaseGeometry]:
        row = self.pairs.loc[tuple(key)]
        return row["geometry_existing"], row["geometry_new"]

    def attributes(self, key: tuple) -> list[dict]:
        row = self.pairs.loc[tuple(key)]
        return [dict(row["attr_existing"]), dict(row["attr_new"])]

    @staticmethod
    def path_segments(key: tuple) -> tuple[str, str]:
        """
        URL path segments of a pair: "<provider>:<id>" of the candidate, then of the base record.
        """
        id, provider, base_id, base_provider = key
        return f"{provider}:{id}", f"{base_provider}:{base_id}"

    @staticmethod
    def key_from_path(first: str, second: str) -> tuple:
        """
        Inverse of path_segments. Providers never contain ":", so each segment is split on the first ":".
        """
        if ":" not in first or ":" not in second:
            raise ValueError("Expected pair path /<provider>:<id>/<base_provider>:<base_id>")

        provider, id = first.split(":", 1)
        base_provider, base_id = second.split(":", 1)
        return id, provider, base_id, base_provider


def is_place_pairs_file(filepath: str) -> bool:
    """
    Cheap check whether a parquet file looks like a place pair file (without reading the data).
    """
    try:
        names = set(pq.read_schema(filepath).names)
    except Exception:
        return False

    return set(REQUIRED_COLUMNS).issubset(names)


def _derive_provider(df: DataFrame, prefix: str) -> Series:
    col = f"{prefix}provider"
    provider = df[col] if col in df.columns else Series(None, index=df.index, dtype=object)
    provider = provider.map(lambda v: None if _is_blank(v) else str(v))

    sources_col = f"{prefix}sources"
    if sources_col in df.columns:
        provider = provider.where(provider.notna(), df[sources_col].map(_first_source_dataset))

    return provider


def _first_source_dataset(sources: Any) -> Optional[str]:
    entries = _as_list(sources)
    if not entries or not isinstance(entries[0], dict):
        return None

    dataset = entries[0].get("dataset")
    return None if _is_blank(dataset) else str(dataset)


def _validate_keys(df: DataFrame) -> None:
    for col in PAIR_KEY:
        invalid = df[col].map(_is_blank)
        if invalid.any():
            hint = " (set it explicitly or provide sources[0].dataset)" if col.endswith("provider") else ""
            raise ValueError(f"{invalid.sum()} place pair(s) without '{col}'{hint}: {_describe_rows(df[invalid])}")

    for col in ("provider", "base_provider"):
        invalid = df[col].astype(str).str.contains(":", regex=False)
        if invalid.any():
            raise ValueError(f"{invalid.sum()} place pair(s) with ':' in '{col}': {_describe_rows(df[invalid])}")

    keys = df[list(PAIR_KEY)].astype(str)
    duplicated = keys.duplicated(keep=False)
    if duplicated.any():
        dup_keys = keys[duplicated].drop_duplicates()
        examples = [tuple(k) for k in dup_keys.head(MAX_REPORTED_ROWS).itertuples(index=False)]
        raise ValueError(
            f"{len(dup_keys)} duplicate pair key(s) {PAIR_KEY} in rows "
            f"{keys.index[duplicated].tolist()[:MAX_REPORTED_ROWS * 2]}: {examples}"
        )


def _describe_rows(df: DataFrame) -> str:
    rows = [
        f"row {i} (id={r['id']!r}, base_id={r['base_id']!r})"
        for i, r in df.head(MAX_REPORTED_ROWS).iterrows()
    ]
    suffix = ", ..." if len(df) > MAX_REPORTED_ROWS else ""
    return ", ".join(rows) + suffix


def _to_geometry(value: Any) -> BaseGeometry:
    if isinstance(value, BaseGeometry):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return shapely.from_wkb(bytes(value))
    if isinstance(value, str):
        return shapely.from_wkt(value)

    raise ValueError(f"Unsupported geometry value: {value!r}")


def _display_attrs(row: dict, prefix: str) -> dict:
    def get(name: str) -> Any:
        return row.get(prefix + name)

    names = get("names")
    confidence = get("confidence")

    attrs = {
        "name": _field(names, "primary") if isinstance(names, dict) else names,
        "address": _format_address(get("addresses")),
        "taxonomy": _field(get("taxonomy"), "primary"),
        "phone": _join(get("phones")),
        "website": _join(get("websites")),
        "socials": _join(get("socials")),
        "brand": _field(get("brand"), "names", "primary"),
        "confidence": None if _is_blank(confidence) else round(float(confidence), 2),
        "operating_status": get("operating_status"),
        "provider": get("provider"),
    }

    return {k: MISSING if _is_blank(v) else v for k, v in attrs.items()}


def _field(struct: Any, *path: str) -> Any:
    """Nested lookup in a struct column value (dict), returning None if any level is missing."""
    for name in path:
        if not isinstance(struct, dict):
            return None
        struct = struct.get(name)

    return struct


def _format_address(addresses: Any) -> Optional[str]:
    entries = _as_list(addresses)
    if not entries:
        return None

    address = entries[0]
    if not isinstance(address, dict):
        return str(address)

    parts = [address.get(k) for k in ("freeform", "locality", "postcode", "region", "country")]
    return ", ".join(str(p) for p in parts if not _is_blank(p)) or None


def _join(values: Any) -> Optional[str]:
    return ", ".join(str(v) for v in _as_list(values) if not _is_blank(v)) or None


def _as_list(value: Any) -> list:
    if isinstance(value, (list, tuple, np.ndarray)):
        return list(value)
    if _is_blank(value):
        return []

    return [value]


def _is_blank(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, dict):
        return False
    if isinstance(value, (list, tuple, np.ndarray)):
        return len(value) == 0
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False
