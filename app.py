"""
Dhafra Farm Water Advisor — Flask MVP application.

Run locally:
    pip install -r requirements.txt
    python app.py
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, redirect, render_template, request, url_for

from services.advisor import build_advice, load_crop_params
from services.nasa_power import fetch_nasa_power_data

BASE_DIR = Path(__file__).resolve().parent
FEEDBACK_FILE = BASE_DIR / "feedback.jsonl"

app = Flask(__name__)


def _parse_float(raw: str | None, default: float, min_val: float, max_val: float) -> float:
    try:
        val = float(raw) if raw is not None and raw != "" else default
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, val))


@app.route("/", methods=["GET", "POST"])
def index():
    crop_params = load_crop_params()
    default_eff = float(crop_params["default_irrigation_efficiency"]["value"])

    src = request.form if request.method == "POST" else request.args

    lat = _parse_float(src.get("lat"), 23.145298, -90.0, 90.0)
    lon = _parse_float(src.get("lon"), 53.798073, -180.0, 180.0)
    growth_stage = src.get("growth_stage") or "initial_winter_dormant"
    if growth_stage not in crop_params["kc_by_stage"]:
        growth_stage = "initial_winter_dormant"

    ecw = _parse_float(src.get("ecw"), 3.5, 0.0, 20.0)
    current_practice = _parse_float(src.get("current_practice"), 8.0, 0.0, 50.0)
    efficiency = _parse_float(src.get("efficiency"), default_eff, 0.30, 1.0)

    w_save = _parse_float(src.get("w_save"), 34.0, 0.0, 100.0)
    w_yield = _parse_float(src.get("w_yield"), 33.0, 0.0, 100.0)
    w_salinity = _parse_float(src.get("w_salinity"), 33.0, 0.0, 100.0)

    # Normalize weights to sum to 100 if user submitted non-100 values
    w_sum = w_save + w_yield + w_salinity
    if w_sum <= 0:
        w_save, w_yield, w_salinity = 34.0, 33.0, 33.0
    elif abs(w_sum - 100.0) > 0.5:
        w_save = round(w_save * 100.0 / w_sum)
        w_yield = round(w_yield * 100.0 / w_sum)
        w_salinity = 100 - w_save - w_yield

    weather = fetch_nasa_power_data(lat=lat, lon=lon)
    advice = build_advice(
        records=weather["records"],
        lat=lat,
        growth_stage=growth_stage,
        ecw_ds_m=ecw,
        current_practice_mm=current_practice,
        efficiency=efficiency,
        weights={
            "save_water": w_save,
            "protect_yield": w_yield,
            "limit_salinity": w_salinity,
        },
    )

    inputs = {
        "lat": lat,
        "lon": lon,
        "growth_stage": growth_stage,
        "ecw": ecw,
        "current_practice": current_practice,
        "efficiency": efficiency,
        "w_save": int(w_save),
        "w_yield": int(w_yield),
        "w_salinity": int(w_salinity),
    }

    return render_template(
        "index.html",
        inputs=inputs,
        advice=advice,
        provenance=weather["provenance"],
        stages=crop_params["kc_by_stage"],
    )


@app.route("/feedback", methods=["GET", "POST"])
def feedback():
    submitted = False
    if request.method == "POST":
        entry = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "tester_role": (request.form.get("tester_role") or "").strip(),
            "made_sense_1_to_5": request.form.get("made_sense") or "",
            "would_use": request.form.get("would_use") or "",
            "missing_or_wrong": (request.form.get("missing_or_wrong") or "").strip(),
            "free_text": (request.form.get("free_text") or "").strip(),
        }
        with open(FEEDBACK_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return redirect(url_for("feedback", saved="1"))

    submitted = request.args.get("saved") == "1"
    return render_template("feedback.html", submitted=submitted)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
