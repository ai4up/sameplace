import hashlib
import json
import logging
import os
import re
import time
import webbrowser
from pathlib import Path
from typing import Dict, Optional, List

from flask import Blueprint, Flask, Response, current_app, g, redirect, render_template, request, send_file, session, url_for
from flask_executor import Executor
from pandas import DataFrame
import pandas as pd
import waitress
from werkzeug.routing import BaseConverter


from sameplace.state import PLACES_LABELS, State
from sameplace.state_handler import StateHandler
from sameplace.utils import force_empty_dir
from sameplace import map

bp = Blueprint("labeling", __name__)
executor = Executor()

class FeatureTypeConverter(BaseConverter):
    regex = r"(buildings|places)"


class PairSegmentConverter(BaseConverter):
    """
    A single URL path segment holding an arbitrary record identifier.

    WSGI servers decode %2F to "/" before routing, so percent-encoding cannot protect "/" in ids.
    "/" and the escape character "~" are therefore escaped as "~2F" / "~7E" before regular
    percent-encoding; all other characters stay as readable as the URL allows.
    """
    _ESCAPES = {"~": "~7E", "/": "~2F"}
    _UNESCAPE = re.compile(r"~(7E|2F)")

    def to_url(self, value: str) -> str:
        escaped = "".join(self._ESCAPES.get(c, c) for c in str(value))
        return super().to_url(escaped)

    def to_python(self, value: str) -> str:
        return self._UNESCAPE.sub(lambda m: {"7E": "~", "2F": "/"}[m.group(1)], value)


class MissingDataset(Exception):
    """Raised when no dataset is selected in the session."""
    pass


def create_app(data_path: str, annotation_redundancy: int, consensus_margin: int, feature_type: str = None) -> Flask:
    """
    Create and configure the Flask app.
    """
    app = Flask(__name__)
    app.secret_key = os.getenv("SECRET_KEY") or "dev-mode"
    app.maps_dir = Path(app.static_folder) / "maps"
    app.url_map.strict_slashes = False
    app.url_map.converters["ft"] = FeatureTypeConverter
    app.url_map.converters["pair"] = PairSegmentConverter
    app.config["DEFAULT_FEATURE_TYPE"] = feature_type
    app.logger.setLevel(logging.INFO)

    force_empty_dir(app.maps_dir)

    app.register_blueprint(bp)
    executor.init_app(app)

    app.state_handler = StateHandler(data_path, annotation_redundancy, consensus_margin)

    return app


def start_locally(*args, **kwargs) -> None:
    """
    Start the Flask app locally in the browser. Ensures that results are persisted on exit.
    """
    app = create_app(*args, **kwargs)
    webbrowser.open("http://127.0.0.1:5001/")
    waitress.serve(app, host="127.0.0.1", port=5001, threads=1)


@bp.before_request
def ensure_session_defaults() -> None:
    """
    Sets labeling mode and username if not already set.
    """
    session.setdefault("label_mode", "remaining")
    session.setdefault("username", "unknown")


@bp.before_request
def start_timer():
    g._t0 = time.perf_counter()


@bp.after_request
def add_server_timing(resp):
    try:
        dur_ms = (time.perf_counter() - g._t0) * 1000
        resp.headers["Server-Timing"] = f"app;dur={dur_ms:.1f}"
        resp.headers["X-Response-Time"] = f"{dur_ms:.1f}ms"
        current_app.logger.info(
            "Endpoint %s (%s) took %.1f ms",
            request.endpoint, request.path, dur_ms
        )
    except Exception:
        pass
    return resp


@bp.app_errorhandler(MissingDataset)
def handle_missing_dataset(error):
    current_app.logger.info("No dataset selected. Redirecting to landing page.")
    return redirect("/")


@bp.app_errorhandler(404)
def page_not_found(e):
    return render_template("error.html", message="Page not found."), 404


@bp.app_errorhandler(Exception)
def handle_exception(e):
    current_app.logger.error("Unhandled Exception", exc_info=e)

    return render_template("error.html"), 500


@bp.url_value_preprocessor
def pull_ft(endpoint, values):
    # Extract /<ft>/ from the URL and stash on g
    if values is None:
        return
    g.ft = values.pop("ft", None)


