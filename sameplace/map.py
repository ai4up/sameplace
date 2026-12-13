import html
import json
import os
from pathlib import Path
from typing import Any, Callable, Optional

from geopandas import GeoDataFrame
import folium
import geopandas as gpd

from sameplace.state import State
from sameplace import spatial
from sameplace.candidate_pairs import CandidatePairs
from sameplace.place_pairs import MISSING

BUILDING_LAYER_COLORS = {
    "map": {
        "new": {
            "default": {"color": "coral", "fillOpacity": 0.2, "fillColor": "coral", "weight": 2, "dashArray": None},
            "highlight": {"color": "orangered", "fillOpacity": 0.4, "fillColor": "coral", "weight": 4, "dashArray": "5, 8"},
        },
        "existing": {
            "default": {"color": "steelblue", "fillOpacity": 0.4, "fillColor": "skyblue", "weight": 2},
            "highlight": {"color": "steelblue", "fillOpacity": 0.6, "fillColor": "skyblue", "weight": 4},
        },
    },
    "satellite": {
        "new": {
            "default": {"color": "coral", "fillOpacity": 0, "weight": 3, "dashArray": None},
            "highlight": {"color": "red", "fillOpacity": 0, "weight": 6, "dashArray": "5, 8"},
        },
        "existing": {
            "default": {"color": "skyblue", "fillOpacity": 0, "weight": 3},
            "highlight": {"color": "skyblue", "fillOpacity": 0, "weight": 5},
        },
    },
}


def create_places_pair_tutorial_html(filepath: str) -> None:
    """
    Create a demo Folium HTML map with an example candidate pair of places.
    """
    loc_a = (18.44785, -66.07627)
    loc_b = (18.44783, -66.07578)
    m = _initialize_map(location=(18.44784, -66.07602), zoom_level=18, baselayer="OpenStreetMap")

    _add_places_connection(m, loc_a, loc_b, "52 m")
    _add_places_marker(
        m,
        loc_a,
        "A",
        "#3b5bdb",
        _place_tooltip({"name": "Cafe Del Sol", "taxonomy": "coffee_shop", "provider": "meta"}, badge="A", color="#3b5bdb"),
    )
    _add_places_marker(
        m,
        loc_b,
        "B",
        "#0d9488",
        _place_tooltip({"name": "Café del Sol", "taxonomy": "cafe", "provider": "osm"}, badge="B", color="#0d9488"),
    )
    _add_places_map_chrome(m, bounds=[list(loc_a), list(loc_b)], interactive=False)

    m.save(filepath)


def create_buildings_pair_tutorial_html(filepath: str) -> None:
    """
    Create a demo Folium HTML map with an example candidate pair and an instruction text.
    """
    # Load demo data
    demo_data_path = Path(__file__).parent / "data" / "tutorial-candidate.parquet"
    gdf = gpd.read_parquet(demo_data_path)
    existing_buildings = gdf.loc[["A", "A_candidate"]]
    new_buildings = gdf.loc[["B", "B_candidate"]]

    c = new_buildings.centroid.loc["B_candidate"]
    loc = spatial.to_lat_lon(c.x, c.y, existing_buildings.crs)

    # Initialize map and add demo buildings
    m = _initialize_map(loc, 20)
    _add_stylized_buildings_layer(m, existing_buildings, "Existing Buildings", "existing", "A_candidate")
    _add_stylized_buildings_layer(m, new_buildings, "New Buildings", "new", "B_candidate")
    _add_tutorial_marker(m, loc)
    _add_baselayer_marker(m)

    m.save(filepath)


