"""Shared config and Google Maps Distance Matrix fetch logic."""

import copy
import json
import math
import os
import sys

import requests

API_KEY_ENV = "GOOGLE_MAPS_API_KEY"
API_KEY_FILE = "api_key.txt"  # fallback for scheduled tasks that have no env var
DISTANCE_MATRIX_URL = "https://maps.googleapis.com/maps/api/distancematrix/json"
PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTES_CONFIG_FILE = "routes_config.json"

# A junction has no "travel time" of its own, so Google's Distance Matrix
# (which needs an origin and a destination) measures a short segment
# straddling it instead — two points this far apart (degrees latitude;
# ~0.002 is about 220m), centered on the junction. Tested empirically:
# shorter spans (~100m) detour around one-way streets/circles far more
# often, since a short, direct path frequently doesn't exist there.
JUNCTION_STRADDLE_OFFSET_DEG = 0.002

# Seed data the first time routes_config.json doesn't exist yet. After that,
# the JSON file is the source of truth — edit it directly, or through the
# dashboard's "Manage monitored routes" section.
DEFAULT_CITIES = {
    "Surat": {
        "routes": [
            ["Udhna -> Lal Darwaja", [21.1535, 72.8300], [21.1702, 72.8311]],
            ["Lal Darwaja -> Varachha Road", [21.1702, 72.8311], [21.2141, 72.8470]],
            ["Adajan -> Vesu", [21.1855, 72.7731], [21.1385, 72.7709]],
            ["Vesu -> Lal Darwaja", [21.1385, 72.7709], [21.1702, 72.8311]],
            ["Varachha Road -> Adajan", [21.2141, 72.8470], [21.1855, 72.7731]],
        ],
    },
    "Rajkot": {
        "routes": [
            ["Gondal Road -> Race Course", [22.2693, 70.7893], [22.3011, 70.7766]],
            ["Race Course -> University Road", [22.3011, 70.7766], [22.3160, 70.7840]],
            ["Kalawad Road -> 150 Feet Ring Road", [22.2975, 70.7793], [22.2869, 70.7931]],
            ["University Road -> 150 Feet Ring Road", [22.3160, 70.7840], [22.2869, 70.7931]],
            ["Gondal Road -> Kalawad Road", [22.2693, 70.7893], [22.2975, 70.7793]],
        ],
    },
}


def load_cities(path=ROUTES_CONFIG_FILE):
    """Load the monitored city/route config, seeding the file with defaults the first time."""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    seed = copy.deepcopy(DEFAULT_CITIES)
    save_cities(seed, path)
    return seed


def save_cities(cities, path=ROUTES_CONFIG_FILE):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cities, f, indent=2)


def get_api_key():
    key = os.environ.get(API_KEY_ENV)
    if key:
        return key
    if os.path.isfile(API_KEY_FILE):
        with open(API_KEY_FILE, "r", encoding="utf-8") as f:
            key = f.read().strip()
        if key:
            return key
    sys.exit(
        "Missing API key. Either set it for this terminal:\n"
        f'  PowerShell:  $env:{API_KEY_ENV} = "your-key-here"\n'
        f"or save it once (needed for the scheduled task) by creating a file named "
        f"'{API_KEY_FILE}' in this folder containing just the key."
    )


def _straddle_directions(point, offset_deg):
    """Candidate point-pairs straddling a junction, in four directions (N-S,
    E-W, and the two diagonals), each the same physical distance apart."""
    lat, lon = point
    lon_offset = offset_deg / math.cos(math.radians(lat))  # degrees longitude for the same physical span
    diag_lat = offset_deg / math.sqrt(2)
    diag_lon = lon_offset / math.sqrt(2)
    return {
        "N-S": ([lat - offset_deg, lon], [lat + offset_deg, lon]),
        "E-W": ([lat, lon - lon_offset], [lat, lon + lon_offset]),
        "NE-SW": ([lat - diag_lat, lon - diag_lon], [lat + diag_lat, lon + diag_lon]),
        "NW-SE": ([lat - diag_lat, lon + diag_lon], [lat + diag_lat, lon - diag_lon]),
    }


