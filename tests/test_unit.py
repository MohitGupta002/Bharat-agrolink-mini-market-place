"""Unit tests for order calculation (T8), Decimal precision, auth hashing, and image validation."""

from decimal import Decimal
import pytest

from app.auth import hash_password, hash_session_token, verify_password
from app.calculator import (
    OrderValidationError,
    calculate_order,
    parse_non_negative_int,
    parse_positive_money,
)
from app.security import validate_and_save_image

CATALOG = {
    1: {
        "id": 1,
        "sellerId": 1,
        "seller": "Seller A",
        "name": "Wheat Seeds",
        "priceDecimal": "500.00",
        "stock": 10,
    },
    2: {
        "id": 2,
        "sellerId": 2,
        "seller": "Seller B",
        "name": "Urea Fertilizer",
        "priceDecimal": "300.00",
        "stock": 5,
    },
    3: {
        "id": 3,
        "sellerId": 1,
        "seller": "Seller A",
        "name": "Mustard Seeds",
        "priceDecimal": "700.00",
        "stock": 0,
    },
}


def fake_fetch(ids: list[int]) -> dict[int, dict]:
    return {pid: CATALOG[pid] for pid in ids if pid in CATALOG}


def test_t8_unit_wheat_x2_plus_urea_x1():
    summary, decimals = calculate_order(
        {"items": [{"productId": 1, "quantity": 2}, {"productId": 2, "quantity": 1}]},
        fetch_products=fake_fetch,
    )
    assert summary["subtotal"] == 1300
    assert summary["gst"] == 234
    assert summary["total"] == 1534
    assert decimals["subtotal"] == Decimal("1300.00")
    assert decimals["gst"] == Decimal("234.00")
    assert decimals["total"] == Decimal("1534.00")

    groups = {g["seller"]: g["subtotal"] for g in summary["groups"]}
    assert groups == {"Seller A": 1000, "Seller B": 300}


def test_decimal_rounding_two_places():
    custom = {
        10: {
            "id": 10,
            "sellerId": 1,
            "seller": "Seller A",
            "name": "Bio Spray",
            "priceDecimal": "101.00",
            "stock": 5,
        }
    }
    summary, decimals = calculate_order(
        {"items": [{"productId": 10, "quantity": 1}]},
        fetch_products=lambda ids: {i: custom[i] for i in ids if i in custom},
    )
    assert summary["gst"] == 18.18
    assert summary["total"] == 119.18
    assert decimals["total"] == Decimal("119.18")


@pytest.mark.parametrize("bad_price", ["0", "-10", "abc", "", "12.345", "NaN", "Infinity", True, None])
def test_parse_positive_money_rejects_invalid(bad_price):
    with pytest.raises(OrderValidationError):
        parse_positive_money(bad_price)


@pytest.mark.parametrize("bad_stock", ["-1", "1.5", "abc", "", True, False, None])
def test_parse_non_negative_int_rejects_invalid(bad_stock):
    with pytest.raises(OrderValidationError):
        parse_non_negative_int(bad_stock)


def test_scrypt_hashing_and_session_digest():
    stored = hash_password("StrongPass123!")
    assert ":" in stored
    assert "StrongPass123!" not in stored
    assert verify_password("StrongPass123!", stored) is True
    assert verify_password("WrongPass123!", stored) is False

    digest = hash_session_token("raw-token-value")
    assert digest != "raw-token-value"
    assert len(digest) == 64


def test_image_signature_and_traversal_checks(tmp_path, valid_png_bytes):
    saved_url = validate_and_save_image("photo.png", valid_png_bytes, tmp_path)
    assert saved_url.startswith("/api/uploads/")
    assert saved_url.endswith(".png")
    assert "photo.png" not in saved_url

    with pytest.raises(ValueError, match="PNG"):
        validate_and_save_image("fake.png", b"<html>not an image</html>", tmp_path)

    with pytest.raises(ValueError, match="traversal"):
        validate_and_save_image("../evil.png", valid_png_bytes, tmp_path)

    with pytest.raises(ValueError, match="1 MB"):
        validate_and_save_image("big.png", valid_png_bytes + b"0" * (1024 * 1024 + 1), tmp_path)
