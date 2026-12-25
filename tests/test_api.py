"""API tests covering T2, T6-T11, T13-T14, and T16-T20 on fresh temp databases."""

import ast
from pathlib import Path
import tempfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.db import get_default_db_path
from app.main import app as top_level_app, create_app, get_default_uploads_dir


def test_t2_products_and_category_filter_and_categories(client):
    all_res = client.get("/api/products")
    assert all_res.status_code == 200
    assert len(all_res.json()) == 3
    assert {"name", "seller", "category", "image", "price", "stock"}.issubset(
        all_res.json()[0].keys()
    )

    cats = client.get("/api/categories")
    assert cats.status_code == 200
    assert cats.json() == ["Fertilizer", "Seeds"]

    seeds = client.get("/api/products?category=Seeds")
    assert seeds.status_code == 200
    assert {p["name"] for p in seeds.json()} == {"Wheat Seeds", "Mustard Seeds"}

    fert = client.get("/api/products?category=fertilizer")
    assert fert.status_code == 200
    assert [p["name"] for p in fert.json()] == ["Urea Fertilizer"]

    blank = client.get("/api/products?category=")
    assert blank.status_code == 200
    assert len(blank.json()) == 3


def test_t7_t8_calculate_groups_and_gst_totals(client):
    res = client.post(
        "/api/orders/calculate",
        json={"items": [{"productId": 1, "quantity": 2}, {"productId": 2, "quantity": 1}]},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["subtotal"] == 1300
    assert data["gst"] == 234
    assert data["total"] == 1534
    groups = {g["seller"]: g["subtotal"] for g in data["groups"]}
    assert groups == {"Seller A": 1000, "Seller B": 300}


def test_t6_t9_rejects_invalid_stock_and_quantities(client):
    assert client.post(
        "/api/orders/calculate", json={"items": [{"productId": 1, "quantity": 11}]}
    ).status_code == 400
    assert client.post(
        "/api/orders/calculate", json={"items": [{"productId": 2, "quantity": 6}]}
    ).status_code == 400
    # Out of stock Mustard Seeds
    assert client.post(
        "/api/orders/calculate", json={"items": [{"productId": 3, "quantity": 1}]}
    ).status_code == 400
    # Unknown product
    assert client.post(
        "/api/orders/calculate", json={"items": [{"productId": 999, "quantity": 1}]}
    ).status_code == 400
    # Duplicate productIds combined before stock check
    dup = client.post(
        "/api/orders/calculate",
        json={"items": [{"productId": 1, "quantity": 6}, {"productId": 1, "quantity": 5}]},
    )
    assert dup.status_code == 400
    assert "11" in dup.json()["detail"]

    for bad_qty in [0, -1, 1.5, "2", True, False, None]:
        r = client.post(
            "/api/orders/calculate", json={"items": [{"productId": 1, "quantity": bad_qty}]}
        )
        assert r.status_code == 400


def test_t10_client_price_has_no_effect(client):
    res = client.post(
        "/api/orders/calculate",
        json={"items": [{"productId": 1, "quantity": 2, "price": 1}]},
    )
    assert res.status_code == 400
    assert "price" in res.json()["detail"].lower()

    order_res = client.post(
        "/api/orders",
        json={"items": [{"productId": 1, "quantity": 2, "price": 1}]},
    )
    assert order_res.status_code == 400


def test_t11_empty_cart_calculate_returns_zero(client):
    res = client.post("/api/orders/calculate", json={"items": []})
    assert res.status_code == 200
    assert res.json() == {
        "groups": [],
        "subtotal": 0,
        "gstRate": 0.18,
        "gst": 0,
        "total": 0,
    }


def test_t13_t14_admin_blocked_wrong_password_and_logout(client, admin_creds):
    assert client.get("/api/admin/dashboard").status_code == 401
    assert client.get("/api/admin/products").status_code == 401

    bad = client.post(
        "/api/admin/login",
        json={"username": admin_creds["username"], "password": "wrong-password-123"},
    )
    assert bad.status_code == 401

    ok = client.post("/api/admin/login", json=admin_creds)
    assert ok.status_code == 200
    assert client.get("/api/admin/dashboard").status_code == 200

    out = client.post("/api/admin/logout")
    assert out.status_code == 200
    assert client.get("/api/admin/dashboard").status_code == 401


def test_t16_t17_admin_edit_delete_preserves_old_orders(client, logged_in_client, valid_png_bytes):
    # Place an order at original price 500 for Wheat Seeds (qty 2)
    order_res = client.post("/api/orders", json={"items": [{"productId": 1, "quantity": 2}]})
    assert order_res.status_code == 201
    order_id = order_res.json()["id"]

    # Edit Wheat Seeds price to 650 and stock to 12 with a valid PNG upload
    upd = logged_in_client.put(
        "/api/admin/products/1",
        data={
            "name": "Wheat Seeds",
            "category": "Seeds",
            "sellerId": "1",
            "price": "650",
            "stock": "12",
        },
        files={"image": ("wheat.png", valid_png_bytes, "image/png")},
    )
    assert upd.status_code == 200
    img_url = upd.json()["image"]
    assert client.get(img_url).status_code == 200

    # Customer page & calculate use new price 650 and stock 12
    prods = {p["id"]: p for p in client.get("/api/products").json()}
    assert prods[1]["price"] == 650
    assert prods[1]["stock"] == 12
    calc = client.post("/api/orders/calculate", json={"items": [{"productId": 1, "quantity": 2}]})
    assert calc.json()["subtotal"] == 1300

    # Delete product 1 -> disappears publicly, but old order still shows it at original price 500!
    deleted = logged_in_client.delete("/api/admin/products/1")
    assert deleted.status_code == 200
    assert 1 not in {p["id"] for p in client.get("/api/products").json()}

    detail = logged_in_client.get(f"/api/admin/orders/{order_id}")
    assert detail.status_code == 200
    item = detail.json()["items"][0]
    assert item["name"] == "Wheat Seeds"
    assert item["unitPrice"] == 500
    assert item["productActive"] is False


def test_t18_rejects_bad_product_fields_and_images(logged_in_client, valid_png_bytes):
    base = {"name": "DAP", "category": "Fertilizer", "sellerId": "2", "price": "400", "stock": "5"}

    assert logged_in_client.post(
        "/api/admin/products", data={**base, "price": "-10"}
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/products", data={**base, "stock": "-1"}
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/products", data={**base, "name": "   "}
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/products",
        data=base,
        files={"image": ("bad.png", b"not-a-png", "image/png")},
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/products",
        data=base,
        files={"image": ("../evil.png", valid_png_bytes, "image/png")},
    ).status_code == 400
    assert logged_in_client.post(
        "/api/admin/products",
        data=base,
        files={"image": ("script.svg", b"<svg></svg>", "image/svg+xml")},
    ).status_code == 400


def test_t19_seller_crud_and_delete_blocked_with_products(logged_in_client):
    created = logged_in_client.post("/api/admin/sellers", json={"name": "Seller C"})
    assert created.status_code == 201
    sid = created.json()["id"]

    updated = logged_in_client.put(f"/api/admin/sellers/{sid}", json={"name": "Seller C Updated"})
    assert updated.status_code == 200
    assert updated.json()["name"] == "Seller C Updated"

    # Deleting Seller A (has products) is blocked
    blocked = logged_in_client.delete("/api/admin/sellers/1")
    assert blocked.status_code == 400

    # Deleting Seller C (no products) succeeds
    ok_del = logged_in_client.delete(f"/api/admin/sellers/{sid}")
    assert ok_del.status_code == 200


def test_t20_atomic_order_reduces_stock_and_rolls_back_on_failure(client, logged_in_client):
    # Failing order (Urea qty 6 > stock 5) must NOT reduce Wheat stock
    fail = client.post(
        "/api/orders",
        json={"items": [{"productId": 1, "quantity": 2}, {"productId": 2, "quantity": 6}]},
    )
    assert fail.status_code == 400
    prods_after_fail = {p["id"]: p for p in client.get("/api/products").json()}
    assert prods_after_fail[1]["stock"] == 10
    assert prods_after_fail[2]["stock"] == 5
    assert logged_in_client.get("/api/admin/orders").json() == []

    # Valid order saves atomically and reduces stock
    ok = client.post(
        "/api/orders",
        json={"items": [{"productId": 1, "quantity": 2}, {"productId": 2, "quantity": 1}]},
    )
    assert ok.status_code == 201
    assert ok.json()["total"] == 1534

    prods_after_ok = {p["id"]: p for p in client.get("/api/products").json()}
    assert prods_after_ok[1]["stock"] == 8
    assert prods_after_ok[2]["stock"] == 4

    orders = logged_in_client.get("/api/admin/orders").json()
    assert len(orders) == 1
    assert orders[0]["total"] == 1534
    dash = logged_in_client.get("/api/admin/dashboard").json()
    assert dash["totalOrders"] == 1
    assert dash["totalSales"] == 1534


def test_vercel_entrypoint_auto_seed_and_temp_paths(tmp_path, monkeypatch):
    assert isinstance(top_level_app, FastAPI)

    main_src = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(main_src)
    has_top_level_fastapi_assign = any(
        isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "app" for t in node.targets)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "FastAPI"
        for node in tree.body
    )
    assert has_top_level_fastapi_assign is True

    fresh_db = tmp_path / "nested" / "fresh.db"
    fresh_app = create_app(
        db_path=fresh_db,
        uploads_dir=tmp_path / "uploads",
        admin_password="StrongPassword123!",
    )
    fresh_client = TestClient(fresh_app)
    prods = fresh_client.get("/api/products")
    assert prods.status_code == 200
    assert len(prods.json()) == 3

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("UPLOADS_DIR", raising=False)
    temp_root = Path(tempfile.gettempdir())
    assert get_default_db_path() == temp_root / "marketplace.db"
    assert get_default_uploads_dir() == temp_root / "uploads"