@bp.url_defaults
def add_ft(endpoint, values):
    # Auto-inject feature type into url_for when already in a scoped request
    if "ft" not in values and getattr(g, "ft", None):
        values["ft"] = g.ft


@bp.app_context_processor
def inject_helpers():
    # Helper func for templates
    def feature_url(endpoint, **kwargs):
        return url_for(endpoint, **kwargs)

    return dict(feature_url=feature_url)


@bp.get("/")
def root():
    ft = current_app.config.get("DEFAULT_FEATURE_TYPE")
    if ft in ["buildings", "places"]:
        return redirect(url_for("labeling.home_pair", ft=ft), code=302)

    return render_template("index.html"), 200


@bp.get("/<ft:ft>/")
def home_pair():
    datasets = current_app.state_handler.datasets
    if g.ft == "buildings":
        fp = current_app.maps_dir / "buildings_demo.html"
        map.create_buildings_pair_tutorial_html(fp)
        return render_template("tutorial_buildings_pair.html", map_file=fp.name, datasets=datasets), 200
    else:  # places
        fp = current_app.maps_dir / "places_demo.html"
        map.create_places_pair_tutorial_html(fp)
        return render_template("tutorial_places_pair.html", map_file=fp.name, datasets=datasets), 200


@bp.get("/<ft:ft>/batch")
def home_batch() -> Response:
    """
    Display the home page for neighborhood-wise labeling including a tutorial and a username prompt.
    """
    if g.ft != "buildings":
        return render_template("info.html", message=f"Not (yet) supported for {g.ft}."), 404

    fp = current_app.maps_dir / "neighborhood_demo.html"
    datasets = current_app.state_handler.datasets
    map.create_buildings_neighborhood_tutorial_html(fp)

    return render_template("tutorial_buildings_batch.html", map_file=fp.name, datasets=datasets), 200


@bp.post("/start-session")
def start_session():
    username = request.form.get("username", "").strip()
    label_mode = request.form.get("labelmode")
    dataset = request.form.get("dataset")

    if not username or not re.match(r"^[a-zA-Z0-9_-]+$", username):
        return "Invalid username", 400

    if label_mode not in ["all", "remaining", "cross-validate", "resolve-inconsistencies"]:
        return "Invalid labeling mode", 400

    if dataset not in current_app.state_handler.datasets:
        return "Invalid dataset", 400

    session["username"] = username
    session["label_mode"] = label_mode
    session["dataset"] = dataset

    current_app.logger.debug(f"Session started for user {username} with mode {label_mode} on dataset {dataset}.")

    return "", 200


@bp.get("/<ft:ft>/label")
@bp.get("/<ft:ft>/label/<int:idx>")
@bp.get("/<ft:ft>/label/<pair:first>/<pair:second>")
def label_pair(idx: int = 0, first: str = None, second: str = None) -> Response:
    return _render_pair(idx=idx, path=(first, second))


@bp.get("/<ft:ft>/review")
@bp.get("/<ft:ft>/review/<int:idx>")
@bp.get("/<ft:ft>/review/<pair:first>/<pair:second>")
def review_pair(idx: int = 0, first: str = None, second: str = None) -> Response:
    return _render_pair(idx=idx, path=(first, second), mode="review")


