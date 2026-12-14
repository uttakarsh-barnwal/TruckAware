# TruckAware — Project Rules & Contract

## Overview

Weather-aware truck routing web application (React + Django). A driver enters an origin, destination, departure datetime, and load weight (lb). The app returns 3 route options, samples weather at checkpoints every 10, 25, or 50 miles using the truck's ETA at each checkpoint, classifies risk, recommends the best route, and displays a 0–48h weather heatmap along the corridor.

**Core principle:** Correctness and clarity matter more than extra features.

---

## Fixed Stack

### Backend
- **Runtime & Framework:** Python 3.12, Django 5, Django REST Framework
- **HTTP & Server:** `httpx`, `django-cors-headers`, `whitenoise`, `gunicorn`
- **Testing & Linting:** `pytest`, `pytest-django`, `respx`, `ruff`
- **Package Management:** Use `uv` for all Python tasks (`uv add`, `uv run`, `uv sync`). **Never** use `pip`, `venv`, or `poetry`.

### Frontend
- **Build & UI:** Vite + React + TypeScript (`strict` mode), Tailwind CSS
- **Data Fetching:** `@tanstack/react-query`
- **Mapping:** `react-map-gl` + `mapbox-gl`

### External APIs
- **Mapbox Directions:** 3 route options
- **Mapbox Geocoding v6:** Location search/autocomplete
- **Open-Meteo:** Hourly weather forecasts (no API key required)

---

## Backend Layout

Django app `trips`:
```text
trips/
├── services/
│   ├── geocoding.py
│   ├── routing.py
│   ├── sampling.py
│   ├── weather.py
│   ├── risk.py
│   ├── recommendation.py
│   └── corridor.py
├── views.py
├── serializers.py
└── tests/
```

- **Pure logic modules** (`risk`, `sampling`, `recommendation`) must have **no I/O** and be **fully unit-tested**.

---

## API Contract

### `GET /api/health/`
Health check endpoint.

### `GET /api/geocode/?q=`
Returns:
```json
[
  { "label": "string", "lat": 0.0, "lon": 0.0 }
]
```

### `POST /api/plan-trip/`
**Request:**
```json
{
  "origin": { "label": "string", "lat": 0.0, "lon": 0.0 },
  "destination": { "label": "string", "lat": 0.0, "lon": 0.0 },
  "departure_time": "ISO-8601 with offset",
  "load_weight_lb": 40000,
  "sample_interval_miles": 25
}
```
- `load_weight_lb`: integer ≥ 0
- `sample_interval_miles`: `10 | 25 | 50` (default `25`)

**Response:**
```json
{
  "plan_id": "string",
  "routes": [
    {
      "id": "string",
      "label": "string",
      "rank": 1,
      "is_recommended": true,
      "distance_miles": 0.0,
      "duration_minutes": 0.0,
      "arrival_time": "ISO-8601",
      "geometry": {
        "type": "LineString",
        "coordinates": [[0.0, 0.0]]
      },
      "summary": {
        "miles_by_level": {
          "low": 0.0,
          "moderate": 0.0,
          "high": 0.0,
          "severe": 0.0,
          "no_travel": 0.0
        },
        "avg_risk": 0.0,
        "max_risk": 0,
        "blocked": false
      },
      "checkpoints": [
        {
          "index": 0,
          "lat": 0.0,
          "lon": 0.0,
          "distance_miles": 0.0,
          "eta": "ISO-8601",
          "weather": {
            "wind_mph": 0.0,
            "rain_in_hr": 0.0,
            "snow_in_hr": 0.0,
            "forecast_hour_utc": "ISO-8601"
          },
          "risk_level": "low",
          "risk_score": 0,
          "reasons": ["string"]
        }
      ]
    }
  ],
  "recommendation": {
    "route_id": "string",
    "explanation": "string"
  },
  "warnings": ["string"]
}
```

### `GET /api/plans/<plan_id>/corridor/`
Returns:
```json
{
  "start_time": "ISO-8601",
  "hours": 49,
  "points": [
    {
      "lat": 0.0,
      "lon": 0.0,
      "risk": [0]
    }
  ]
}
```
- `risk`: array of 49 integers in `0–4`.

---

## Risk Scores

| Level | Score |
|---|---|
| `low` | `0` |
| `moderate` | `1` |
| `high` | `2` |
| `severe` | `3` |
| `no_travel` | `4` |

---

## Conventions

- **Code Quality:** Type hints everywhere, `ruff` clean, small functions, docstrings on all public functions.
- **Secrets & Config:** All secrets must come from environment variables, with `.env.example` kept in sync.
- **Caching:** Cache trip plans in Django's `DatabaseCache` (worker-safe). **Never** use `LocMemCache`.
- **External APIs & Fixtures:** Never invent API response shapes. Read the provider docs or hit the API once and save the real response as a test fixture.

---

## Non-Goals

Do not implement:
- Authentication or user accounts
- Saved trips
- Truck-specific routing restrictions (height/weight/hazmat road restrictions)
- Native mobile apps