def create_buildings_neighborhood_tutorial_html(filepath: str) -> None:
    """
    Create a demo Folium HTML map with an example neighborhood and an instruction text.
    """
    # Load demo data
    demo_data_path = Path(__file__).parent / "data" / "tutorial-neighborhood.zip"
    data = CandidatePairs.load(demo_data_path)
    data.preliminary_matching_estimate()
    pairs = data.pairs_to_gdf()

    # Initialize map and add demo buildings
    m = _initialize_map((44.8031, 3.42505), 20)
    _add_stylized_buildings_layer(m, data.dataset_a, "Existing Buildings", "existing")
    _add_stylized_buildings_layer(m, data.dataset_b, "New Buildings", "new")
    _add_legend(m)
    _disable_leaflet_click_outline(m)
    _inject_matching_relationships(m, pairs)
    _inject_custom_js(m)

    folium.LayerControl(collapsed=True).add_to(m)

    m.save(filepath)


def create_places_pair_html(state: State, key: tuple, filepath: Path) -> None:
    """
    Create a Folium HTML map for a candidate pair of places.
    """
    if filepath.is_file():
        return

    candidate_pair = state.get_candidate_pair(key)
    attr_existing, attr_new = state.get_candidate_attr(key)
    loc_existing = candidate_pair["geometry_existing"].centroid
    loc_new = candidate_pair["geometry_new"].centroid

    dist_m = spatial.haversine_distance_m(loc_existing, loc_new)
    dist_label = spatial.format_distance(dist_m)
    pt_a = (loc_existing.y, loc_existing.x)
    pt_b = (loc_new.y, loc_new.x)

    if dist_m < 15:
        mid = ((pt_a[0] + pt_b[0]) / 2, (pt_a[1] + pt_b[1]) / 2)
        m = _initialize_map(location=mid, zoom_level=18, baselayer="OpenStreetMap")
        bounds = [[mid[0] - 0.00045, mid[1] - 0.00045], [mid[0] + 0.00045, mid[1] + 0.00045]]
    else:
        bounds = spatial.bounds(loc_existing, loc_new)
        m = _initialize_map(bounds=bounds, baselayer="OpenStreetMap")

    # Separate pins visually by a few pixels when they share the exact same coordinate so both remain visible
    same_spot = dist_m < 4
    if dist_m >= 5:
        _add_places_connection(m, pt_a, pt_b, dist_label if dist_m >= 40 else None)

    _add_places_marker(
        m,
        pt_a,
        "A",
        "#3b5bdb",
        _place_tooltip(attr_existing, badge="A", color="#3b5bdb"),
        anchor_offset=(-12, 0) if same_spot else (0, 0),
    )
    _add_places_marker(
        m,
        pt_b,
        "B",
        "#0d9488",
        _place_tooltip(attr_new, badge="B", color="#0d9488"),
        anchor_offset=(12, 0) if same_spot else (0, 0),
    )
    _disable_leaflet_click_outline(m)
    _add_places_map_chrome(m, bounds=bounds, interactive=True)

    folium.LayerControl(collapsed=True).add_to(m)

    m.save(filepath)


def create_buildings_pair_html(state: State, key: tuple, filepath: Path) -> None:
    """
    Create a Folium HTML map for a candidate pair of buildings.
    """
    if filepath.is_file():
        return

    id_existing, id_new = key
    candidate_pair = state.get_candidate_pair(key)

    c = candidate_pair["geometry_new"].centroid
    existing_buildings = state.get_existing_features_near(c)
    new_buildings = state.get_new_features_near(c)

    loc = spatial.to_lat_lon(c.x, c.y, existing_buildings.crs)
    m = _initialize_map(loc, 20)

    _add_stylized_buildings_layer(m, existing_buildings, "Existing Buildings", "existing", id_existing)
    _add_stylized_buildings_layer(m, new_buildings, "New Buildings", "new", id_new)

    _add_legend(m, candidates_highlighted=True)
    _add_satellite_imagery_toogle(m)
    _disable_leaflet_click_outline(m)
    _inject_custom_js(m)

    folium.LayerControl(collapsed=True).add_to(m)

    m.save(filepath)


