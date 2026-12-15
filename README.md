# TruckAware

Weather-aware truck routing web application (Django REST Framework + React + Mapbox GL + Open-Meteo).

**Live URL:** _Deploy via [render.yaml](render.yaml) (`truck-weather-web` + `truck-weather-api` + `truck-weather-cache`)_

## Architecture

```mermaid
flowchart LR
  UI["React + Mapbox GL (Vite)"] -->|"GET /api/geocode/"| API["Django + DRF (Gunicorn)"]
  UI -->|"POST /api/plan-trip/"| API
  UI -->|"GET /api/plans/<id>/corridor/"| API
  API -->|"Geocoding v6 & Directions"| Mapbox["Mapbox APIs"]
  API -->|"Batched Hourly Forecast"| OpenMeteo["Open-Meteo API"]
  API <-->|"24h geocode, 30m weather & plan"| Cache["RedisCache (or LocMemCache locally)"]
```

## Setup & Run

### Docker Compose (Recommended)

```bash
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
# Add your Mapbox tokens to backend/.env and frontend/.env
docker compose --env-file frontend/.env up --build
```

- Frontend: `http://localhost:5173`
- Backend health: `http://localhost:8000/api/health/`

### Backend (`backend/`)

```bash
cd backend
cp .env.example .env
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
```

Checks: `uv run ruff check` and `uv run pytest`.

### Frontend (`frontend/`)

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

Checks: `npx tsc --noEmit`, `npm run lint`, and `npm run build`.

## Risk Rules

Boundary convention: **lower bound inclusive, upper bound exclusive**, except `no_travel` precipitation (`> 1.00` in/hr rain, `> 3.0` in/hr snow; exact `1.00` and `3.0` are `severe`).

| Condition | `low` (0) | `moderate` (1) | `high` (2) | `severe` (3) | `no_travel` (4) |
|---|---|---|---|---|---|
| Wind (mph) | `< 25` | `25–34.9` | `35–44.9` | `45–54.9` | `≥ 55` |
| Rain + Showers (in/hr) | `< 0.10` | `0.10–0.24` | `0.25–0.49` | `0.50–1.00` | `> 1.00` |
| Snowfall (in/hr) | `< 0.5` | `0.5–0.99` | `1.0–1.99` | `2.0–3.0` | `> 3.0` |

**Load escalation rules** (only ever escalate, never reduce):
- Wind `≥ 55 mph` → `no_travel` for any load.
- Wind `45–54.9 mph` and `load_weight_lb > 30,000` → `no_travel`.
- Wind `35–44.9 mph` and `load_weight_lb > 40,000` → at least `severe`.

## Recommendation Order

Routes are ranked lexicographically (lower is better) after rounding miles to whole miles, `avg_risk` to 2 decimals, and duration to whole minutes:

1. `no_travel` miles (routes with any `no_travel` miles are marked `blocked: true` and rank strictly worse than `severe`-only routes)
2. `severe` miles
3. `high` miles
4. `avg_risk` (distance-weighted mean score)
5. `duration_minutes`

## 0–48h Corridor Heatmap

- Densifies each route at `10 mi` spacing with `±15 mi` perpendicular offsets, snaps to `0.1°` cells, and increases spacing if needed to cap at `150` unique cells.
- Classifies hourly risk for offsets `0..48` (`49` hours) and encodes flat properties `r0..r48` in a compact, gzipped GeoJSON payload.
- The `0–48h` slider updates `corridor-heatmap` and `corridor-circles` via `requestAnimationFrame`-throttled `map.setPaintProperty` calls without `setData` or React re-renders.

## Limitations

- **No truck-specific road restrictions:** Mapbox `driving` profile does not enforce bridge height, weight, or hazmat restrictions.
- **Snowfall unit:** Open-Meteo `snowfall` is snow depth accumulated per hour (inches/hr), not liquid water equivalent.
- **Free-flow ETAs:** Checkpoint ETAs use Mapbox route durations without live traffic incidents or Hours of Service rest breaks.
- **Forecast horizon:** Open-Meteo forecasts extend up to **16 days**; ETAs beyond the available series are clamped to the last forecast hour with a warning.

## Deploy to Render

1. Push the repository to GitHub and create a **New Blueprint Instance** in Render pointing at [render.yaml](render.yaml).
2. Render provisions three services:
   - `truck-weather-cache` (Key Value, free plan, `allkeys-lru`, internal only)
   - `truck-weather-api` (Python 3.12 web service running Gunicorn with `REDIS_URL` wired automatically)
   - `truck-weather-web` (Static site serving `frontend/dist` with `/* -> /index.html` rewrite)
3. Fill in the prompted `sync: false` environment variables:
   - `truck-weather-api`: `MAPBOX_TOKEN`, `ALLOWED_HOSTS` (e.g. `truck-weather-api.onrender.com`), `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` (e.g. `https://truck-weather-web.onrender.com`).
   - `truck-weather-web`: `VITE_API_BASE_URL` (e.g. `https://truck-weather-api.onrender.com`) and `VITE_MAPBOX_PUBLIC_TOKEN`.

## Environment Variables

| App | Variable | Purpose |
|---|---|---|
| Backend | `SECRET_KEY` | Django cryptographic secret key |
| Backend | `DEBUG` | Enable debug mode (`True`/`False`, defaults to `False`) |
| Backend | `ALLOWED_HOSTS` | Comma-separated allowed hostnames |
| Backend | `CORS_ALLOWED_ORIGINS` | Comma-separated frontend origins |
| Backend | `CSRF_TRUSTED_ORIGINS` | Comma-separated trusted HTTPS origins |
| Backend | `MAPBOX_TOKEN` | Mapbox token for Geocoding v6 & Directions |
| Backend | `REDIS_URL` | Redis connection URL (falls back to `LocMemCache` when unset) |
| Backend | `DATABASE_URL` | DB connection string (defaults to `sqlite:///db.sqlite3`) |
| Backend | `USE_MOCKS` | Set `1` to serve saved fixtures offline |
| Frontend | `VITE_API_BASE_URL` | Backend base URL (e.g. `https://truck-weather-api.onrender.com`) |
| Frontend | `VITE_MAPBOX_PUBLIC_TOKEN` | Mapbox public token for GL map rendering |
| Frontend | `VITE_MAPBOX_TOKEN` | Local dev alias for `VITE_MAPBOX_PUBLIC_TOKEN` |
