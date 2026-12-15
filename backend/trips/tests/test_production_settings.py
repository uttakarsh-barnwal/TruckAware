"""Tests for production settings, DEBUG=False boot, and RedisCache configuration."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import caches
from django.test import override_settings

BACKEND_DIR = Path(__file__).resolve().parents[2]


def test_app_boots_with_debug_false_and_fake_redis_url() -> None:
    """App boots cleanly with DEBUG=False and REDIS_URL configuring RedisCache."""
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "SECRET_KEY": "prod-test-secret-key",
        "DEBUG": "False",
        "ALLOWED_HOSTS": "truck-weather-api.onrender.com",
        "CORS_ALLOWED_ORIGINS": "https://truck-weather-web.onrender.com",
        "CSRF_TRUSTED_ORIGINS": "https://truck-weather-web.onrender.com",
        "REDIS_URL": "redis://localhost:6399/0",
    }
    script = """
import django
from django.conf import settings
from django.test import Client

django.setup()
assert settings.DEBUG is False
assert settings.CACHES["default"]["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
assert settings.CACHES["default"]["LOCATION"] == "redis://localhost:6399/0"
assert settings.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
assert settings.CSRF_TRUSTED_ORIGINS == ["https://truck-weather-web.onrender.com"]

client = Client()
resp = client.get("/api/health/", HTTP_HOST="truck-weather-api.onrender.com")
assert resp.status_code == 200
assert resp.json() == {"status": "ok"}
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"stderr:\n{result.stderr}\nstdout:\n{result.stdout}"


def test_redis_cache_backend_with_mock_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """RedisCache reads and writes through a mocked Redis client when DEBUG=False."""
    store: dict[bytes, bytes] = {}

    class FakeRedisClient:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def get(self, key: bytes) -> bytes | None:
            return store.get(key)

        def set(self, key: bytes, value: bytes, ex: int | None = None) -> bool:
            store[key] = value
            return True

        def delete(self, *keys: bytes) -> int:
            removed = 0
            for key in keys:
                if key in store:
                    del store[key]
                    removed += 1
            return removed

    import redis

    monkeypatch.setattr(redis, "Redis", FakeRedisClient)

    with override_settings(
        DEBUG=False,
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.redis.RedisCache",
                "LOCATION": "redis://localhost:6399/0",
            }
        },
    ):
        redis_cache = caches["default"]
        redis_cache.set("probe", {"ok": True}, timeout=60)
        assert redis_cache.get("probe") == {"ok": True}
