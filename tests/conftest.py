"""Shared pytest fixtures: fresh temp DB, generated test-only admin creds, and live server."""

import secrets
import socket
import threading
import time

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
import pytest
import uvicorn

from app.main import create_app
from seed import seed_db


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def admin_creds() -> dict[str, str]:
    # Random per-test credentials so zero secrets ever live in source or git.
    return {
        "username": "test-admin",
        "password": f"TestPass-{secrets.token_urlsafe(12)}",
    }


@pytest.fixture
def test_paths(tmp_path):
    db_path = tmp_path / "test_marketplace.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir()
    seed_db(db_path)
    return db_path, uploads_dir


@pytest.fixture
def app_instance(test_paths, admin_creds):
    db_path, uploads_dir = test_paths
    return create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        debug=False,
        order_rate_limit=20,
    )


@pytest.fixture
def client(app_instance):
    return TestClient(app_instance)


@pytest.fixture
def logged_in_client(app_instance, admin_creds):
    c = TestClient(app_instance)
    res = c.post("/api/admin/login", json=admin_creds)
    assert res.status_code == 200
    return c


@pytest.fixture
def valid_png_bytes() -> bytes:
    # Minimal valid 1x1 PNG file signature + chunks.
    return (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )


@pytest.fixture
def live_server(tmp_path, admin_creds):
    """Run real uvicorn on a free localhost port with a fresh seeded SQLite DB."""
    db_path = tmp_path / "browser_marketplace.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir()
    seed_db(db_path)

    app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        debug=False,
        order_rate_limit=100,
    )
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    assert server.started, "Live test server failed to start."

    yield {
        "base_url": f"http://127.0.0.1:{port}",
        "db_path": db_path,
        "uploads_dir": uploads_dir,
        "admin": admin_creds,
    }

    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="session")
def browser_instance():
    """Launch system Microsoft Edge via Playwright once per test session."""
    pw = sync_playwright().start()
    browser = pw.chromium.launch(channel="msedge", headless=True)
    yield browser
    browser.close()
    pw.stop()


@pytest.fixture
def page(browser_instance):
    context = browser_instance.new_context(viewport={"width": 1280, "height": 800})
    pg = context.new_page()
    yield pg
    context.close()
