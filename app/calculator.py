"""Strict request validation, duplicate merging, seller grouping, and Decimal GST math."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Callable

GST_RATE = Decimal("0.18")
TWO_PLACES = Decimal("0.01")
MAX_ORDER_LINES = 50


class OrderValidationError(ValueError):
    """Raised when an order or money validation rule fails."""


def is_strict_int(value: object) -> bool:
    """Return True only for real integers (rejects booleans since bool subclasses int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def decimal_to_number(value: Decimal) -> int | float:
    """Convert Decimal to int when exact whole rupees, otherwise 2-decimal float."""
    quantized = value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if quantized == quantized.to_integral_value():
        return int(quantized)
    return float(quantized)


def check_allowed_keys(obj: dict, allowed: set[str], context: str) -> None:
    """Reject unknown request fields (OWASP A08 Integrity)."""
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise OrderValidationError(f"Unknown field(s) in {context}: {', '.join(unknown)}.")


def parse_positive_money(raw: object, field_name: str = "price") -> Decimal:
    """Parse a strictly positive monetary amount with at most 2 decimal places."""
    if isinstance(raw, bool) or raw is None:
        raise OrderValidationError(f"{field_name} must be a positive number.")
    text = str(raw).strip()
    if not text:
        raise OrderValidationError(f"{field_name} must be a positive number.")
    try:
        dec = Decimal(text)
    except InvalidOperation as exc:
        raise OrderValidationError(f"{field_name} must be a valid number.") from exc

    if not dec.is_finite() or dec <= 0:
        raise OrderValidationError(f"{field_name} must be greater than 0.")
    if dec.quantize(TWO_PLACES, rounding=ROUND_HALF_UP) != dec:
        raise OrderValidationError(f"{field_name} can have at most 2 decimal places.")
    return dec.quantize(TWO_PLACES)


def parse_non_negative_int(raw: object, field_name: str = "stock") -> int:
    """Parse a non-negative integer from JSON value or form string."""
    if isinstance(raw, bool) or raw is None:
        raise OrderValidationError(f"{field_name} must be a non-negative integer.")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text or (text.startswith("-") and text[1:].isdigit()):
            raise OrderValidationError(f"{field_name} must be a non-negative integer.")
        if not text.isdigit():
            raise OrderValidationError(f"{field_name} must be a non-negative integer.")
        value = int(text)
    else:
        raise OrderValidationError(f"{field_name} must be a non-negative integer.")

    if value < 0:
        raise OrderValidationError(f"{field_name} cannot be negative.")
    return value


def parse_order_payload(payload: object, *, allow_empty: bool = True) -> dict[int, int]:
    """Validate {'items': [{'productId', 'quantity'}]} and merge duplicate productIds."""
    if not isinstance(payload, dict):
        raise OrderValidationError("Request body must be a JSON object with an 'items' list.")

    check_allowed_keys(payload, {"items"}, "request body")
    if "items" not in payload or not isinstance(payload["items"], list):
        raise OrderValidationError("Request body must include an 'items' list.")

    raw_items = payload["items"]
    if len(raw_items) > MAX_ORDER_LINES:
        raise OrderValidationError(f"Orders cannot contain more than {MAX_ORDER_LINES} lines.")

    if not raw_items and not allow_empty:
        raise OrderValidationError("Order must contain at least one item.")

    merged: dict[int, int] = {}
    for index, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise OrderValidationError(f"Item at index {index} must be an object.")
        check_allowed_keys(item, {"productId", "quantity"}, f"item {index}")

        if "productId" not in item or "quantity" not in item:
            raise OrderValidationError(
                f"Item at index {index} must include productId and quantity."
            )

        product_id = item["productId"]
        quantity = item["quantity"]

        if not is_strict_int(product_id) or product_id <= 0:
            raise OrderValidationError(
                f"Item at index {index} has invalid productId: must be a positive integer."
            )
        if not is_strict_int(quantity) or quantity <= 0:
            raise OrderValidationError(
                f"Item at index {index} has invalid quantity: must be a positive integer."
            )

        merged[product_id] = merged.get(product_id, 0) + quantity

    return merged


def calculate_order(
    payload: object,
    fetch_products: Callable[[list[int]], dict[int, dict]],
    *,
    allow_empty: bool = True,
) -> tuple[dict, dict]:
    """Compute public order summary dict and exact Decimal persistence data."""
    merged = parse_order_payload(payload, allow_empty=allow_empty)

    if not merged:
        public = {
            "groups": [],
            "subtotal": 0,
            "gstRate": float(GST_RATE),
            "gst": 0,
            "total": 0,
        }
        decimals = {
            "subtotal": Decimal("0.00"),
            "gst": Decimal("0.00"),
            "total": Decimal("0.00"),
            "lines": [],
        }
        return public, decimals

    catalog = fetch_products(list(merged.keys()))
    groups_by_seller: dict[int, dict] = {}
    subtotal = Decimal("0.00")
    exact_lines: list[tuple[int, int, Decimal]] = []

    for product_id, qty in merged.items():
        product = catalog.get(product_id)
        if product is None:
            raise OrderValidationError(f"Unknown or inactive productId: {product_id}.")

        stock = product["stock"]
        if stock == 0:
            raise OrderValidationError(
                f"{product['name']} is out of stock (requested {qty})."
            )
        if qty > stock:
            raise OrderValidationError(
                f"{product['name']}: requested {qty}, but only {stock} in stock."
            )

        unit_price = Decimal(str(product["priceDecimal"])).quantize(TWO_PLACES)
        line_total = (unit_price * qty).quantize(TWO_PLACES)
        subtotal += line_total
        exact_lines.append((product_id, qty, unit_price))

        seller_id = product["sellerId"]
        if seller_id not in groups_by_seller:
            groups_by_seller[seller_id] = {
                "sellerId": seller_id,
                "seller": product["seller"],
                "items": [],
                "subtotal": Decimal("0.00"),
            }

        group = groups_by_seller[seller_id]
        group["items"].append(
            {
                "productId": product_id,
                "name": product["name"],
                "unitPrice": decimal_to_number(unit_price),
                "quantity": qty,
                "lineTotal": decimal_to_number(line_total),
            }
        )
        group["subtotal"] += line_total

    groups = [
        {
            "sellerId": g["sellerId"],
            "seller": g["seller"],
            "items": g["items"],
            "subtotal": decimal_to_number(g["subtotal"]),
        }
        for g in sorted(groups_by_seller.values(), key=lambda g: g["sellerId"])
    ]

    gst = (subtotal * GST_RATE).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    total = (subtotal + gst).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    public = {
        "groups": groups,
        "subtotal": decimal_to_number(subtotal),
        "gstRate": float(GST_RATE),
        "gst": decimal_to_number(gst),
        "total": decimal_to_number(total),
    }
    decimals = {
        "subtotal": subtotal,
        "gst": gst,
        "total": total,
        "lines": exact_lines,
    }
    return public, decimals