def _render_pair(idx: int = 0, path: tuple = (None, None), mode: str = None) -> Response:
    """
    Display a map of a candidate pair for manual labeling.

    The pair is identified by two path segments (buildings: /<id_existing>/<id_new>,
    places: /<provider>:<id>/<base_provider>:<base_id>), or the next pair is chosen if none is given.
    """
    S = _get_state()
    username = session.get("username")
    mode = mode or session.get("label_mode")
    dataset = session.get("dataset")

    if g.ft not in ["buildings", "places"]:
        return render_template("info.html", message=f"Not (yet) supported for {g.ft}."), 404

    if S.data.feature_type != g.ft:
        return render_template("error.html", message=f"Dataset does not conform to {g.ft} schema"), 404

    if path[0] is None:
        key = S.get_next_pair(mode, username, i=idx)
    else:
        try:
            key = S.data.key_from_path(*path)
        except ValueError as e:
            return render_template("error.html", message=str(e)), 400

    if key is None:
        S.store_results()
        return render_template("success.html")

    if not S.valid_pair(key):
        return render_template("error.html", message=f"Candidate pair {S.key_dict(key)} not found"), 404

    if path[0] is None and mode != "review":
        # Show the pair under its own URL, so going back in the browser history returns to this pair
        return redirect(url_for("labeling.label_pair", **_pair_path(S, key)), code=302)

    if g.ft == "buildings":
        map_creation_func = map.create_buildings_pair_html
        attr = None
    else:
        map_creation_func = map.create_places_pair_html
        attr = S.get_candidate_attr(key)

    fp = current_app.maps_dir / _map_file_name(g.ft, dataset, key)
    map_creation_func(S, key, fp)

    subsequent_key = S.get_next_pair(mode, username, i=idx+1)
    if subsequent_key is not None:
        current_app.logger.debug(f"Pre-generating HTML map for candidate pair {subsequent_key}")
        next_fp = current_app.maps_dir / _map_file_name(g.ft, dataset, subsequent_key)
        executor.submit(map_creation_func, S, subsequent_key, next_fp)

    if mode == "review":
        label, counts, notes = S.get_labeling_details(key)
        return render_template(
            "labeling_review_pair.html",
            idx=idx,
            label_code=label or "",
            label_text=_summarize_labels(counts, label),
            label_notes=_format_notes(notes),
            attr=attr,
            map_file=fp.name,
            user_stats=S.get_top_labelers(),
            n_left=S.get_n_left(mode, username),
        ), 200

    return render_template(
        "labeling_show_pair.html",
        pair_key=S.key_dict(key),
        attr=attr,
        map_file=fp.name,
        user_stats=S.get_top_labelers(),
        n_left=S.get_n_left(mode, username),
    ), 200


@bp.get("/<ft:ft>/label-neighborhood")
@bp.get("/<ft:ft>/label-neighborhood/<id>")
def label_neighborhood(id: Optional[str] = None) -> Response:
    """
    Display a map of all candidate building pairs in a neighborhood for bulk labeling.
    """
    S = _get_state()
    username = session.get("username")
    mode = session.get("label_mode")
    dataset = session.get("dataset")

    if id is None:
        id = S.get_next_neighborhood(mode, username)

    if id is None:
        S.store_results()
        return render_template("success.html")

    if id not in S.get_all_neighborhoods():
        return render_template("error.html", message="Neighborhood not found"), 404

    if g.ft != "buildings":
        return render_template("info.html", message=f"Not (yet) supported for {g.ft}."), 404

    if S.data.feature_type != "buildings":
        return render_template("error.html", message="Dataset does not conform to building schema"), 404

    fp = current_app.maps_dir / f"{g.ft}_neighborhood_{dataset}_{id}.html"
    map.create_buildings_neighborhood_html(S, id, fp)

    if subsequent_id := S.get_next_neighborhood(mode, username, i=1):
        current_app.logger.debug(f"Pre-generating HTML map for neighborhood {subsequent_id}")
        next_fp = current_app.maps_dir / f"{g.ft}_neighborhood_{dataset}_{subsequent_id}.html"
        executor.submit(map.create_buildings_neighborhood_html, S, subsequent_id, next_fp)

    return render_template(
        "labeling_show_neighborhood.html",
        id=id,
        map_file=fp.name,
        user_stats=S.get_top_labelers(),
        n_left=S.get_n_left(mode, username),
    ), 200


@bp.post("/<ft:ft>/store-label")
def store_label() -> Response:
    """
    Store the labeling decision for a candidate pair and return the next one.
    """
    username = session.get("username")
    mode = session.get("label_mode")
    label = request.form.get("label")
    notes = request.form.get("notes")

    S = _get_state()
    try:
        key = S.key_from(request.form)
    except ValueError as e:
        return str(e), 400

    if key is None:
        return f"Missing pair key, expected all of: {S.key_cols}", 400

    if not S.valid_pair(key):
        return f"Candidate pair {S.key_dict(key)} not found", 404

    try:
        S.add_result(key, label, username, notes)
    except ValueError as e:
        return str(e), 400
    next_key = S.get_next_pair(mode, username)
    next_url = url_for("labeling.label_pair", **_pair_path(S, next_key))

    return redirect(next_url, code=303)


