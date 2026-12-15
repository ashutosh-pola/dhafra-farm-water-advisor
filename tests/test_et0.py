"""
Unit tests for FAO-56 ET0 calculations and missing-value handling.

Worked example source:
    Allen, R.G., Pereira, L.S., Raes, D., Smith, M. (1998).
    Crop evapotranspiration - Guidelines for computing crop water requirements.
    FAO Irrigation and Drainage Paper No. 56, Chapter 4, Example 18:
    "Determination of ETo with daily data" (Uccle / Brussels, Belgium, 6 July).
    Published FAO-56 result: ETo = 3.9 mm/day (3.88 mm/day unrounded).
"""

from services.advisor import compute_leaching_requirement
from services.et0 import (
    calculate_et0_penman_monteith,
    compute_daily_et0,
    sw_wm2_to_mj_m2_day,
)
from services.nasa_power import _clean_value


def test_fao56_example_18_uccle_daily_et0():
    """Verify Penman-Monteith daily ET0 against FAO-56 Chapter 4, Example 18."""
    # Uccle (Brussels), 50°48'N (50.8°), elevation 100 m, 6 July (DOY = 187)
    # Tmax = 21.5 °C, Tmin = 12.3 °C, RHmax = 84%, RHmin = 63%
    # Wind = 10 km/h (2.7778 m/s) at 10 m height; Rs = 22.07 MJ/m2/day
    et0 = calculate_et0_penman_monteith(
        t_max=21.5,
        t_min=12.3,
        lat_deg=50.8,
        day_of_year=187,
        rs_mj_m2_day=22.07,
        wind_2m_ms=10.0 / 3.6,
        rh_max=84.0,
        rh_min=63.0,
        elevation_m=100.0,
        wind_height_m=10.0,
    )
    assert abs(et0 - 3.88) < 0.05


def test_missing_value_sentinel_cleaning():
    """NASA POWER -999 missing sentinel must become None."""
    assert _clean_value(-999) is None
    assert _clean_value(-999.0) is None
    assert _clean_value("-999") is None
    assert _clean_value(None) is None
    assert _clean_value(24.5) == 24.5


def test_hargreaves_fallback_when_rh_wind_or_solar_missing():
    """Missing RH, wind, or solar radiation triggers Hargreaves fallback."""
    et0, method = compute_daily_et0(
        date_str="2026-07-06",
        lat_deg=23.145298,
        t_max=44.0,
        t_min=29.0,
        t_mean=36.5,
        rh_mean=None,
        wind_2m_ms=3.2,
        rs_mj_m2_day=24.0,
    )
    assert et0 is not None and et0 > 0
    assert "Hargreaves fallback" in method


def test_unavailable_when_temperature_missing():
    """Missing Tmax or Tmin returns (None, 'unavailable')."""
    et0, method = compute_daily_et0(
        date_str="2026-07-06",
        lat_deg=23.145298,
        t_max=None,
        t_min=29.0,
    )
    assert et0 is None
    assert method == "unavailable"


def test_sw_wm2_to_mj_m2_day():
    assert abs(sw_wm2_to_mj_m2_day(250.0) - 21.6) < 1e-6


def test_fao29_leaching_requirement():
    # ECw = 3.5 dS/m, ECe = 4.0 dS/m -> LR = 3.5 / (5*4.0 - 3.5) = 3.5 / 16.5 ≈ 0.2121
    lr = compute_leaching_requirement(ecw_ds_m=3.5, ece_threshold_ds_m=4.0)
    assert abs(lr - (3.5 / 16.5)) < 1e-4