def create_buildings_neighborhood_html(state: State, id: str, filepath: Path) -> None:
    """
    Create a Folium HTML map with all building candidate pairs in a neighborhood.
    """
    if filepath.is_file():
        return

    candidate_pairs = state.get_candidate_pairs(id)
    existing_buildings = state.get_existing_features(id)
    new_buildings = state.get_new_features(id)

    new_buildings = new_buildings.loc[candidate_pairs["id_new"].unique()]
    existing_buildings = existing_buildings.loc[candidate_pairs["id_existing"].unique()]

    loc = spatial.center_lat_lon(candidate_pairs["geometry_new"])
    m = _initialize_map(loc, 19)

    _add_stylized_buildings_layer(m, existing_buildings, "Existing Buildings", "existing")
    _add_stylized_buildings_layer(m, new_buildings, "New Buildings", "new")

    _add_legend(m)
    _add_satellite_imagery_toogle(m)
    _disable_leaflet_click_outline(m)
    _inject_matching_relationships(m, candidate_pairs)
    _inject_custom_js(m)

    folium.LayerControl(collapsed=True).add_to(m)

    m.save(filepath)


def _initialize_map(location: tuple[float, float] = None, zoom_level: int = None, bounds: list[list[float]] = None, baselayer: str = "CartoDB Positron") -> folium.Map:
    m = folium.Map(location=location, zoom_start=zoom_level, tiles=None)
    if bounds:
        m.fit_bounds(bounds, padding=(50, 50))

    # Highest resolution
    carto_api_key = os.getenv("CARTO_API_KEY")
    carto = folium.TileLayer(
        tiles="https://basemaps.cartocdn.com/rastertiles/light_all/{z}/{x}/{y}{r}.png" + (f"?key={carto_api_key}" if carto_api_key else ""),
        attr='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>',
        name="CartoDB Positron",
        max_native_zoom=18,
        max_zoom=20,
        show=(baselayer == "CartoDB Positron"),
    )
    # Familiar map style
    osm = folium.TileLayer(
        "OpenStreetMap",
        name="OpenStreetMap",
        show=(baselayer == "OpenStreetMap"),
    )
    # Satellite imagery
    esri = folium.TileLayer(
        tiles='https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        attr='Esri',
        name='Esri Satellite',
        max_native_zoom=18,
        max_zoom=20,
        show=(baselayer == "Esri Satellite"),
    )
    # Base map without buildings
    esri_topo = folium.TileLayer(
        "Esri.WorldTopoMap",
        name="Esri WorldTopoMap",
        max_native_zoom=18,
        max_zoom=19,
        show=(baselayer == "Esri WorldTopoMap"),
    )

    carto.add_to(m)
    osm.add_to(m)
    esri.add_to(m)
    esri_topo.add_to(m)

    _inject_var(m, 'cartoPositron', carto.get_name())
    _inject_var(m, 'osm', osm.get_name())
    _inject_var(m, 'esriSatellite', esri.get_name())
    _inject_var(m, 'esriTopo', esri.get_name())

    return m


def _add_places_marker(
    m: folium.Map,
    location: tuple[float, float],
    label: str,
    color: str,
    tooltip: Optional[str] = None,
    anchor_offset: tuple[int, int] = (0, 0),
) -> None:
    dx, dy = anchor_offset
    pin_html = f"""
    <div class="sp-pin sp-pin-{label.lower()}" data-pin="{label}" style="--pin-color: {color};">
      <svg width="34" height="42" viewBox="0 0 34 42" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <path d="M17 1C8.716 1 2 7.716 2 16c0 10.2 13.05 22.86 14.37 24.11a.92.92 0 0 0 1.26 0C18.95 38.86 32 26.2 32 16 32 7.716 25.284 1 17 1Z"
              fill="{color}" stroke="#ffffff" stroke-width="2.5"/>
        <text x="17" y="21" text-anchor="middle" fill="#ffffff"
              font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
              font-size="13.5" font-weight="700">{html.escape(label)}</text>
      </svg>
    </div>
    """
    folium.Marker(
        location=location,
        tooltip=folium.Tooltip(tooltip, direction="top", offset=(0, -34), sticky=False) if tooltip else None,
        icon=folium.DivIcon(
            html=pin_html,
            icon_size=(34, 42),
            icon_anchor=(17 - dx, 41 - dy),
            class_name="sp-pin-wrapper",
        ),
    ).add_to(m)


