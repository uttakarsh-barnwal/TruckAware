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
