"""The API pool can be told to hold no connections while idle, so Railway Serverless can put the API to sleep
(`API_DB_POOL_MIN_SIZE`, `API_DB_MAX_IDLE_SECONDS`). Unset, the pool is as before."""

from __future__ import annotations

import pytest

from app.core.config import ConfigError, database_settings
from app.main import api_database

URL = "postgresql://app_api:local@127.0.0.1:1/postgres"


def test_unset_the_pool_is_as_before() -> None:
    settings = database_settings({"DATABASE_URL": URL})

    assert settings.api_pool_min is None
    assert settings.api_max_idle_seconds is None
    pool = api_database(settings)._pool
    assert pool.min_size == 4
    assert pool.max_idle == 600


def test_an_idle_api_can_be_set_to_keep_no_connection() -> None:
    settings = database_settings({"DATABASE_URL": URL, "API_DB_POOL_MIN_SIZE": "0", "API_DB_MAX_IDLE_SECONDS": "60"})

    pool = api_database(settings)._pool
    assert pool.min_size == 0
    assert pool.max_idle == 60


def test_a_minimum_over_the_maximum_is_the_maximum() -> None:
    settings = database_settings({"DATABASE_URL": URL, "API_DB_POOL_MAX": "3", "API_DB_POOL_MIN_SIZE": "9"})

    assert api_database(settings)._pool.min_size == 3


@pytest.mark.parametrize(
    ("name", "value"),
    [("API_DB_POOL_MIN_SIZE", "-1"), ("API_DB_POOL_MIN_SIZE", "none"), ("API_DB_MAX_IDLE_SECONDS", "0")],
)
def test_a_bad_value_stops_start_up(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        database_settings({"DATABASE_URL": URL, name: value})