def _add_places_connection(
    m: folium.Map,
    loc_a: tuple[float, float],
    loc_b: tuple[float, float],
    distance_label: Optional[str] = None,
) -> None:
    folium.PolyLine(
        locations=[loc_a, loc_b],
        color="#334155",
        weight=2,
        opacity=0.65,
        dash_array="5, 6",
    ).add_to(m)
    if not distance_label:
        return
    mid = ((loc_a[0] + loc_b[0]) / 2, (loc_a[1] + loc_b[1]) / 2)
    badge_html = f'<div class="sp-dist-badge">{html.escape(distance_label)}</div>'
    folium.Marker(
        location=mid,
        interactive=False,
        icon=folium.DivIcon(
            html=badge_html,
            icon_size=(0, 0),
            icon_anchor=(0, 0),
            class_name="sp-dist-wrapper",
        ),
    ).add_to(m)


def _add_places_map_chrome(m: folium.Map, bounds: list[list[float]], interactive: bool = True) -> None:
    _inject_css(m, """
    .sp-pin-wrapper {
        background: transparent;
        border: none;
    }
    .sp-pin {
        filter: drop-shadow(0 3px 6px rgba(15, 23, 42, 0.28));
        transition: transform 0.16s ease, filter 0.16s ease;
        transform-origin: 50% 95%;
    }
    .sp-pin:hover,
    .sp-pin.is-emphasized {
        transform: scale(1.16);
        filter: drop-shadow(0 6px 12px rgba(15, 23, 42, 0.36));
    }
    .sp-dist-wrapper {
        background: transparent;
        border: none;
        pointer-events: none;
    }
    .sp-dist-badge {
        display: inline-block;
        transform: translate(-50%, -50%);
        background: rgba(255, 255, 255, 0.94);
        color: #1e293b;
        border: 1px solid rgba(148, 163, 184, 0.45);
        border-radius: 999px;
        padding: 2px 8px;
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        font-size: 11px;
        font-weight: 600;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
        box-shadow: 0 1px 4px rgba(15, 23, 42, 0.12);
    }
    .leaflet-tooltip {
        background: rgba(15, 23, 42, 0.95);
        color: #f8fafc;
        border: none;
        border-radius: 8px;
        padding: 7px 10px;
        box-shadow: 0 6px 18px rgba(15, 23, 42, 0.24);
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        font-size: 12px;
        line-height: 1.4;
    }
    .leaflet-tooltip-top::before {
        border-top-color: rgba(15, 23, 42, 0.95);
    }
    .sp-tt-head {
        display: flex;
        align-items: center;
        gap: 6px;
        font-weight: 600;
    }
    .sp-tt-badge {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 17px;
        height: 17px;
        border-radius: 5px;
        font-size: 10px;
        font-weight: 700;
        color: #fff;
        flex: none;
    }
    .sp-tt-meta {
        color: #cbd5e1;
        font-size: 11px;
        margin-top: 2px;
    }
    .sp-map-toolbar {
        position: fixed;
        bottom: 14px;
        left: 14px;
        z-index: 1000;
        display: flex;
        align-items: center;
        gap: 6px;
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    }
    .sp-map-seg {
        display: inline-flex;
        background: rgba(255, 255, 255, 0.96);
        border: 1px solid rgba(148, 163, 184, 0.35);
        border-radius: 9px;
        padding: 3px;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12);
    }
    .sp-map-btn {
        appearance: none;
        border: none;
        background: transparent;
        color: #475569;
        font-size: 12px;
        font-weight: 600;
        padding: 5px 10px;
        border-radius: 6px;
        cursor: pointer;
        transition: background-color 0.15s ease, color 0.15s ease;
    }
    .sp-map-btn:hover {
        color: #0f172a;
        background: #f1f5f9;
    }
    .sp-map-btn.is-active {
        background: #1e2460;
        color: #ffffff;
    }
    .sp-map-recenter {
        appearance: none;
        border: 1px solid rgba(148, 163, 184, 0.35);
        background: rgba(255, 255, 255, 0.96);
        color: #334155;
        font-size: 12px;
        font-weight: 600;
        padding: 7px 11px;
        border-radius: 9px;
        cursor: pointer;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12);
        transition: background-color 0.15s ease, color 0.15s ease;
    }
    .sp-map-recenter:hover {
        background: #f8fafc;
        color: #0f172a;
    }
    .leaflet-control-layers {
        border: 1px solid rgba(148, 163, 184, 0.35) !important;
        border-radius: 9px !important;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12) !important;
    }
    .leaflet-bar {
        border: 1px solid rgba(148, 163, 184, 0.35) !important;
        border-radius: 9px !important;
        overflow: hidden;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12) !important;
    }
    """)

    if not interactive:
        return

    _inject_var(m, "map", m.get_name())
    _inject_var(m, "initialBounds", json.dumps(bounds))
    _inject_element(m, """
    <div class="sp-map-toolbar" role="toolbar" aria-label="Map controls">
      <div class="sp-map-seg" role="group" aria-label="Basemap">
        <button type="button" class="sp-map-btn is-active" id="spBtnStreet">Map</button>
        <button type="button" class="sp-map-btn" id="spBtnSat">Satellite</button>
      </div>
      <button type="button" class="sp-map-recenter" id="spBtnRecenter" title="Recenter on pair (C)">Recenter</button>
    </div>
    <script>
    document.addEventListener("DOMContentLoaded", function () {
      const btnStreet = document.getElementById("spBtnStreet");
      const btnSat = document.getElementById("spBtnSat");
      const btnRecenter = document.getElementById("spBtnRecenter");
      let isSat = false;

      function setMode(sat) {
        if (!window.map) return;
        isSat = sat;
        const baseLayers = [window.osm, window.cartoPositron, window.esriSatellite, window.esriTopo];
        baseLayers.forEach(function (l) {
          if (l && window.map.hasLayer(l)) window.map.removeLayer(l);
        });
        const target = sat ? window.esriSatellite : window.osm;
        if (target) window.map.addLayer(target);
        btnStreet.classList.toggle("is-active", !sat);
        btnSat.classList.toggle("is-active", sat);
      }

      function recenter() {
        if (!window.map || !window.initialBounds) return;
        window.map.fitBounds(window.initialBounds, { padding: [56, 56], maxZoom: 19 });
      }

      btnStreet.addEventListener("click", function () { setMode(false); });
      btnSat.addEventListener("click", function () { setMode(true); });
      btnRecenter.addEventListener("click", recenter);

      window.addEventListener("message", function (event) {
        if (event.origin !== window.location.origin) return;
        const data = event.data || {};
        if (data.type === "sameplace:toggle-satellite") {
          setMode(!isSat);
        } else if (data.type === "sameplace:recenter") {
          recenter();
        } else if (data.type === "sameplace:highlight-pin") {
          document.querySelectorAll(".sp-pin").forEach(function (el) {
            el.classList.toggle("is-emphasized", el.dataset.pin === data.pin);
          });
        }
      });

      // Forward labeling keyboard shortcuts pressed while the map iframe has focus
      document.addEventListener("keydown", function (event) {
        if (event.metaKey || event.ctrlKey || event.altKey) return;
        const forwardKeys = [
          "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown",
          "Enter", "Escape", "Backspace", "?", "/", "1", "2", "g", "G", "s", "S", "c", "C", "n", "N", "r", "R"
        ];
        if (forwardKeys.includes(event.key)) {
          event.preventDefault();
          if (event.key === "s" || event.key === "S") {
            setMode(!isSat);
          } else if (event.key === "c" || event.key === "C") {
            recenter();
          } else {
            window.parent.postMessage({ type: "sameplace:keydown", key: event.key }, window.location.origin);
          }
        }
      });
    });
    </script>
    """)


