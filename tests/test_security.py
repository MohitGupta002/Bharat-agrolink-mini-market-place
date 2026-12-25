"""OWASP Top 10:2025 security tests (S1-S10) run against fresh temporary databases."""

import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from app.auth import SESSION_COOKIE_NAME, hash_session_token
from app.db import open_db
from app.main import create_app
from app.security import audit_logger

ROOT_DIR = Path(__file__).resolve().parent.parent

ADMIN_ROUTES = [
    ("GET", "/api/admin/me"),
    ("GET", "/api/admin/dashboard"),
    ("GET", "/api/admin/products"),
    ("POST", "/api/admin/products"),
    ("PUT", "/api/admin/products/1"),
    ("DELETE", "/api/admin/products/1"),
    ("GET", "/api/admin/sellers"),
    ("POST", "/api/admin/sellers"),
    ("PUT", "/api/admin/sellers/1"),
    ("DELETE", "/api/admin/sellers/1"),
    ("GET", "/api/admin/orders"),
    ("GET", "/api/admin/orders/1"),
    ("POST", "/api/admin/logout"),
]


def test_s1_access_control_origin_and_no_public_orders(client, logged_in_client):
    # Every admin endpoint rejects unauthenticated requests with 401.
    for method, path in ADMIN_ROUTES:
        res = client.request(method, path)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"

        forged = client.request(
            method, path, cookies={SESSION_COOKIE_NAME: "forged-token-123"}
        )
        assert forged.status_code == 401, f"Forged {method} {path} returned {forged.status_code}"

    # Wrong Origin write rejected with 403.
    bad_origin = logged_in_client.post(
        "/api/admin/sellers",
        json={"name": "Evil Seller"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403

    null_origin = logged_in_client.post(
        "/api/orders",
        json={"items": [{"productId": 1, "quantity": 1}]},
        headers={"Origin": "null"},
    )
    assert null_origin.status_code == 403

    # No public endpoint to list or read orders.
    assert client.get("/api/orders").status_code == 405
    assert client.get("/api/orders/1").status_code == 404


def test_s2_headers_docs_exposure_and_password_enforcement(test_paths, admin_creds):
    db_path, uploads_dir = test_paths

    # Refuse to start without an admin password of at least 12 characters.
    with pytest.raises(RuntimeError, match="12"):
        create_app(db_path=db_path, uploads_dir=uploads_dir, admin_password="short")
    with pytest.raises(RuntimeError, match="12"):
        create_app(db_path=db_path, uploads_dir=uploads_dir, admin_password="")

    prod_app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        debug=False,
    )
    prod_client = TestClient(prod_app)

    home = prod_client.get("/")
    assert home.status_code == 200
    csp = home.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert home.headers.get("x-content-type-options") == "nosniff"
    assert home.headers.get("x-frame-options") == "DENY"
    assert home.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

    # Docs disabled in non-debug mode; sensitive files never served.
    for path in ["/docs", "/redoc", "/openapi.json", "/.env", "/marketplace.db", "/app/main.py"]:
        assert prod_client.get(path).status_code == 404, f"{path} should be 404"

    # Docs enabled only when DEBUG=1.
    debug_app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        debug=True,
    )
    assert TestClient(debug_app).get("/docs").status_code == 200


