"""Shared config and Google Maps Distance Matrix fetch logic."""

import os
import sys

import requests

API_KEY_ENV = "GOOGLE_MAPS_API_KEY"
API_KEY_FILE = "api_key.txt"  # fallback for scheduled tasks that have no env var
DISTANCE_MATRIX_URL = "https://maps.googleapis.com/maps/api/distancematrix/json"

# Monitored routes per city: (label, (origin_lat, origin_lon), (dest_lat, dest_lon)).
# Coordinates are approximate city-road landmarks — adjust to the exact
# corridors/commutes you care about.
CITIES = {
    "Surat": {
        "routes": [
            ("Udhna -> Lal Darwaja", (21.1535, 72.8300), (21.1702, 72.8311)),
            ("Lal Darwaja -> Varachha Road", (21.1702, 72.8311), (21.2141, 72.8470)),
            ("Adajan -> Vesu", (21.1855, 72.7731), (21.1385, 72.7709)),
            ("Vesu -> Lal Darwaja", (21.1385, 72.7709), (21.1702, 72.8311)),
            ("Varachha Road -> Adajan", (21.2141, 72.8470), (21.1855, 72.7731)),
        ],
    },
    "Rajkot": {
        "routes": [
            ("Gondal Road -> Race Course", (22.2693, 70.7893), (22.3011, 70.7766)),
            ("Race Course -> University Road", (22.3011, 70.7766), (22.3160, 70.7840)),
            ("Kalawad Road -> 150 Feet Ring Road", (22.2975, 70.7793), (22.2869, 70.7931)),
            ("University Road -> 150 Feet Ring Road", (22.3160, 70.7840), (22.2869, 70.7931)),
            ("Gondal Road -> Kalawad Road", (22.2693, 70.7893), (22.2975, 70.7793)),
        ],
    },
}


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

    duration = element["duration"]["value"]  # seconds, no traffic
    duration_in_traffic = element["duration_in_traffic"]["value"]  # seconds, current traffic
    distance_m = element["distance"]["value"]
    congestion_ratio = (duration_in_traffic / duration - 1) if duration else None

    return {
        "duration_s": duration,
        "duration_in_traffic_s": duration_in_traffic,
        "distance_m": distance_m,
        "congestion_ratio": congestion_ratio,
    }