def _place_tooltip(attr: dict, badge: Optional[str] = None, color: str = "#3b5bdb") -> Optional[str]:
    name = attr.get("name")
    taxonomy = attr.get("taxonomy")
    provider = attr.get("provider")
    has_name = name not in (None, "", MISSING)
    meta_parts = [
        str(v).replace("_", " ") if idx == 0 else str(v)
        for idx, v in enumerate((taxonomy, provider))
        if v not in (None, "", MISSING)
    ]
    if not has_name and not meta_parts:
        return None
    parts = []
    if badge:
        head = f'<span class="sp-tt-badge" style="background:{color};">{html.escape(badge)}</span>'
        title = html.escape(str(name)) if has_name else "Unnamed record"
        parts.append(f'<div class="sp-tt-head">{head}<span>{title}</span></div>')
    elif has_name:
        parts.append(f'<div class="sp-tt-head">{html.escape(str(name))}</div>')
    if meta_parts:
        parts.append(f'<div class="sp-tt-meta">{html.escape(", ".join(meta_parts))}</div>')
    return "".join(parts)


def _add_tutorial_marker(m: folium.Map, location: tuple[float, float]) -> None:
    folium.Marker(
        location=location,
        tooltip="Building pair to be labeled as 'Match' / 'No Match' / 'Unsure'.",
        icon=folium.Icon(color="lightred", icon="info-sign"),
    ).add_to(m)


