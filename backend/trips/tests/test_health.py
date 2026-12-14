"""Tests for the health check endpoint."""

from django.test import Client


def test_health_endpoint_returns_ok(client: Client) -> None:
    """GET /api/health/ returns HTTP 200 and status ok."""
    response = client.get("/api/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
