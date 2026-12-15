"""
Irrigation & salinity strategy advisor for Date Palms (Al Dhafra / Liwa).

Computes:
- Daily ET0 series using services.et0
- Crop water need ETc = Kc * ET0
- Effective rainfall (simple documented arid-zone assumption)
- Irrigation requirement IR = (ETc - P_eff) / efficiency
- Leaching requirement LR via FAO-29 (Ayers & Westcot, 1985, Eq. 5)
- Strategy comparison (Current practice vs Adjusted vs Adjusted + Leaching)
- Bilingual (English + Arabic) plain-language summary
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from services.et0 import compute_daily_et0

BASE_DIR = Path(__file__).resolve().parent.parent
CROP_PARAMS_FILE = BASE_DIR / "config" / "crop_params.json"


def load_crop_params() -> Dict[str, Any]:
    with open(CROP_PARAMS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def compute_effective_rainfall(
    rain_mm: float,
    etc_mm: float,
    factor: float,
    min_threshold_mm: float,
) -> float:
    """Simple effective rainfall assumption:
    - Rainfall <= min_threshold_mm (default 2.0 mm/day) is lost to interception/evaporation.
    - Above threshold, effective_rain = factor * (rain_mm - min_threshold_mm), capped at ETc.
    """
    if rain_mm <= min_threshold_mm:
        return 0.0
    eff = factor * (rain_mm - min_threshold_mm)
    return min(etc_mm, max(0.0, eff))


def compute_leaching_requirement(
    ecw_ds_m: float,
    ece_threshold_ds_m: float,
    multiplier: float = 5.0,
    max_lr_cap: float = 0.50,
) -> float:
    """FAO-29 Leaching Requirement (Ayers & Westcot, 1985, FAO Irrigation & Drainage Paper 29, Eq. 5):

        LR = ECw / (5 * ECe - ECw)

    Where:
        ECw = electrical conductivity of irrigation water [dS/m]
        ECe = crop salt tolerance threshold (saturated paste extract) [dS/m]
    Capped at max_lr_cap (default 0.50) for numerical stability.
    """
    if ecw_ds_m <= 0.0:
        return 0.0
    denom = multiplier * ece_threshold_ds_m - ecw_ds_m
    if denom <= 0.0:
        return max_lr_cap
    lr = ecw_ds_m / denom
    return min(max_lr_cap, max(0.0, lr))


def _assess_salt_risk(
    applied_mm: float,
    ir_no_leach_mm: float,
    ir_with_leach_mm: float,
    ecw_ds_m: float,
) -> Dict[str, str]:
    """Classify salt-buildup risk (Low / Medium / High) with explicit rule."""
    if ir_no_leach_mm <= 0.01:
        return {
            "level": "Low",
            "rule": "No irrigation needed today (ETc covered by rainfall).",
        }

    # Explicit rule:
    # - High: applied < 85% of ETc-based IR (under-irrigation concentrates salts), OR
    #         ECw >= 3.0 dS/m and applied < 95% of leaching-adjusted IR.
    # - Medium: applied >= 85% of IR, but < 98% of leaching-adjusted IR (insufficient leaching).
    # - Low: applied >= 98% of leaching-adjusted IR.
    if applied_mm < 0.85 * ir_no_leach_mm or (
        ecw_ds_m >= 3.0 and applied_mm < 0.95 * ir_with_leach_mm
    ):
        return {
            "level": "High",
            "rule": (
                "Applied < 85% of crop irrigation requirement, or ECw >= 3.0 dS/m "
                "without adequate leaching fraction (< 95% of leaching-adjusted need)."
            ),
        }
    if applied_mm < 0.98 * ir_with_leach_mm:
        return {
            "level": "Medium",
            "rule": (
                "Covers >= 85% of crop ETc need, but falls short of full FAO-29 "
                "leaching requirement (< 98% of leaching-adjusted need)."
            ),
        }
    return {
        "level": "Low",
        "rule": "Applied >= 98% of FAO-29 leaching-adjusted irrigation requirement.",
    }


def _score_strategy(
    applied_mm: float,
    ir_no_leach_mm: float,
    ir_with_leach_mm: float,
    salt_risk_level: str,
    max_water_mm: float,
    weights: Dict[str, float],
) -> float:
    """Compute 0-100 priority-weighted score from save_water, protect_yield, limit_salinity."""
    # 1. Save water score: 100 at 0 mm, lower as water approaches/exceeds max_water_mm
    denom_water = max(max_water_mm, ir_with_leach_mm, 1.0)
    save_score = max(0.0, min(100.0, 100.0 * (1.0 - (applied_mm / (denom_water * 1.25)))))

    # 2. Protect yield score: 100 when applied >= IR (no water stress); drops linearly below IR
    if ir_no_leach_mm <= 0.01:
        yield_score = 100.0
    elif applied_mm >= ir_no_leach_mm:
        yield_score = 100.0
    else:
        yield_score = max(0.0, 100.0 * (applied_mm / ir_no_leach_mm))

    # 3. Limit salinity score: based on salt risk level
    salinity_map = {"Low": 100.0, "Medium": 55.0, "High": 15.0}
    salinity_score = salinity_map.get(salt_risk_level, 50.0)

    total_w = weights["save_water"] + weights["protect_yield"] + weights["limit_salinity"]
    if total_w <= 0:
        w_save = w_yield = w_salt = 1.0 / 3.0
    else:
        w_save = weights["save_water"] / total_w
        w_yield = weights["protect_yield"] / total_w
        w_salt = weights["limit_salinity"] / total_w

    score = w_save * save_score + w_yield * yield_score + w_salt * salinity_score
    return round(score, 1)


def build_advice(
    records: List[Dict[str, Any]],
    lat: float,
    growth_stage: str,
    ecw_ds_m: float,
    current_practice_mm: float,
    efficiency: float,
    weights: Dict[str, float],
) -> Dict[str, Any]:
    """Process 30-day weather records and build daily recommendation + strategy comparison."""
    params = load_crop_params()
    stages = params["kc_by_stage"]
    stage_info = stages.get(growth_stage) or next(iter(stages.values()))
    kc = float(stage_info["value"])

    ece_threshold = float(params["salt_tolerance_ece_threshold"]["value"])
    eff_rain_factor = float(params["effective_rainfall"]["factor"]["value"])
    eff_rain_thresh = float(params["effective_rainfall"]["min_rain_threshold_mm"]["value"])
    lr_mult = float(params["leaching_requirement"]["ecw_multiplier_for_surface_drip"]["value"])
    lr_cap = float(params["leaching_requirement"]["max_lr_cap"]["value"])

    efficiency = max(0.30, min(1.0, float(efficiency)))

    # Compute ET0 for each day using pandas DataFrame
    df = pd.DataFrame(records)
    et0_vals = []
    methods = []
    for _, row in df.iterrows():
        et0_val, method = compute_daily_et0(
            date_str=str(row["date"]),
            lat_deg=lat,
            t_max=row.get("T2M_MAX"),
            t_min=row.get("T2M_MIN"),
            t_mean=row.get("T2M"),
            rh_mean=row.get("RH2M"),
            wind_2m_ms=row.get("WS2M"),
            rs_mj_m2_day=row.get("ALLSKY_SFC_SW_DWN"),
        )
        et0_vals.append(et0_val if et0_val is not None else 0.0)
        methods.append(method)

    df["ET0"] = et0_vals
    df["ET0_method"] = methods
    df["PRECTOTCORR"] = df["PRECTOTCORR"].fillna(0.0)

    # Latest available day drives today's recommendation
    latest = df.iloc[-1]
    latest_date = str(latest["date"])
    latest_et0 = float(latest["ET0"])
    latest_rain = float(latest["PRECTOTCORR"])
    latest_method = str(latest["ET0_method"])

    etc_mm = round(kc * latest_et0, 2)
    eff_rain_mm = round(
        compute_effective_rainfall(latest_rain, etc_mm, eff_rain_factor, eff_rain_thresh),
        2,
    )
    net_need_mm = max(0.0, etc_mm - eff_rain_mm)
    ir_no_leach_mm = round(net_need_mm / efficiency, 2)

    lr = compute_leaching_requirement(
        ecw_ds_m=ecw_ds_m,
        ece_threshold_ds_m=ece_threshold,
        multiplier=lr_mult,
        max_lr_cap=lr_cap,
    )
    ir_with_leach_mm = round(ir_no_leach_mm / (1.0 - lr), 2) if lr < 1.0 else ir_no_leach_mm

    # Recommend watering today?
    if ir_no_leach_mm <= 0.2:
        headline = f"Water today: NO, 0 mm (0 m³/ha)"
        reason = (
            f"Effective rainfall ({eff_rain_mm:.1f} mm) covers today's date palm "
            f"crop water need (ETc = {etc_mm:.1f} mm on {latest_date})."
        )
    else:
        rec_mm = ir_with_leach_mm if ecw_ds_m >= 2.0 else ir_no_leach_mm
        rec_m3 = round(rec_mm * 10.0, 1)
        if ecw_ds_m >= 2.0:
            reason = (
                f"Date palm ETc is {etc_mm:.1f} mm/day (ET0 {latest_et0:.1f} mm × Kc {kc:.2f}) "
                f"and ECw {ecw_ds_m:.1f} dS/m adds a {lr * 100:.0f}% FAO-29 leaching fraction."
            )
        else:
            reason = (
                f"Date palm ETc is {etc_mm:.1f} mm/day (ET0 {latest_et0:.1f} mm × Kc {kc:.2f}) "
                f"with {eff_rain_mm:.1f} mm effective rain at {efficiency * 100:.0f}% efficiency."
            )
        headline = f"Water today: YES, about {rec_mm:.1f} mm ({rec_m3:.0f} m³/ha)"

    # Compare 3 strategies
    max_water = max(current_practice_mm, ir_no_leach_mm, ir_with_leach_mm, 1.0)
    strategy_defs = [
        (
            "A. Current Practice",
            round(current_practice_mm, 2),
            "User-entered current irrigation depth.",
            [
                "Relies on your entered irrigation depth (mm/day) and water ECw.",
                "Cannot see actual palm canopy size, soil moisture sensors, or local soil texture.",
                "Over-irrigating wastes scarce groundwater; under-irrigating with saline water traps salt in the root zone.",
            ],
        ),
        (
            "B. Adjusted Schedule (No Extra Leaching)",
            ir_no_leach_mm,
            "Matches computed ETc minus effective rainfall, divided by system efficiency.",
            [
                f"Relies on NASA POWER 0.5°×0.625° weather ({latest_method}), unverified Kc={kc:.2f}, and {efficiency*100:.0f}% efficiency.",
                "Does not account for microclimate windbreaks, palm spacing, or soil infiltration rate.",
                "Saves water today, but omits extra leaching water—salts can build up over weeks if ECw is moderate/high.",
            ],
        ),
        (
            "C. Adjusted + Periodic Leaching",
            ir_with_leach_mm,
            f"Adjusted schedule plus {lr * 100:.1f}% FAO-29 leaching fraction (ECw={ecw_ds_m:.1f}, ECe={ece_threshold:.1f} dS/m).",
            [
                f"Relies on FAO-56 ET0, unverified Kc={kc:.2f}, and FAO-29 leaching formula (ECe threshold={ece_threshold:.1f} dS/m).",
                "Cannot verify subsurface drainage or actual root-zone ECe without soil/drainage measurements.",
                "Uses more water than Strategy B, so verify drainage before applying large leaching pulses.",
            ],
        ),
    ]

    strategies = []
    for name, mm_day, desc, gaps in strategy_defs:
        m3_ha_week = round(mm_day * 10.0 * 7.0, 1)
        risk = _assess_salt_risk(mm_day, ir_no_leach_mm, ir_with_leach_mm, ecw_ds_m)
        score = _score_strategy(
            applied_mm=mm_day,
            ir_no_leach_mm=ir_no_leach_mm,
            ir_with_leach_mm=ir_with_leach_mm,
            salt_risk_level=risk["level"],
            max_water_mm=max_water,
            weights=weights,
        )
        strategies.append(
            {
                "name": name,
                "description": desc,
                "mm_day": mm_day,
                "m3_ha_day": round(mm_day * 10.0, 1),
                "m3_ha_week": m3_ha_week,
                "salt_risk": risk["level"],
                "salt_rule": risk["rule"],
                "score": score,
                "gaps": gaps,
            }
        )

    # Bilingual copyable summary (template-based)
    rec_val = ir_with_leach_mm if ecw_ds_m >= 2.0 else ir_no_leach_mm
    rec_m3_val = round(rec_val * 10.0, 1)
    msg_en = (
        f"Dhafra Farm Water Advisor ({latest_date}): {headline}. "
        f"ET0={latest_et0:.1f} mm/day, Date Palm ETc={etc_mm:.1f} mm/day, "
        f"Water ECw={ecw_ds_m:.1f} dS/m (Leaching fraction={lr*100:.0f}%). "
        f"Advisory only — confirm with field observation and agronomist judgement."
    )
    msg_ar = (
        f"مستشار مياه مزرعة الظفرة ({latest_date}): "
        f"{'يُنصح بالري اليوم' if ir_no_leach_mm > 0.2 else 'لا حاجة للري اليوم'}: "
        f"حوالي {rec_val:.1f} ملم ({rec_m3_val:.0f} م³/هكتار). "
        f"التبخر المرجعي={latest_et0:.1f} ملم/يوم، احتياج النخيل={etc_mm:.1f} ملم/يوم، "
        f"ملوحة المياه={ecw_ds_m:.1f} ديسيسيمنز/م (نسبة الغسيل={lr*100:.0f}%). "
        f"تنبيه: هذه أداة دعم قرار فقط ولا تغني عن خبرة المزارع أو المهندس الزراعي. "
        f"[ملاحظة: النص العربي مولّد آلياً ويحتاج إلى مراجعة متحدث أصلي]"
    )

    chart_data = {
        "dates": df["date"].tolist(),
        "et0": [round(float(x), 2) for x in df["ET0"].tolist()],
        "rain": [round(float(x), 2) for x in df["PRECTOTCORR"].tolist()],
    }

    return {
        "headline": headline,
        "reason": reason,
        "latest_date": latest_date,
        "latest_et0": latest_et0,
        "et0_method": latest_method,
        "kc": kc,
        "stage_label": stage_info["label"],
        "etc_mm": etc_mm,
        "eff_rain_mm": eff_rain_mm,
        "ir_no_leach_mm": ir_no_leach_mm,
        "ir_with_leach_mm": ir_with_leach_mm,
        "leaching_fraction_pct": round(lr * 100.0, 1),
        "ece_threshold": ece_threshold,
        "strategies": strategies,
        "chart_data": chart_data,
        "message_en": msg_en,
        "message_ar": msg_ar,
        "crop_params": params,
    }