def _add_baselayer_marker(m: folium.Map) -> None:
    folium.Marker(
        location=(44.80484, 3.34594),
        tooltip="Building from the baselayer. Can be ignored. Choose 'Esri WorldTopoMap' for a baselayer without buildings (lower resolution).",
        icon=folium.Icon(color="lightgray", icon="info-sign"),
    ).add_to(m)


def _add_stylized_buildings_layer(
    m: folium.Map,
    gdf: GeoDataFrame,
    layer_name: str,
    layer_ref: str,
    highlight_id: Optional[str] = None,
) -> None:
    def style_function(feature):
        is_highlight = highlight_id is not None and feature["properties"].get("index") == highlight_id
        color_scheme = BUILDING_LAYER_COLORS["map"][layer_ref]
        return color_scheme["highlight"] if is_highlight else color_scheme["default"]

    gdf["type"] = layer_ref

    feature_group = folium.FeatureGroup(name=layer_name)
    geojson = _create_buildings_layer(gdf, style_function)
    geojson.add_to(feature_group)
    feature_group.add_to(m)

    _inject_var(m, layer_ref, geojson.get_name())

    if highlight_id:
        _inject_var(m, layer_ref + "Highlighted", json.dumps(highlight_id))


def _create_buildings_layer(
    gdf: GeoDataFrame,
    style_function: Callable[[dict], dict],
) -> folium.GeoJson:
    def highlight_function(_):
        return {"fillOpacity": 0.8}

    if gdf.empty:
        return folium.GeoJson({"type": "FeatureCollection", "features": []})

    tooltip = folium.GeoJsonTooltip(fields=["index"], aliases=["Building ID"])
    features = folium.GeoJson(
        gdf.reset_index(),
        tooltip=tooltip,
        style_function=style_function,
        highlight_function=highlight_function,
    )

    return features


