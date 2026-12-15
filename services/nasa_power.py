"""
NASA POWER daily point API client (community=AG) with sample-data fallback.

API endpoint: https://power.larc.nasa.gov/api/temporal/daily/point
Spatial resolution: 0.5° latitude x 0.625° longitude (MERRA-2 based meteorology;
precipitation from gauge/satellite products on NASA POWER grid).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

NASA_POWER_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"
PARAMETERS = [
    "T2M",
    "T2M_MAX",
    "T2M_MIN",
    "RH2M",
    "WS2M",
    "ALLSKY_SFC_SW_DWN",
    "PRECTOTCORR",
]
PARAMETER_DESCRIPTIONS = {
    "T2M": "Mean air temperature at 2 m (°C)",
    "T2M_MAX": "Maximum air temperature at 2 m (°C)",
    "T2M_MIN": "Minimum air temperature at 2 m (°C)",
    "RH2M": "Relative humidity at 2 m (%)",
    "WS2M": "Wind speed at 2 m (m/s)",
    "ALLSKY_SFC_SW_DWN": "All-sky surface shortwave downward irradiance (MJ/m²/day)",
    "PRECTOTCORR": "Bias-corrected total precipitation (mm/day)",
}
SPATIAL_RESOLUTION = "0.5° × 0.625° (~55 km × 65 km, MERRA-2 reanalysis grid)"
MISSING_SENTINEL = -999.0

BASE_DIR = Path(__file__).resolve().parent.parent
SAMPLE_FILE = BASE_DIR / "data" / "sample_liwa.json"


def _clean_value(val: Any) -> Optional[float]:
    """Convert NASA POWER -999 sentinel or invalid values to None."""
    if val is None:
        return None
    try:
        fval = float(val)
    except (TypeError, ValueError):
        return None
    if fval <= -998.0:
        return None
    return fval


def _parse_power_payload(
    payload: Dict[str, Any],
    lat: float,
    lon: float,
    is_sample: bool,
    fetch_timestamp: str,
    fallback_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Normalize NASA POWER JSON payload into daily records + provenance."""
    props = payload.get("properties", {})
    param_map = props.get("parameter", {})

    # Collect sorted dates from T2M (or first available parameter)
    date_keys: List[str] = []
    for pname in PARAMETERS:
        if pname in param_map and isinstance(param_map[pname], dict):
            date_keys = sorted(param_map[pname].keys())
            break

    records: List[Dict[str, Any]] = []
    for yyyymmdd in date_keys:
        iso_date = f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:8]}"
        row: Dict[str, Any] = {"date": iso_date}
        for pname in PARAMETERS:
            raw = param_map.get(pname, {}).get(yyyymmdd)
            row[pname] = _clean_value(raw)
        records.append(row)

    # Keep only the most recent 30 days that have at least T2M_MAX and T2M_MIN
    valid_records = [
        r for r in records if r.get("T2M_MAX") is not None and r.get("T2M_MIN") is not None
    ]
    if valid_records:
        records = valid_records[-30:]
    else:
        records = records[-30:]

    date_range = (
        f"{records[0]['date']} to {records[-1]['date']}" if records else "Unavailable"
    )

    provenance = {
        "data_source": (
            "Bundled Liwa sample JSON (NASA POWER fallback)"
            if is_sample
            else "NASA POWER Daily Point API (Community: AG)"
        ),
        "api_endpoint": NASA_POWER_URL,
        "parameters": PARAMETERS,
        "parameter_descriptions": PARAMETER_DESCRIPTIONS,
        "spatial_resolution": SPATIAL_RESOLUTION,
        "coordinates": {"latitude": lat, "longitude": lon},
        "date_range": date_range,
        "fetch_timestamp": fetch_timestamp,
        "is_sample": is_sample,
        "fallback_reason": fallback_reason,
    }

    return {"records": records, "provenance": provenance}


def fetch_nasa_power_data(
    lat: float = 23.145298,
    lon: float = 53.798073,
    timeout_sec: int = 10,
) -> Dict[str, Any]:
    """Fetch last 30 available days from NASA POWER daily AG API, with sample fallback."""
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Query a 37-day window ending today so we reliably get 30 valid days despite
    # NASA POWER's ~2-5 day processing lag.
    end_dt = date.today()
    start_dt = end_dt - timedelta(days=37)

    params = {
        "parameters": ",".join(PARAMETERS),
        "community": "AG",
        "longitude": lon,
        "latitude": lat,
        "start": start_dt.strftime("%Y%m%d"),
        "end": end_dt.strftime("%Y%m%d"),
        "format": "JSON",
    }

    try:
        resp = requests.get(NASA_POWER_URL, params=params, timeout=timeout_sec)
        resp.raise_for_status()
        payload = resp.json()
        parsed = _parse_power_payload(
            payload=payload,
            lat=lat,
            lon=lon,
            is_sample=False,
            fetch_timestamp=now_utc,
        )
        if not parsed["records"]:
            raise ValueError("NASA POWER returned no valid daily records.")
        return parsed
    except Exception as exc:
        with open(SAMPLE_FILE, "r", encoding="utf-8") as f:
            sample_payload = json.load(f)
        return _parse_power_payload(
            payload=sample_payload,
            lat=lat,
            lon=lon,
            is_sample=True,
            fetch_timestamp=now_utc,
            fallback_reason=str(exc),
        )