def calibrate_junction_points(point, api_key, offset_deg=JUNCTION_STRADDLE_OFFSET_DEG, max_detour_factor=3.0):
    """Pick which direction to straddle a junction in, instead of always N-S.
    A plain fixed offset can land on the wrong side of a one-way street or
    divider, making Google route a multi-km detour between two points that
    are really ~200m apart — that detour's "congestion" has nothing to do
    with the junction. This tries all four directions, discards any whose
    routed distance is an unreasonable multiple of the expected ~200m (a
    detour), and among what's left keeps the busiest one — the junction's
    main road, not a quiet side street. Returns (point_a, point_b, direction,
    result, is_sane); is_sane is False only if every direction detoured, in
    which case the least-bad one is returned so the junction still gets data,
    but it's worth a manual look."""
    expected_m = offset_deg * 2 * 111_320  # straight-line span, meters
    candidates = []
    for direction, (pt_a, pt_b) in _straddle_directions(point, offset_deg).items():
        try:
            r = fetch_route_traffic(pt_a, pt_b, api_key)
        except (requests.RequestException, RuntimeError):
            continue
        is_sane = r["distance_m"] is not None and r["distance_m"] <= expected_m * max_detour_factor
        candidates.append((direction, pt_a, pt_b, r, is_sane))

    if not candidates:
        raise RuntimeError("Could not measure any direction around this junction.")

    pool = [c for c in candidates if c[4]] or candidates
    direction, pt_a, pt_b, r, is_sane = max(
        pool, key=lambda c: c[3]["congestion_ratio"] if c[3]["congestion_ratio"] is not None else -999
    )
    return pt_a, pt_b, direction, r, is_sane


# Fixed categorical order (never cycled) — reused by the CLI charts and the dashboard.
CATEGORICAL_PALETTE = [
    "#257de0", "#f47230", "#00b894", "#f2a600",
    "#ee7fac", "#008a17", "#6a4ce2", "#ec4647",
]


def assign_colors(names):
    """Map each name to a stable color from the fixed categorical order."""
    return {name: CATEGORICAL_PALETTE[i % len(CATEGORICAL_PALETTE)] for i, name in enumerate(sorted(names))}


def search_places(query, api_key, max_results=5):
    """Search for places matching a free-text query (Places API, New); returns a
    list of candidates (name, address, lat, lng) for the user to pick from,
    instead of guessing one."""
    resp = requests.post(
        PLACES_TEXT_SEARCH_URL,
        json={"textQuery": query, "maxResultCount": max_results},
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": "places.displayName,places.formattedAddress,places.location",
        },
        timeout=10,
    )
    if not resp.ok:
        detail = resp.json().get("error", {}).get("message", resp.text)
        raise RuntimeError(f"Place search failed ({resp.status_code}): {detail}")
    places = resp.json().get("places", [])
    return [
        {
            "name": place.get("displayName", {}).get("text", ""),
            "address": place.get("formattedAddress", ""),
            "lat": place["location"]["latitude"],
            "lng": place["location"]["longitude"],
        }
        for place in places
    ]


def fetch_route_traffic(origin, dest, api_key):
    resp = requests.get(
        DISTANCE_MATRIX_URL,
        params={
            "origins": f"{origin[0]},{origin[1]}",
            "destinations": f"{dest[0]},{dest[1]}",
            "departure_time": "now",
            "traffic_model": "best_guess",
            "key": api_key,
        },
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("status") != "OK":
        raise RuntimeError(f"API status {payload.get('status')}: {payload.get('error_message', '')}")

    element = payload["rows"][0]["elements"][0]
    if element.get("status") != "OK":
        raise RuntimeError(f"Element status {element.get('status')}")

    # "duration" is Google's typical-conditions estimate for this road, not a literal
    # zero-traffic floor — so congestion_ratio can go negative (lighter than typical),
    # not just positive (heavier than typical). Confirmed in practice: it swings from
    # ~-25% at 2am to ~+20% at 6pm on long-standing routes, a sensible daily cycle.
    duration = element["duration"]["value"]  # seconds, typical conditions
    duration_in_traffic = element["duration_in_traffic"]["value"]  # seconds, current traffic
    distance_m = element["distance"]["value"]
    congestion_ratio = (duration_in_traffic / duration - 1) if duration else None

    return {
        "duration_s": duration,
        "duration_in_traffic_s": duration_in_traffic,
        "distance_m": distance_m,
        "congestion_ratio": congestion_ratio,
    }
