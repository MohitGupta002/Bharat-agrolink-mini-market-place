"""Admin API router protected by server-side session cookies and Origin checks."""

from decimal import Decimal
import hmac
import sqlite3

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.datastructures import UploadFile

from app.auth import (
    SESSION_COOKIE_NAME,
    clear_failed_logins,
    clear_session_cookie,
    create_session,
    delete_session,
    is_locked_out,
    record_failed_login,
    set_session_cookie,
    validate_session,
    verify_password,
)
from app.calculator import (
    OrderValidationError,
    check_allowed_keys,
    parse_non_negative_int,
    parse_positive_money,
)
from app.db import _format_money, _product_row_to_dict, list_active_products, open_db
from app.security import (
    audit_logger,
    enforce_same_origin,
    validate_and_save_image,
)

PLACEHOLDER_IMAGE = "/static/images/placeholder.svg"
ALLOWED_PRODUCT_FIELDS = {"name", "sellerId", "category", "price", "stock", "image"}

router = APIRouter(prefix="/api/admin")


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _require_admin(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    username = validate_session(request.app.state.db_path, token)
    if username is None:
        audit_logger.warning("Denied unauthenticated admin access path=%s", request.url.path)
        raise HTTPException(status_code=401, detail="Authentication required.")
    return username


async def _read_strict_json(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON.") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
    return data


def _parse_seller_id(raw: object) -> int:
    try:
        seller_id = parse_non_negative_int(raw, "sellerId")
    except OrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if seller_id <= 0:
        raise HTTPException(status_code=400, detail="sellerId must be a positive integer.")
    return seller_id


def _validate_non_blank(raw: object, field_name: str, max_len: int = 120) -> str:
    if not isinstance(raw, str):
        raise HTTPException(status_code=400, detail=f"{field_name} must be a non-empty string.")
    cleaned = raw.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{field_name} cannot be blank.")
    if len(cleaned) > max_len:
        raise HTTPException(
            status_code=400, detail=f"{field_name} must be {max_len} characters or fewer."
        )
    return cleaned


async def _parse_product_form(request: Request) -> tuple[dict, str | None]:
    """Parse and strictly validate multipart form fields and optional PNG/JPG image."""
    form = await request.form()
    unknown = sorted(set(form.keys()) - ALLOWED_PRODUCT_FIELDS)
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown field(s) in product form: {', '.join(unknown)}.",
        )

    name = _validate_non_blank(form.get("name"), "name", max_len=120)
    category = _validate_non_blank(form.get("category"), "category", max_len=60)
    seller_id = _parse_seller_id(form.get("sellerId"))

    try:
        price = parse_positive_money(form.get("price"), "price")
        stock = parse_non_negative_int(form.get("stock"), "stock")
    except OrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    uploaded_path: str | None = None
    image_field = form.get("image")
    if isinstance(image_field, UploadFile):
        filename = image_field.filename or ""
        content = await image_field.read()
        # Treat empty file input (no filename and 0 bytes) as "no image uploaded".
        if filename or content:
            try:
                uploaded_path = validate_and_save_image(
                    filename, content, request.app.state.uploads_dir
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif image_field not in (None, ""):
        raise HTTPException(status_code=400, detail="image must be a file upload.")

    return (
        {
            "name": name,
            "category": category,
            "sellerId": seller_id,
            "priceDecimal": str(price),
            "stock": stock,
        },
        uploaded_path,
    )


@router.post("/login")
async def admin_login(request: Request, response: Response):
    enforce_same_origin(request)
    data = await _read_strict_json(request)
    try:
        check_allowed_keys(data, {"username", "password"}, "login request")
    except OrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise HTTPException(status_code=400, detail="username and password must be strings.")

    if request.app.state.admin_password_hash is None:
        audit_logger.warning("Admin login rejected: ADMIN_PASSWORD is not configured.")
        raise HTTPException(
            status_code=503,
            detail="Admin login is disabled because ADMIN_PASSWORD is not configured on the server.",
        )

    db_path = request.app.state.db_path
    lock_key = _client_key(request)
    if is_locked_out(db_path, lock_key):
        audit_logger.warning("Blocked login attempt during lockout ip=%s", lock_key)
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Try again in 15 minutes.",
        )

    # Always run password hash verification so timing does not leak valid usernames.
    pw_ok = verify_password(password, request.app.state.admin_password_hash)
    user_ok = hmac.compare_digest(username, request.app.state.admin_username)
    if not (pw_ok and user_ok):
        attempts, locked = record_failed_login(db_path, lock_key)
        audit_logger.warning("Failed admin login attempt count=%d ip=%s", attempts, lock_key)
        if locked:
            audit_logger.warning("Admin login locked out for 15 minutes ip=%s", lock_key)
            raise HTTPException(
                status_code=429,
                detail="Too many failed login attempts. Try again in 15 minutes.",
            )
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    clear_failed_logins(db_path, lock_key)
    # Kill any prior session token to prevent session fixation.
    old_token = request.cookies.get(SESSION_COOKIE_NAME)
    delete_session(db_path, old_token)

    new_token = create_session(db_path, request.app.state.admin_username)
    set_session_cookie(response, new_token, request)
    audit_logger.info("Admin login succeeded ip=%s", lock_key)
    return {"username": request.app.state.admin_username}


@router.post("/logout")
def admin_logout(request: Request, response: Response):
    enforce_same_origin(request)
    user = _require_admin(request)
    delete_session(request.app.state.db_path, request.cookies.get(SESSION_COOKIE_NAME))
    clear_session_cookie(response, request)
    audit_logger.info("Admin logout user=%s", user)
    return {"ok": True}


@router.get("/me")
def admin_me(request: Request):
    user = _require_admin(request)
    return {"username": user}


@router.get("/dashboard")
def admin_dashboard(request: Request):
    _require_admin(request)
    with open_db(request.app.state.db_path) as conn:
        product_stats = conn.execute(
            """
            SELECT
                COUNT(*) AS totalProducts,
                SUM(CASE WHEN stock = 0 THEN 1 ELSE 0 END) AS outOfStock,
                SUM(CASE WHEN stock > 0 AND stock <= 5 THEN 1 ELSE 0 END) AS lowStock
            FROM products
            WHERE active = 1
            """
        ).fetchone()
        order_rows = conn.execute("SELECT total FROM orders").fetchall()

    total_sales = sum((Decimal(str(r["total"])) for r in order_rows), Decimal("0.00"))
    return {
        "totalProducts": product_stats["totalProducts"] or 0,
        "outOfStock": product_stats["outOfStock"] or 0,
        "lowStock": product_stats["lowStock"] or 0,
        "totalOrders": len(order_rows),
        "totalSales": _format_money(total_sales),
    }


@router.get("/products")
def admin_list_products(request: Request, search: str | None = None):
    _require_admin(request)
    return list_active_products(db_path=request.app.state.db_path, search=search)


@router.post("/products", status_code=201)
async def admin_create_product(request: Request):
    enforce_same_origin(request)
    user = _require_admin(request)
    fields, uploaded_path = await _parse_product_form(request)
    image_path = uploaded_path or PLACEHOLDER_IMAGE

    with open_db(request.app.state.db_path) as conn:
        seller = conn.execute(
            "SELECT id, name FROM sellers WHERE id = ?", (fields["sellerId"],)
        ).fetchone()
        if seller is None:
            raise HTTPException(status_code=400, detail="Unknown sellerId.")

        cur = conn.execute(
            """
            INSERT INTO products (seller_id, name, category, image, price, stock, active)
            VALUES (?, ?, ?, ?, ?, ?, 1)
            """,
            (
                fields["sellerId"],
                fields["name"],
                fields["category"],
                image_path,
                fields["priceDecimal"],
                fields["stock"],
            ),
        )
        row = conn.execute(
            """
            SELECT p.id, p.seller_id AS sellerId, s.name AS seller,
                   p.name, p.category, p.image, p.price, p.stock, p.active
            FROM products p JOIN sellers s ON s.id = p.seller_id
            WHERE p.id = ?
            """,
            (cur.lastrowid,),
        ).fetchone()

    product = _product_row_to_dict(row)
    audit_logger.info("Admin user=%s created product id=%d", user, product["id"])
    return {k: v for k, v in product.items() if k not in ("priceDecimal", "active")}


@router.put("/products/{product_id}")
async def admin_update_product(product_id: int, request: Request):
    enforce_same_origin(request)
    user = _require_admin(request)
    fields, uploaded_path = await _parse_product_form(request)

    with open_db(request.app.state.db_path) as conn:
        existing = conn.execute(
            "SELECT id, image FROM products WHERE id = ? AND active = 1",
            (product_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Product not found.")

        seller = conn.execute(
            "SELECT id FROM sellers WHERE id = ?", (fields["sellerId"],)
        ).fetchone()
        if seller is None:
            raise HTTPException(status_code=400, detail="Unknown sellerId.")

        image_path = uploaded_path or existing["image"]
        conn.execute(
            """
            UPDATE products
            SET seller_id = ?, name = ?, category = ?, image = ?, price = ?, stock = ?
            WHERE id = ? AND active = 1
            """,
            (
                fields["sellerId"],
                fields["name"],
                fields["category"],
                image_path,
                fields["priceDecimal"],
                fields["stock"],
                product_id,
            ),
        )
        row = conn.execute(
            """
            SELECT p.id, p.seller_id AS sellerId, s.name AS seller,
                   p.name, p.category, p.image, p.price, p.stock, p.active
            FROM products p JOIN sellers s ON s.id = p.seller_id
            WHERE p.id = ?
            """,
            (product_id,),
        ).fetchone()

    product = _product_row_to_dict(row)
    audit_logger.info("Admin user=%s updated product id=%d", user, product_id)
    return {k: v for k, v in product.items() if k not in ("priceDecimal", "active")}


@router.delete("/products/{product_id}")
def admin_delete_product(product_id: int, request: Request):
    enforce_same_origin(request)
    user = _require_admin(request)
    with open_db(request.app.state.db_path) as conn:
        cur = conn.execute(
            "UPDATE products SET active = 0 WHERE id = ? AND active = 1",
            (product_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Product not found.")

    audit_logger.info("Admin user=%s soft-deleted product id=%d", user, product_id)
    return {"ok": True}


@router.get("/sellers")
def admin_list_sellers(request: Request):
    _require_admin(request)
    with open_db(request.app.state.db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                s.id,
                s.name,
                COUNT(p.id) AS productCount,
                SUM(CASE WHEN p.active = 1 THEN 1 ELSE 0 END) AS activeProductCount
            FROM sellers s
            LEFT JOIN products p ON p.seller_id = s.id
            GROUP BY s.id, s.name
            ORDER BY s.id
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "productCount": r["productCount"],
            "activeProductCount": r["activeProductCount"] or 0,
        }
        for r in rows
    ]


@router.post("/sellers", status_code=201)
async def admin_create_seller(request: Request):
    enforce_same_origin(request)
    user = _require_admin(request)
    data = await _read_strict_json(request)
    try:
        check_allowed_keys(data, {"name"}, "seller request")
    except OrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = _validate_non_blank(data.get("name"), "name", max_len=100)

    try:
        with open_db(request.app.state.db_path) as conn:
            cur = conn.execute("INSERT INTO sellers (name) VALUES (?)", (name,))
            seller_id = cur.lastrowid
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=400, detail="A seller with that name already exists.") from exc

    audit_logger.info("Admin user=%s created seller id=%d", user, seller_id)
    return {"id": seller_id, "name": name, "productCount": 0, "activeProductCount": 0}


@router.put("/sellers/{seller_id}")
async def admin_update_seller(seller_id: int, request: Request):
    enforce_same_origin(request)
    user = _require_admin(request)
    data = await _read_strict_json(request)
    try:
        check_allowed_keys(data, {"name"}, "seller request")
    except OrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = _validate_non_blank(data.get("name"), "name", max_len=100)

    try:
        with open_db(request.app.state.db_path) as conn:
            cur = conn.execute(
                "UPDATE sellers SET name = ? WHERE id = ?",
                (name, seller_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Seller not found.")
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=400, detail="A seller with that name already exists.") from exc

    audit_logger.info("Admin user=%s updated seller id=%d", user, seller_id)
    return {"id": seller_id, "name": name}


@router.delete("/sellers/{seller_id}")
def admin_delete_seller(seller_id: int, request: Request):
    enforce_same_origin(request)
    user = _require_admin(request)
    with open_db(request.app.state.db_path) as conn:
        seller = conn.execute("SELECT id FROM sellers WHERE id = ?", (seller_id,)).fetchone()
        if seller is None:
            raise HTTPException(status_code=404, detail="Seller not found.")

        count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM products WHERE seller_id = ?",
            (seller_id,),
        ).fetchone()["cnt"]
        if count > 0:
            raise HTTPException(
                status_code=400,
                detail="Cannot delete seller while products are linked to it.",
            )
        conn.execute("DELETE FROM sellers WHERE id = ?", (seller_id,))

    audit_logger.info("Admin user=%s deleted seller id=%d", user, seller_id)
    return {"ok": True}


@router.get("/orders")
def admin_list_orders(request: Request):
    _require_admin(request)
    with open_db(request.app.state.db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                o.id,
                o.created_at AS createdAt,
                o.subtotal,
                o.gst,
                o.total,
                COALESCE(SUM(oi.quantity), 0) AS itemCount
            FROM orders o
            LEFT JOIN order_items oi ON oi.order_id = o.id
            GROUP BY o.id
            ORDER BY o.id DESC
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "createdAt": r["createdAt"],
            "itemCount": r["itemCount"],
            "subtotal": _format_money(r["subtotal"]),
            "gst": _format_money(r["gst"]),
            "total": _format_money(r["total"]),
        }
        for r in rows
    ]


@router.get("/orders/{order_id}")
def admin_order_detail(order_id: int, request: Request):
    _require_admin(request)
    with open_db(request.app.state.db_path) as conn:
        order = conn.execute(
            "SELECT id, created_at AS createdAt, subtotal, gst, total FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found.")

        # Join products without filtering active=1 so deleted products stay visible on old orders.
        item_rows = conn.execute(
            """
            SELECT
                oi.product_id AS productId,
                p.name,
                s.name AS seller,
                p.active AS productActive,
                oi.quantity,
                oi.unit_price AS unitPrice
            FROM order_items oi
            JOIN products p ON p.id = oi.product_id
            JOIN sellers s ON s.id = p.seller_id
            WHERE oi.order_id = ?
            ORDER BY oi.id
            """,
            (order_id,),
        ).fetchall()

    items = []
    for row in item_rows:
        unit_dec = Decimal(str(row["unitPrice"])).quantize(Decimal("0.01"))
        line_dec = (unit_dec * row["quantity"]).quantize(Decimal("0.01"))
        items.append(
            {
                "productId": row["productId"],
                "name": row["name"],
                "seller": row["seller"],
                "productActive": bool(row["productActive"]),
                "quantity": row["quantity"],
                "unitPrice": _format_money(unit_dec),
                "lineTotal": _format_money(line_dec),
            }
        )

    return {
        "id": order["id"],
        "createdAt": order["createdAt"],
        "subtotal": _format_money(order["subtotal"]),
        "gst": _format_money(order["gst"]),
        "total": _format_money(order["total"]),
        "items": items,
    }
