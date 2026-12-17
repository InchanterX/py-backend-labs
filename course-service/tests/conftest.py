import pytest
from fastapi.testclient import TestClient

from src.core.config import AuthSettings, Settings
from src.web.app import create_app
from src.web.lifespans import lifespan_app
from src.web.routers import ROUTERS


@pytest.fixture
def settings():
    return Settings(auth=AuthSettings(provider="mock", _env_file=None), _env_file=None)


@pytest.fixture
def app(settings):
    return create_app(settings, ROUTERS, lifespan=lifespan_app)


@pytest.fixture
def app_client(app):
    with TestClient(app) as client:
        yield client