def _inject_matching_relationships(m: folium.Map, candidate_pairs: GeoDataFrame) -> None:
    matches = candidate_pairs[candidate_pairs["match"]]
    if matches.empty:
        matching_edges = gpd.GeoDataFrame(geometry=[], crs=candidate_pairs["geometry_existing"].crs)
    else:
        matching_edges = spatial.connect_with_lines(
            matches.set_index("id_existing")["geometry_existing"],
            matches.set_index("id_new")["geometry_new"]
        ).reset_index(names=["id_existing", "id_new"])

    _inject_var(m, "pairs", candidate_pairs[["id_existing", "id_new", "match"]].to_json(orient='records'))
    _inject_var(m, "initialMatches", matching_edges.to_json(to_wgs84=True))


def _disable_leaflet_click_outline(m: folium.Map) -> None:
    _inject_css(m, """
    .leaflet-interactive:focus {
        outline: none;
    }
    """)


def _add_satellite_imagery_toogle(m: folium.Map) -> None:
    _inject_var(m, "styleMap", json.dumps(BUILDING_LAYER_COLORS))
    _inject_css(m, """
    .satellite-toggle-button {
        position: absolute;
        top: 10px;
        right: 10px;
        z-index: 9999;
        background: white;
        padding: 6px 10px;
        border: 1px solid #ccc;
        cursor: pointer;
        font-size: 14px;
        border-radius: 4px;
    }
    .leaflet-control-layers {
        top: 40px !important;
        right: 10px !important;
    }
    """)
    _inject_element(m, """
    <div class="satellite-toggle-button" id="satelliteToggleButton">Switch to Satellite</div>
    """)


def _add_legend(m: folium.Map, candidates_highlighted=False) -> None:
    candidates_entry = """
    <div>
        <span style="display: inline-block; width: 26px; height: 18px; position: relative; vertical-align: middle;">
            <i style="background: rgba(255, 127, 80, 0.2); width: 18px; height: 18px; display: inline-block;
                border: 3px dotted orangered; position: absolute; top: 0; left: 0; z-index: 2;"></i>
            <i style="background: rgba(135, 206, 235, 0.5); width: 18px; height: 18px; display: inline-block;\
                border: 3px solid steelblue; position: absolute; top: 0; left: 6px; z-index: 1;"></i>
        </span>
        Candidate Pair
    </div>
    """

    matching_edges_entry = """
    <div>
        <i style="border-top: 3px solid green; width: 18px;
            display: inline-block; margin-right: 6px; vertical-align: middle;"></i>
        Matching Relationships
    </div>
    """

    _inject_element(m, f"""
    <div style="position: fixed; bottom: 30px; left: 30px; background: rgba(255, 255, 255, 0.8);
            border: 1px solid lightgrey; z-index: 9999; font-size: 14px; padding: 10px; line-height: 18px;">
        <b style="display: block; margin-bottom: 6px;">Building Layers</b>

        <div style="margin-bottom: 6px;">
            <i style="background: rgba(255, 127, 80, 0.2); width: 18px; height: 18px; display: inline-block;
                border: 2px solid coral; margin-right: 6px; vertical-align: middle;"></i>
            New Buildings
        </div>

        <div style="margin-bottom: 6px;">
            <i style="background: rgba(135, 206, 235, 0.5); width: 18px; height: 18px; display: inline-block;
                border: 2px solid skyblue; margin-right: 6px; vertical-align: middle;"></i>
            Existing Buildings
        </div>

        {candidates_entry if candidates_highlighted else matching_edges_entry}
    </div>
    """)


def _inject_element(m: folium.Map, element: str) -> None:
    m.get_root().html.add_child(folium.Element(element))


def _inject_var(m: folium.Map, name: str, data: Any) -> None:
    _inject_element(m, f"""
    <script>
    document.addEventListener("DOMContentLoaded", function () {{
        window.{name} = {data};
    }});
    </script>
    """)


def _inject_css(m: folium.Map, css: str) -> None:
    m.get_root().header.add_child(folium.Element(f"""
    <style>
    {css}
    </style>
    """))


def _inject_custom_js(m: folium.Map) -> None:
    _inject_var(m, 'map', m.get_name())
    _inject_element(m, """
      <script src="/static/js/map_custom.js"></script>
    """)