@bp.post("/<ft:ft>/store-neighborhood")
def store_neighborhood() -> Response:
    """
    Stores the labeling decisions for all candidate pairs in a neighborhood and returns the next neighborhood ID.

    Accepts label adjustments (added and removed matches) and updates candidate pairs accordingly.
    """
    username = session.get("username")
    mode = session.get("label_mode")

    def load_json_field(name: str):
        raw = request.form.get(name, [])
        try:
            val = json.loads(raw)
        except json.JSONDecodeError:
            current_app.logger.warning("Invalid JSON in form field '%s'", name)
            return []
        return val

    id = request.form.get("id")
    pairs   = load_json_field("pairs")
    added   = load_json_field("added")
    removed = load_json_field("removed")

    current_app.logger.info(f"Adding {len(added)} matches, removing {len(removed)} in neighborhood {id}.")

    results = DataFrame(pairs, columns=["id_existing", "id_new", "match"])
    results = _update_removed_matches(results, removed)
    results = _update_added_matches(results, added)

    results["username"] = username
    results["neighborhood"] = id
    results["match"] = results["match"].replace({True: "yes", False: "no"})

    S = _get_state()
    S.add_bulk_results(results)
    next_id = S.get_next_neighborhood(mode, username)
    next_url = url_for("labeling.label_neighborhood", id=next_id)

    return redirect(next_url, code=303)


@bp.route("/download-results")
def download_results() -> Response:
    """
    Download the results of the labeling process as a CSV file.
    """
    S = _get_state()
    path = S.results_path.with_name("labeled-pairs.csv").absolute()
    S.store_aggregated_results(path)

    return send_file(path, as_attachment=True)


def _get_state() -> State:
    dataset = session.get("dataset")
    if not dataset:
        raise MissingDataset("No dataset selected in the session.")

    return current_app.state_handler.get(dataset)


def _update_added_matches(candidate_pairs: DataFrame, added: List[Dict]) -> DataFrame:
    return _update_matches(candidate_pairs, added, label="yes", add_if_missing=True)


def _update_removed_matches(candidate_pairs: DataFrame, removed: List[Dict]) -> DataFrame:
    return _update_matches(candidate_pairs, removed, label="no", add_if_missing=False)


def _update_matches(candidate_pairs: DataFrame, matches: List[Dict], label: str, add_if_missing: bool) -> DataFrame:
    new_candidate_pairs = []
    for match in matches:
        id_existing = match.get("id_existing")
        id_new = match.get("id_new")
        if not id_existing or not id_new:
            continue

        mask = (candidate_pairs["id_existing"] == id_existing) & (candidate_pairs["id_new"] == id_new)
        if mask.any():
            candidate_pairs.loc[mask, "match"] = label
        elif add_if_missing:
            new_candidate_pairs.append({
                "id_existing": id_existing,
                "id_new": id_new,
                "match": label
            })

    candidate_pairs = pd.concat([candidate_pairs, DataFrame(new_candidate_pairs)], ignore_index=True)

    return candidate_pairs


def _pair_path(S: State, key: Optional[tuple]) -> Dict[str, str]:
    """
    url_for arguments of the label / review routes for a pair key (empty if there is no pair).
    """
    if key is None:
        return {}

    first, second = S.data.path_segments(key)
    return {"first": first, "second": second}


def _map_file_name(ft: str, dataset: str, key: tuple) -> str:
    # Natural ids may contain arbitrary characters, so hash them for a safe file name
    digest = hashlib.sha1(json.dumps([dataset, *[str(v) for v in key]]).encode()).hexdigest()[:20]
    return f"{ft}_pair_{dataset}_{digest}.html"


def _summarize_labels(counts: dict, label: Optional[str]) -> str:
    """
    Summarize the label counts into a human-readable string.
    """
    if g.ft == "places":
        summary = " · ".join(f"{_label_name(value)} {counts.get(value, 0)}" for value in PLACES_LABELS)
        return f"{_label_name(label) if label else 'No consensus'} ({summary})"

    yes = counts.get("yes", 0)
    no = counts.get("no", 0)

    if yes > no:
        majority = "Match"
    elif no > yes:
        majority = "No Match"
    else:
        majority = "Unsure"

    return f"{majority} ({yes}:{no})"


def _label_name(label: str) -> str:
    return label.replace("_", " ").capitalize()


def _format_notes(notes: dict) -> str:
    """
    Format labeling notes for display.
    """
    return "\n".join(f"{u}: {n}" for u, n in notes.items())