def test_s3_pinned_requirements_and_no_cdn_scripts():
    req_lines = [
        line.strip()
        for line in (ROOT_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert req_lines
    for line in req_lines:
        assert "==" in line, f"Unpinned dependency: {line}"

    for html_name in ["index.html", "admin.html"]:
        html = (ROOT_DIR / "static" / html_name).read_text(encoding="utf-8")
        assert not re.search(r'<script[^>]+src=["\']https?://', html, re.I)
        assert not re.search(r'<link[^>]+href=["\']https?://', html, re.I)


def test_s4_crypto_cookie_flags_and_hashed_sessions(test_paths, admin_creds):
    db_path, uploads_dir = test_paths
    app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
    )
    c = TestClient(app)
    res = c.post("/api/admin/login", json=admin_creds)
    assert res.status_code == 200
    set_cookie = res.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie

    # Raw token is never stored in SQLite; only its SHA-256 digest is.
    raw_token = c.cookies.get(SESSION_COOKIE_NAME)
    with open_db(db_path) as conn:
        rows = [r[0] for r in conn.execute("SELECT token_hash FROM sessions").fetchall()]
    assert raw_token not in rows
    assert hash_session_token(raw_token) in rows

    # Over HTTPS, cookie carries Secure flag.
    https_client = TestClient(app, base_url="https://testserver")
    https_res = https_client.post("/api/admin/login", json=admin_creds)
    assert "secure" in https_res.headers.get("set-cookie", "").lower()


def test_s5_sql_injection_payloads_do_nothing(client, logged_in_client):
    payloads = ["' OR '1'='1", "'; DROP TABLE products; --", '" UNION SELECT 1,2,3 --']
    for sqli in payloads:
        assert client.get("/api/products", params={"category": sqli}).json() == []
        assert logged_in_client.get("/api/admin/products", params={"search": sqli}).json() == []
        bad_login = client.post("/api/admin/login", json={"username": sqli, "password": sqli})
        assert bad_login.status_code in (401, 429)

    # Products table remains completely intact.
    assert len(client.get("/api/products").json()) == 3


def test_s6_rate_limit_max_lines_and_concurrent_last_item(test_paths, admin_creds):
    db_path, uploads_dir = test_paths

    # Max 50 lines per order (checked on separate limiter budget so rate test stays independent).
    lines_app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        order_rate_limit=10,
    )
    too_many_lines = [{"productId": 1, "quantity": 1} for _ in range(51)]
    assert TestClient(lines_app).post("/api/orders", json={"items": too_many_lines}).status_code == 400

    # Rate limit triggers 429 after 2 requests.
    app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        order_rate_limit=2,
    )
    c = TestClient(app)
    assert c.post("/api/orders", json={"items": [{"productId": 1, "quantity": 1}]}).status_code == 201
    assert c.post("/api/orders", json={"items": [{"productId": 1, "quantity": 1}]}).status_code == 201
    assert c.post("/api/orders", json={"items": [{"productId": 1, "quantity": 1}]}).status_code == 429

    # Two concurrent orders for the last item (stock = 1): exactly ONE succeeds.
    with open_db(db_path) as conn:
        conn.execute("UPDATE products SET stock = 1 WHERE id = 2")

    conc_app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
        order_rate_limit=50,
    )

    def place_one(_):
        local_client = TestClient(conc_app)
        return local_client.post("/api/orders", json={"items": [{"productId": 2, "quantity": 1}]}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(place_one, [1, 2]))

    assert statuses == [201, 400]
    with open_db(db_path) as conn:
        remaining = conn.execute("SELECT stock FROM products WHERE id = 2").fetchone()["stock"]
    assert remaining == 0


