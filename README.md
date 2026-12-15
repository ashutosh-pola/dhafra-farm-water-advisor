# Dhafra Farm Water Advisor (MVP)

A lightweight, local decision-support web tool built for **Tatweer Hackathon — Track 1: Environment (Al Dhafra, UAE)**.

It helps date palm farmers and farm managers around Liwa answer a practical daily question:
> **How much should I irrigate today, and how does saving water today trade off against salt buildup in the root zone?**

## What It Does
- Fetches the last 30 available days of daily agro-meteorological data from the **NASA POWER Daily Point API** (`community=AG`) for any farm coordinate (default: Liwa area `23.145298, 53.798073`).
- Automatically falls back to bundled sample data (`data/sample_liwa.json`) if the API is unreachable or times out, with a clear UI banner.
- Computes daily reference evapotranspiration ($ET_0$) using **FAO-56 Penman-Monteith** (with a **Hargreaves-Samani** fallback if humidity, wind, or solar radiation is missing).
- Computes date palm crop water need ($ET_c = K_c \times ET_0$), effective rainfall, irrigation requirement, and **FAO-29** leaching requirement ($LR$).
- Compares three strategies—**(A) Current practice**, **(B) Adjusted schedule**, and **(C) Adjusted + periodic leaching**—showing water use (`mm/day` and `m³/ha/week`), salt-buildup risk (`Low`/`Medium`/`High` + rule), priority-weighted score, and an **Evidence, gaps & risks** box for each.
- Generates a copyable plain-language summary in **English** and **Arabic** (marked as needing native-speaker review).
- Includes a `/feedback` page that appends real tester submissions to `feedback.jsonl`.

## How to Run
Requires Python 3.11+ (also compatible with Python 3.9+).

```bash
pip install -r requirements.txt
python app.py
```

Then open `localhost:5000` in your browser.

To run tests:
```bash
pytest
```

## Data Sources
- **NASA POWER Daily Point API (`AG` community)**: `power.larc.nasa.gov/api/temporal/daily/point`
  - Parameters: `T2M`, `T2M_MAX`, `T2M_MIN`, `RH2M`, `WS2M`, `ALLSKY_SFC_SW_DWN`, `PRECTOTCORR`
  - Spatial resolution: `0.5° × 0.625°` (MERRA-2 reanalysis grid; ~55 km × 65 km)
  - Missing sentinel `-999` is converted to `None`.
- **Agronomic Constants (`config/crop_params.json`)**:
  - All constants (`Kc` by date palm growth stage, `ECe` salt tolerance threshold, irrigation efficiency, effective rainfall factors, and FAO-29 leaching formula parameters) are stored in `config/crop_params.json` with `verified: false` and `todo` notes until verified against **FAO-56**, **FAO-29**, and **FAO-66**.

## Assumptions & Known Limitations
- **Scope**: Date palms only, one point coordinate at a time, no database, no user accounts.
- **Coarse weather grid**: NASA POWER `0.5° × 0.625°` grid cells average across ~55 km × 65 km and miss farm-level microclimates (windbreaks, oasis humidity).
- **No soil or sensor inputs**: The model does not know soil texture, infiltration rate, subsurface drainage, actual root-zone salinity ($EC_e$), palm age, or planting density.
- **Simple effective rainfall**: Assumes rainfall $\le 2.0\text{ mm/day}$ is lost to evaporation/interception, and $80\%$ of rainfall above $2.0\text{ mm/day}$ is effective (capped at $ET_c$).
- **Decision support only**: Outputs are advisory estimates and do not replace farmer observation or agronomist judgement.

## AI Generation & Review Disclosure
Parts of this codebase were generated with AI (**Google Antigravity**) and reviewed by the author.

## License
MIT License — see `LICENSE`.
