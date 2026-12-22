import logging
from pathlib import Path

from sameplace.place_pairs import is_place_pairs_file
from sameplace.state import State
from sameplace.utils import normalize_filename

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = (".zip", ".parquet")


class StateHandler:
    """
    Singleton-style handler for managing multiple State instances keyed by dataset name.

    Datasets are building candidate pair zip files (*.zip) or Overture-shaped place pair files (*.parquet).
    """
    def __init__(self, data_path: str, annotation_redundancy: int, consensus_margin: int):
        p = Path(data_path).resolve()
        if p.is_file():
            if p.suffix not in SUPPORTED_SUFFIXES:
                raise ValueError(f"Unsupported dataset file '{p.name}'. Expected one of: {SUPPORTED_SUFFIXES}")
            self.data_dir = p.parent
            files = [p]
        else:
            self.data_dir = p
            files = sorted(f for suffix in SUPPORTED_SUFFIXES for f in p.glob(f"*{suffix}"))

        self._files: dict[str, Path] = {}
        for f in files:
            if p.is_dir() and f.suffix == ".parquet" and not is_place_pairs_file(f):
                logger.info(f"Skipping {f.name}: not a place pair parquet file.")
                continue

            name = normalize_filename(f.stem)
            if name in self._files:
                other = self._files[name]
                if {other.suffix, f.suffix} == {".zip", ".parquet"}:
                    # Legacy places workflow wrote <name>.zip next to <name>.parquet; the parquet supersedes it
                    parquet, zip_ = (f, other) if f.suffix == ".parquet" else (other, f)
                    logger.warning(f"Skipping {zip_.name}: superseded by place pair file {parquet.name}.")
                    self._files[name] = parquet
                    continue
                raise ValueError(f"Datasets '{other.name}' and '{f.name}' share the same name '{name}'.")
            self._files[name] = f

        self.datasets = list(self._files)
        self.annotation_redundancy = annotation_redundancy
        self.consensus_margin = consensus_margin
        self._states: dict[str, State] = {}

    def register(self, dataset: str) -> None:
        """
        Create and register a State instance for the specified dataset.
        """
        data_path = self._files[dataset]
        results_path = self.data_dir / f"labels-{dataset}.csv"

        self._states[dataset] = State(
            data_path=data_path,
            results_path=results_path,
            annotation_redundancy=self.annotation_redundancy,
            consensus_margin=self.consensus_margin,
        )

    def get(self, dataset: str) -> State:
        """
        Get the State instance for the specified dataset.
        """
        if dataset not in self._states:
            self.register(dataset)

        return self._states[dataset]
