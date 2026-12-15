"""
Reference Evapotranspiration (ET0) calculations following FAO-56.

Implements:
1. FAO-56 Penman-Monteith daily equation (Allen et al., 1998, FAO Irrigation
   and Drainage Paper No. 56, Chapter 3 & Chapter 4).
2. Hargreaves-Samani (1985) fallback (FAO-56 Eq. 52) when humidity, wind,
   or solar radiation inputs are missing.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Optional, Tuple


G_SC = 0.0820  # Solar constant [MJ m-2 min-1], FAO-56 Eq. 21
SIGMA = 4.903e-9  # Stefan-Boltzmann constant [MJ K-4 m-2 day-1], FAO-56 Eq. 39
ALBEDO = 0.23  # Hypothetical grass reference albedo, FAO-56 Eq. 38


def sw_wm2_to_mj_m2_day(sw_wm2: float) -> float:
    """Convert shortwave radiation from W/m2 (24h mean) to MJ/m2/day.

    Note: NASA POWER daily AG API returns ALLSKY_SFC_SW_DWN directly in
    MJ/m2/day, so this helper is only needed if W/m2 inputs are supplied.
    """
    return sw_wm2 * 0.0864


def saturation_vapour_pressure(temp_c: float) -> float:
    """Saturation vapour pressure e°(T) [kPa] — FAO-56 Eq. 11."""
    return 0.6108 * math.exp((17.27 * temp_c) / (temp_c + 237.3))


def slope_vapour_pressure_curve(temp_mean_c: float) -> float:
    """Slope of saturation vapour pressure curve Δ [kPa °C-1] — FAO-56 Eq. 13."""
    e_sat = saturation_vapour_pressure(temp_mean_c)
    return (4098.0 * e_sat) / ((temp_mean_c + 237.3) ** 2)


def atmospheric_pressure(elevation_m: float) -> float:
    """Atmospheric pressure P [kPa] from elevation z [m] — FAO-56 Eq. 7."""
    return 101.3 * (((293.0 - 0.0065 * elevation_m) / 293.0) ** 5.26)


def psychrometric_constant(elevation_m: float) -> float:
    """Psychrometric constant γ [kPa °C-1] — FAO-56 Eq. 8."""
    pressure_kpa = atmospheric_pressure(elevation_m)
    return 0.000665 * pressure_kpa


def wind_speed_at_2m(wind_speed_ms: float, height_m: float = 2.0) -> float:
    """Adjust wind speed measured at height z [m] to 2 m — FAO-56 Eq. 47."""
    if abs(height_m - 2.0) < 1e-6:
        return wind_speed_ms
    return wind_speed_ms * (4.87 / math.log(67.8 * height_m - 5.42))


def extraterrestrial_radiation(lat_deg: float, day_of_year: int) -> float:
    """Daily extraterrestrial radiation Ra [MJ m-2 day-1] — FAO-56 Eqs. 21-25."""
    phi = math.radians(lat_deg)  # FAO-56 Eq. 22
    dr = 1.0 + 0.033 * math.cos((2.0 * math.pi / 365.0) * day_of_year)  # Eq. 23
    delta = 0.409 * math.sin((2.0 * math.pi / 365.0) * day_of_year - 1.39)  # Eq. 24

    cos_ws = -math.tan(phi) * math.tan(delta)
    cos_ws = max(-1.0, min(1.0, cos_ws))
    omega_s = math.acos(cos_ws)  # Eq. 25

    ra = (
        (24.0 * 60.0 / math.pi)
        * G_SC
        * dr
        * (
            omega_s * math.sin(phi) * math.sin(delta)
            + math.cos(phi) * math.cos(delta) * math.sin(omega_s)
        )
    )  # Eq. 21
    return max(0.0, ra)


def daylight_hours(lat_deg: float, day_of_year: int) -> float:
    """Maximum possible daylight hours N [h] — FAO-56 Eq. 34."""
    phi = math.radians(lat_deg)
    delta = 0.409 * math.sin((2.0 * math.pi / 365.0) * day_of_year - 1.39)
    cos_ws = max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta)))
    omega_s = math.acos(cos_ws)
    return (24.0 / math.pi) * omega_s


def calculate_et0_penman_monteith(
    t_max: float,
    t_min: float,
    lat_deg: float,
    day_of_year: int,
    rs_mj_m2_day: float,
    wind_2m_ms: float,
    rh_mean: Optional[float] = None,
    rh_max: Optional[float] = None,
    rh_min: Optional[float] = None,
    t_mean: Optional[float] = None,
    elevation_m: float = 120.0,
    wind_height_m: float = 2.0,
) -> float:
    """Compute daily reference evapotranspiration ET0 [mm/day] via FAO-56 Penman-Monteith.

    Parameters follow FAO-56 Chapter 3 & 4 equations (cited inline).
    """
    # Mean temperature — FAO-56 Eq. 9
    t_avg = t_mean if t_mean is not None else (t_max + t_min) / 2.0

    # Saturation vapour pressure — FAO-56 Eqs. 11 & 12
    es_tmax = saturation_vapour_pressure(t_max)
    es_tmin = saturation_vapour_pressure(t_min)
    es = (es_tmax + es_tmin) / 2.0

    # Actual vapour pressure ea [kPa]
    if rh_max is not None and rh_min is not None:
        # FAO-56 Eq. 17
        ea = (es_tmin * (rh_max / 100.0) + es_tmax * (rh_min / 100.0)) / 2.0
    elif rh_mean is not None:
        # FAO-56 Eq. 19 (used for NASA POWER RH2M)
        ea = (rh_mean / 100.0) * es
    else:
        raise ValueError("Either rh_mean or both rh_max and rh_min must be provided.")

    # Slope of vapour pressure curve & psychrometric constant — Eqs. 13 & 8
    delta_vp = slope_vapour_pressure_curve(t_avg)
    gamma = psychrometric_constant(elevation_m)

    # Wind speed at 2 m — FAO-56 Eq. 47 (WS2M from NASA POWER is already at 2 m)
    u2 = max(0.0, wind_speed_at_2m(wind_2m_ms, wind_height_m))

    # Extraterrestrial & clear-sky radiation — FAO-56 Eqs. 21 & 37
    ra = extraterrestrial_radiation(lat_deg, day_of_year)
    rso = max(0.01, (0.75 + 2e-5 * elevation_m) * ra)

    # Net shortwave radiation — FAO-56 Eq. 38
    rns = (1.0 - ALBEDO) * rs_mj_m2_day

    # Net longwave radiation — FAO-56 Eq. 39
    rs_rso_ratio = min(1.0, max(0.0, rs_mj_m2_day / rso))
    t_max_k4 = (t_max + 273.16) ** 4
    t_min_k4 = (t_min + 273.16) ** 4
    rnl = (
        SIGMA
        * ((t_max_k4 + t_min_k4) / 2.0)
        * (0.34 - 0.14 * math.sqrt(max(0.0, ea)))
        * (1.35 * rs_rso_ratio - 0.35)
    )

    # Net radiation — FAO-56 Eq. 40; Soil heat flux G = 0 for daily steps — Eq. 42
    rn = rns - rnl
    g_flux = 0.0

    # FAO-56 Penman-Monteith — Eq. 6
    numerator = 0.408 * delta_vp * (rn - g_flux) + gamma * (900.0 / (t_avg + 273.0)) * u2 * (es - ea)
    denominator = delta_vp + gamma * (1.0 + 0.34 * u2)
    et0 = numerator / denominator
    return max(0.0, et0)


def calculate_et0_hargreaves(
    t_max: float,
    t_min: float,
    lat_deg: float,
    day_of_year: int,
    t_mean: Optional[float] = None,
) -> float:
    """Hargreaves-Samani (1985) ET0 fallback [mm/day] — FAO-56 Eq. 52.

    Used when humidity (RH2M), wind (WS2M), or solar radiation (ALLSKY_SFC_SW_DWN)
    is missing.
    """
    t_avg = t_mean if t_mean is not None else (t_max + t_min) / 2.0
    temp_range = max(0.0, t_max - t_min)
    ra = extraterrestrial_radiation(lat_deg, day_of_year)
    # 0.408 converts MJ m-2 day-1 to equivalent evaporation in mm/day
    et0 = 0.0023 * (t_avg + 17.8) * math.sqrt(temp_range) * (0.408 * ra)
    return max(0.0, et0)


def compute_daily_et0(
    date_str: str,
    lat_deg: float,
    t_max: Optional[float],
    t_min: Optional[float],
    t_mean: Optional[float] = None,
    rh_mean: Optional[float] = None,
    wind_2m_ms: Optional[float] = None,
    rs_mj_m2_day: Optional[float] = None,
    elevation_m: float = 120.0,
) -> Tuple[Optional[float], str]:
    """Compute daily ET0 with automatic Hargreaves fallback if non-T inputs are missing.

    Returns (et0_mm_day, method_label). Returns (None, "unavailable") if Tmax or
    Tmin is missing.
    """
    if t_max is None or t_min is None:
        return None, "unavailable"

    doy = date.fromisoformat(date_str).timetuple().tm_yday

    if rh_mean is not None and wind_2m_ms is not None and rs_mj_m2_day is not None:
        et0 = calculate_et0_penman_monteith(
            t_max=t_max,
            t_min=t_min,
            t_mean=t_mean,
            lat_deg=lat_deg,
            day_of_year=doy,
            rs_mj_m2_day=rs_mj_m2_day,
            wind_2m_ms=wind_2m_ms,
            rh_mean=rh_mean,
            elevation_m=elevation_m,
        )
        return round(et0, 2), "FAO-56 Penman-Monteith"

    et0 = calculate_et0_hargreaves(
        t_max=t_max,
        t_min=t_min,
        t_mean=t_mean,
        lat_deg=lat_deg,
        day_of_year=doy,
    )
    return round(et0, 2), "Hargreaves fallback (missing RH/wind/solar)"