def test_s7_lockout_identical_error_rotation_logout_and_idle_expiry(test_paths, admin_creds):
    db_path, uploads_dir = test_paths
    app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
    )
    c = TestClient(app)

    wrong_user = c.post("/api/admin/login", json={"username": "nobody", "password": "wrong"})
    wrong_pass = c.post(
        "/api/admin/login", json={"username": admin_creds["username"], "password": "wrong"}
    )
    assert wrong_user.status_code == wrong_pass.status_code == 401
    assert wrong_user.json()["detail"] == wrong_pass.json()["detail"]

    # 3 more failures hit 5 total -> locked out (429).
    for _ in range(3):
        last = c.post("/api/admin/login", json={"username": "nobody", "password": "wrong"})
    assert last.status_code == 429

    # Even right password is blocked during lockout.
    blocked = c.post("/api/admin/login", json=admin_creds)
    assert blocked.status_code == 429

    # Fresh DB for rotation, logout, and idle expiry checks.
    with open_db(db_path) as conn:
        conn.execute("DELETE FROM login_attempts")

    first = c.post("/api/admin/login", json=admin_creds)
    assert first.status_code == 200
    tok1 = c.cookies.get(SESSION_COOKIE_NAME)

    # Re-login issues a brand new token and kills tok1 on server.
    second = c.post("/api/admin/login", json=admin_creds)
    assert second.status_code == 200
    tok2 = c.cookies.get(SESSION_COOKIE_NAME)
    assert tok1 != tok2
    assert TestClient(app, cookies={SESSION_COOKIE_NAME: tok1}).get("/api/admin/me").status_code == 401

    # Idle expiry (31 minutes old) kills the session.
    stale_iso = (datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat()
    with open_db(db_path) as conn:
        conn.execute("UPDATE sessions SET last_seen_at = ?", (stale_iso,))
    assert c.get("/api/admin/me").status_code == 401

    # Logout kills active session on server.
    c.post("/api/admin/login", json=admin_creds)
    tok3 = c.cookies.get(SESSION_COOKIE_NAME)
    assert c.post("/api/admin/logout").status_code == 200
    assert TestClient(app, cookies={SESSION_COOKIE_NAME: tok3}).get("/api/admin/me").status_code == 401


def test_s8_integrity_unknown_fields_and_no_eval_or_pickle(logged_in_client):
    assert logged_in_client.post(
        "/api/orders/calculate", json={"items": [], "extra": 1}
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/sellers", json={"name": "Seller Z", "role": "admin"}
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/products",
        data={
            "name": "Test",
            "category": "Seeds",
            "sellerId": "1",
            "price": "100",
            "stock": "1",
            "isAdmin": "1",
        },
    ).status_code == 400
    assert logged_in_client.get("/api/uploads/..%2F..%2Fmain.py").status_code == 404

    # Static AST check: no eval, exec, or pickle imports/calls in app/ or seed.py.
    targets = list((ROOT_DIR / "app").glob("*.py")) + [ROOT_DIR / "seed.py"]
    for file_path in targets:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "pickle", f"pickle imported in {file_path}"
            if isinstance(node, ast.ImportFrom):
                assert node.module != "pickle", f"pickle imported in {file_path}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"eval", "exec"}, f"{node.func.id} in {file_path}"


def test_s9_audit_logging_never_leaks_passwords_or_tokens(client, admin_creds, caplog):
    caplog.set_level(logging.INFO, logger=audit_logger.name)
    secret_pw = admin_creds["password"]

    assert client.get("/api/admin/dashboard").status_code == 401
    for _ in range(5):
        client.post("/api/admin/login", json={"username": admin_creds["username"], "password": f"{secret_pw}-bad"})

    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "Denied unauthenticated admin access" in logs
    assert "Failed admin login attempt" in logs
    assert "locked out" in logs.lower()
    assert any(r.levelno >= logging.WARNING for r in caplog.records)
    assert secret_pw not in logs


def test_s10_bad_json_oversized_body_and_generic_500_rollback(test_paths, admin_creds, monkeypatch):
    db_path, uploads_dir = test_paths
    app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
    )
    c = TestClient(app, raise_server_exceptions=False)

    # Malformed JSON -> 400
    bad = c.post(
        "/api/orders/calculate",
        content="{bad json",
        headers={"Content-Type": "application/json"},
    )
    assert bad.status_code == 400

    # Body over 2 MB -> 413
    oversized = b'{"items": "' + (b"x" * (2 * 1024 * 1024 + 10)) + b'"}'
    big_res = c.post(
        "/api/orders/calculate",
        content=oversized,
        headers={"Content-Type": "application/json"},
    )
    assert big_res.status_code == 413

    # Forced database error inside order calculation -> generic 500 without stack trace.
    def boom(*_args, **_kwargs):
        raise RuntimeError("SECRET_DB_INTERNAL_PATH_C:\\secret.db")

    monkeypatch.setattr("app.main.fetch_active_products_by_ids", boom)
    err = c.post("/api/orders", json={"items": [{"productId": 1, "quantity": 1}]})
    assert err.status_code == 500
    assert err.json() == {"detail": "Internal server error."}
    assert "Traceback" not in err.text
    assert "SECRET_DB_INTERNAL_PATH" not in err.text

    with open_db(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert conn.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0] == 10


def test_unconfigured_admin_fails_closed_and_proxy_https_origin(tmp_path, admin_creds):
    unconfigured = create_app(
        db_path=tmp_path / "unconfigured.db",
        uploads_dir=tmp_path / "unconfigured_uploads",
        admin_password="",
        allow_unconfigured_admin=True,
    )
    uc = TestClient(unconfigured)
    assert uc.get("/api/products").status_code == 200
    login_disabled = uc.post(
        "/api/admin/login", json={"username": "admin", "password": ""}
    )
    assert login_disabled.status_code == 503

    proxied = create_app(
        db_path=tmp_path / "proxied.db",
        uploads_dir=tmp_path / "proxied_uploads",
        admin_username=admin_creds["username"],
        admin_password=admin_creds["password"],
    )
    pc = TestClient(proxied)
    ok_login = pc.post(
        "/api/admin/login",
        json=admin_creds,
        headers={"Origin": "https://testserver", "X-Forwarded-Proto": "https"},
    )
    assert ok_login.status_code == 200
    assert "secure" in ok_login.headers.get("set-cookie", "").lower()

    assert (
        pc.post(
            "/api/orders",
            json={"items": [{"productId": 1, "quantity": 1}]},
            headers={"Origin": "http://testserver", "X-Forwarded-Proto": "https"},
        ).status_code
        == 403
    )
    assert (
        pc.post(
            "/api/orders",
            json={"items": [{"productId": 1, "quantity": 1}]},
            headers={"Origin": "https://evil.example", "X-Forwarded-Proto": "https"},
        ).status_code
        == 403
    )
