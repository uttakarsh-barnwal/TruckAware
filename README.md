# TruckAware

Weather-aware truck routing web application (Django + React).

## Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Node.js 20+ and npm

## Backend Setup

```bash
cd backend
cp .env.example .env
uv sync
uv run python manage.py migrate
uv run python manage.py createcachetable
uv run python manage.py runserver
```

The API will be available at `http://localhost:8000/api/health/`.

### Backend Checks

```bash
cd backend
uv run pytest
uv run ruff check
```

## Frontend Setup

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

The frontend will be available at `http://localhost:5173`.

### Frontend Build

```bash
cd frontend
npm run build
```

## Weather Data Notes

- Hourly weather forecasts come from [Open-Meteo](https://open-meteo.com/) (`/v1/forecast`) in UTC using `wind_speed_unit=mph` and `precipitation_unit=inch`.
- **Snowfall:** Open-Meteo reports `snowfall` as snow depth accumulated per hour (inches/hr), which is used directly for hourly snow risk classification.

