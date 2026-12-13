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


from urllib.parse import urlsplit

from sameplace.place_pairs import MISSING
from sameplace.state import PLACES_LABELS, State
from sameplace.state_handler import StateHandler
from sameplace.utils import force_empty_dir
from sameplace import map, spatial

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
        tutorial_map = {
            "a": {"lat": 18.44785, "lon": -66.07627, "name": "Cafe Del Sol", "taxonomy": "coffee_shop", "provider": "meta"},
            "b": {"lat": 18.44783, "lon": -66.07578, "name": "Café del Sol", "taxonomy": "cafe", "provider": "osm"},
            "distance_m": 52,
            "distance_label": "52 m",
            "interactive": False,
        }
        return render_template("tutorial_places_pair.html", tutorial_map=tutorial_map, datasets=datasets), 200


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
        return redirect(url_for("labeling.label_pair", **_pair_path(S, key), **_ui_state_params(request.args)), code=302)

    subsequent_key = S.get_next_pair(mode, username, i=idx+1)

    if g.ft == "buildings":
        attr = None
        pair_context = None
        fp = current_app.maps_dir / _map_file_name(g.ft, dataset, key)
        map.create_buildings_pair_html(S, key, fp)
        map_file = fp.name
        if subsequent_key is not None:
            current_app.logger.debug(f"Pre-generating HTML map for candidate pair {subsequent_key}")
            next_fp = current_app.maps_dir / _map_file_name(g.ft, dataset, subsequent_key)
            executor.submit(map.create_buildings_pair_html, S, subsequent_key, next_fp)
    else:
        attr = S.get_candidate_attr(key)
        pair_context = _places_pair_context(S, key, attr, username, mode, dataset)
        map_file = None

    if mode == "review":
        label, counts, notes = S.get_labeling_details(key)
        review_counts = [
            {"value": v, "label": _label_name(v), "count": counts.get(v, 0)}
            for v in PLACES_LABELS
        ] if g.ft == "places" else []
        relabel_url = (
            url_for("labeling.label_pair", **_pair_path(S, key), **_ui_state_params(request.args))
            if g.ft == "places"
            else url_for("labeling.label_pair", idx=idx)
        )
        return render_template(
            "labeling_review_pair.html",
            idx=idx,
            label_code=label or "",
            label_name=_label_name(label) if label else "No consensus",
            label_text=_summarize_labels(counts, label),
            label_notes=_format_notes(notes),
            review_counts=review_counts,
            review_notes_dict=notes,
            relabel_url=relabel_url,
            has_prev=idx > 0,
            has_next=subsequent_key is not None,
            attr=attr,
            pair_context=pair_context,
            map_file=map_file,
            user_stats=S.get_top_labelers(),
            n_left=S.get_n_left(mode, username),
        ), 200

    return render_template(
        "labeling_show_pair.html",
        pair_key=S.key_dict(key),
        attr=attr,
        pair_context=pair_context,
        map_file=map_file,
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
    ui_params = _ui_state_params(request.args) or _ui_state_params(request.form)
    next_url = url_for("labeling.label_pair", **_pair_path(S, next_key), **ui_params)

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
        summary = ", ".join(f"{_label_name(value)} {counts.get(value, 0)}" for value in PLACES_LABELS)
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


PLACES_LABEL_DISPLAY = {
    "match": "Match",
    "no_match": "No match",
    "renamed": "Renamed / Rebranded",
    "moved": "Moved",
    "uncertain": "Unsure",
}


def _label_name(label: str) -> str:
    if getattr(g, "ft", None) == "places" and label in PLACES_LABEL_DISPLAY:
        return PLACES_LABEL_DISPLAY[label]
    return label.replace("_", " ").capitalize()


def _format_notes(notes: dict) -> str:
    """
    Format labeling notes for display.
    """
    return "\n".join(f"{u}: {n}" for u, n in notes.items())


UI_STATE_KEYS = ("view", "style", "split")


def _ui_state_params(mapping) -> Dict[str, str]:
    """Extract persisted UI query params (view, style, split) if present and valid."""
    if not mapping:
        return {}
    out = {}
    view = (mapping.get("view") or "").strip()
    if view in ("horizontal", "vertical"):
        out["view"] = view
    style = (mapping.get("style") or "").strip()
    if style and len(style) <= 500:
        out["style"] = style
    split = (mapping.get("split") or "").strip()
    if split:
        try:
            val = float(split)
            if 20 <= val <= 82:
                out["split"] = f"{val:g}"
        except ValueError:
            pass
    return out


def _places_pair_context(
    S: State,
    key: tuple,
    attr: List[Dict],
    username: Optional[str],
    mode: Optional[str],
    dataset: Optional[str],
) -> Dict:
    """Build structured presentation metadata for the places pair-comparison UI."""
    geom_a, geom_b = S.data.geometries(key)
    loc_a, loc_b = geom_a.centroid, geom_b.centroid
    distance_m = spatial.haversine_distance_m(loc_a, loc_b)

    attr_a, attr_b = attr[0], attr[1]
    id_b, provider_b, id_a, provider_a = key

    total_pairs = len(S.pairs)
    n_left = S.get_n_left(mode, username) if mode else 0
    done_pairs = max(0, total_pairs - n_left) if mode != "review" else n_left
    progress_pct = round((done_pairs / total_pairs) * 100) if total_pairs else 0

    user_vote = None
    user_note = ""
    if username:
        for res in reversed(S.results):
            if S._result_key(res) == tuple(key) and res.get("username") == username:
                vote_code = res.get(S.label_col)
                if vote_code:
                    user_vote = {
                        "code": vote_code,
                        "label": PLACES_LABEL_DISPLAY.get(vote_code, vote_code),
                    }
                    user_note = res.get("notes") or ""
                break

    map_config = {
        "a": {
            "lat": round(loc_a.y, 6),
            "lon": round(loc_a.x, 6),
            "name": "" if attr_a.get("name") == MISSING else str(attr_a.get("name", "")),
            "taxonomy": "" if attr_a.get("taxonomy") == MISSING else str(attr_a.get("taxonomy", "")),
            "provider": "" if attr_a.get("provider") == MISSING else str(attr_a.get("provider", "")),
        },
        "b": {
            "lat": round(loc_b.y, 6),
            "lon": round(loc_b.x, 6),
            "name": "" if attr_b.get("name") == MISSING else str(attr_b.get("name", "")),
            "taxonomy": "" if attr_b.get("taxonomy") == MISSING else str(attr_b.get("taxonomy", "")),
            "provider": "" if attr_b.get("provider") == MISSING else str(attr_b.get("provider", "")),
        },
        "distance_m": round(distance_m),
        "distance_label": spatial.format_distance(distance_m),
        "interactive": True,
    }

    return {
        "distance_m": round(distance_m),
        "distance_label": spatial.format_distance(distance_m),
        "distance_far": distance_m >= 300,
        "coords_a": {"lat": round(loc_a.y, 6), "lon": round(loc_a.x, 6)},
        "coords_b": {"lat": round(loc_b.y, 6), "lon": round(loc_b.x, 6)},
        "map_config": map_config,
        "record_id_a": id_a,
        "record_id_b": id_b,
        "provider_a": provider_a,
        "provider_b": provider_b,
        "maps_query_a": _lookup_query(attr_a, loc_a),
        "maps_query_b": _lookup_query(attr_b, loc_b),
        "web_query_a": _web_search_query(attr_a),
        "web_query_b": _web_search_query(attr_b),
        "websites_a": _parse_urls(attr_a.get("website")),
        "websites_b": _parse_urls(attr_b.get("website")),
        "socials_a": _parse_urls(attr_a.get("socials")),
        "socials_b": _parse_urls(attr_b.get("socials")),
        "field_status": _compare_place_attrs(attr_a, attr_b),
        "total_pairs": total_pairs,
        "done_pairs": done_pairs,
        "progress_pct": progress_pct,
        "current_user": username or "",
        "current_dataset": dataset or "",
        "current_mode": mode or "",
        "user_vote": user_vote,
        "user_note": user_note,
    }


def _lookup_query(record: Dict, point) -> str:
    parts = [str(record.get(k)).strip() for k in ("name", "address") if record.get(k) not in (None, "", MISSING)]
    return " ".join(parts) if parts else f"{point.y:.6f},{point.x:.6f}"


def _web_search_query(record: Dict) -> str:
    name = record.get("name")
    address = record.get("address")
    parts = []
    if name not in (None, "", MISSING):
        parts.append(f'"{str(name).strip()}"')
    if address not in (None, "", MISSING):
        parts.append(str(address).strip())
    return " ".join(parts)


def _parse_urls(raw) -> List[Dict[str, str]]:
    if raw in (None, "", MISSING):
        return []
    items = []
    for part in str(raw).split(","):
        token = part.strip()
        if not token:
            continue
        if "://" in token:
            parsed = urlsplit(token)
            if parsed.scheme.lower() not in ("http", "https"):
                continue
            href = token
        else:
            if ":" in token.split("/", 1)[0]:
                continue
            href = f"https://{token}"
            parsed = urlsplit(href)
        host = parsed.netloc.removeprefix("www.")
        path = parsed.path.rstrip("/")
        label = f"{host}{path}" if host else token
        items.append({"href": href, "label": label, "raw": token})
    return items


def _norm_text(value) -> str:
    if value in (None, "", MISSING):
        return ""
    return re.sub(r"[\W_]+", " ", str(value).casefold()).strip()


def _phone_digits(raw) -> List[str]:
    if raw in (None, "", MISSING):
        return []
    result = []
    for part in str(raw).split(","):
        digits = re.sub(r"\D+", "", part)
        if digits:
            result.append(digits)
    return result


def _phones_match(raw_a, raw_b) -> bool:
    nums_a, nums_b = _phone_digits(raw_a), _phone_digits(raw_b)
    if not nums_a or not nums_b:
        return False
    for a in nums_a:
        for b in nums_b:
            if a == b:
                return True
            # Match national vs E.164 variants (e.g. 08982940645 vs +49 89 82 94 0645, 8644723777 vs +18644723777)
            short, long_ = (a, b) if len(a) <= len(b) else (b, a)
            trimmed = short.lstrip("0")
            if len(trimmed) >= 7 and long_.endswith(trimmed):
                return True
    return False


def _norm_url_set(raw) -> set:
    urls = _parse_urls(raw)
    return {u["label"].casefold().rstrip("/") for u in urls}


def _compare_place_attrs(attr_a: Dict, attr_b: Dict) -> Dict[str, str]:
    """Classify each display attribute as 'same', 'diff', 'one_missing', or 'both_missing'."""
    status = {}
    for field in ("name", "address", "taxonomy", "phone", "website", "socials", "brand", "operating_status", "provider"):
        va, vb = attr_a.get(field), attr_b.get(field)
        a_missing = va in (None, "", MISSING)
        b_missing = vb in (None, "", MISSING)
        if a_missing and b_missing:
            status[field] = "both_missing"
        elif a_missing or b_missing:
            status[field] = "one_missing"
        elif field == "phone":
            status[field] = "same" if _phones_match(va, vb) else "diff"
        elif field in ("website", "socials"):
            sa, sb = _norm_url_set(va), _norm_url_set(vb)
            status[field] = "same" if (sa and sb and bool(sa & sb)) else "diff"
        else:
            status[field] = "same" if _norm_text(va) == _norm_text(vb) else "diff"
    return status
