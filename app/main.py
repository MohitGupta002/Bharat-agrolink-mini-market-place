"""FastAPI entrypoint for the Bharat Agrolink Mini Agriculture Marketplace."""

from datetime import datetime, timezone
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.admin import router as admin_router
from app.auth import hash_password
from app.calculator import OrderValidationError, calculate_order
from app.db import (
    DEFAULT_DB_PATH,
    fetch_active_products_by_ids,
    list_active_products,
    list_categories,
    open_db,
)
from app.security import (
    BodySizeLimitMiddleware,
    SAFE_UPLOAD_NAME_RE,
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    audit_logger,
    enforce_same_origin,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_UPLOADS_DIR = BASE_DIR / "uploads"
MIN_ADMIN_PASSWORD_LEN = 12


def _configure_logging() -> None:
    if not audit_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        audit_logger.addHandler(handler)
    audit_logger.setLevel(logging.INFO)


def create_app(
    db_path: Path | str | None = None,
    uploads_dir: Path | str | None = None,
    admin_username: str | None = None,
    admin_password: str | None = None,
    debug: bool | None = None,
    order_rate_limit: int = 20,
) -> FastAPI:
    _configure_logging()

    resolved_username = (
        admin_username if admin_username is not None else os.environ.get("ADMIN_USERNAME", "admin")
    ).strip()
    resolved_password = (
        admin_password if admin_password is not None else os.environ.get("ADMIN_PASSWORD", "")
    )
    if not resolved_username:
        raise RuntimeError("ADMIN_USERNAME must be non-empty.")
    if len(resolved_password) < MIN_ADMIN_PASSWORD_LEN:
        raise RuntimeError(
            f"ADMIN_PASSWORD must be set and at least {MIN_ADMIN_PASSWORD_LEN} characters long."
        )

    is_debug = debug if debug is not None else (os.environ.get("DEBUG", "0") == "1")
    app = FastAPI(
        title="Bharat Agrolink — Mini Agriculture Marketplace",
        docs_url="/docs" if is_debug else None,
        redoc_url="/redoc" if is_debug else None,
        openapi_url="/openapi.json" if is_debug else None,
    )

    app.state.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    app.state.uploads_dir = Path(uploads_dir) if uploads_dir is not None else DEFAULT_UPLOADS_DIR
    app.state.admin_username = resolved_username
    app.state.admin_password_hash = hash_password(resolved_password)
    app.state.order_limiter = SlidingWindowRateLimiter(
        max_requests=order_rate_limit, window_seconds=60
    )

    # Security headers wrap the whole response pipeline including 413 and 500 responses.
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        audit_logger.error(
            "Unhandled server error method=%s path=%s type=%s",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
        )

    app.include_router(admin_router)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    def serve_index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/admin")
    def serve_admin():
        return FileResponse(STATIC_DIR / "admin.html")

    @app.get("/api/uploads/{filename}")
    def serve_upload(filename: str):
        if not SAFE_UPLOAD_NAME_RE.match(filename):
            raise HTTPException(status_code=404, detail="Image not found.")
        uploads_root = app.state.uploads_dir.resolve()
        target = (uploads_root / filename).resolve()
        if target.parent != uploads_root or not target.is_file():
            raise HTTPException(status_code=404, detail="Image not found.")
        media_type = "image/png" if filename.endswith(".png") else "image/jpeg"
        return FileResponse(target, media_type=media_type)

    @app.get("/api/products")
    def get_products(category: str | None = None):
        return list_active_products(db_path=app.state.db_path, category=category)

    @app.get("/api/categories")
    def get_categories():
        return list_categories(db_path=app.state.db_path)

    @app.post("/api/orders/calculate")
    async def calculate_order_route(request: Request):
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Request body must be valid JSON.") from exc

        try:
            with open_db(app.state.db_path) as conn:
                summary, _ = calculate_order(
                    payload,
                    fetch_products=lambda ids: fetch_active_products_by_ids(conn, ids),
                    allow_empty=True,
                )
        except OrderValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return summary

    @app.post("/api/orders", status_code=201)
    async def place_order_route(request: Request):
        enforce_same_origin(request)
        client_ip = request.client.host if request.client else "unknown"
        if not app.state.order_limiter.allow(client_ip):
            audit_logger.warning("Order rate limit exceeded ip=%s", client_ip)
            raise HTTPException(
                status_code=429,
                detail="Too many orders placed recently. Please wait a minute.",
            )

        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Request body must be valid JSON.") from exc

        created_at = datetime.now(timezone.utc).isoformat()
        with open_db(app.state.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                summary, decimals = calculate_order(
                    payload,
                    fetch_products=lambda ids: fetch_active_products_by_ids(conn, ids),
                    allow_empty=False,
                )
                cur = conn.execute(
                    """
                    INSERT INTO orders (created_at, subtotal, gst, total)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        created_at,
                        str(decimals["subtotal"]),
                        str(decimals["gst"]),
                        str(decimals["total"]),
                    ),
                )
                order_id = cur.lastrowid

                for product_id, qty, unit_price in decimals["lines"]:
                    conn.execute(
                        """
                        INSERT INTO order_items (order_id, product_id, quantity, unit_price)
                        VALUES (?, ?, ?, ?)
                        """,
                        (order_id, product_id, qty, str(unit_price)),
                    )
                    updated = conn.execute(
                        """
                        UPDATE products
                        SET stock = stock - ?
                        WHERE id = ? AND active = 1 AND stock >= ?
                        """,
                        (qty, product_id, qty),
                    )
                    if updated.rowcount != 1:
                        raise OrderValidationError(
                            f"Insufficient stock to complete order for productId {product_id}."
                        )

                conn.execute("COMMIT")
            except OrderValidationError as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

        audit_logger.info("Order placed id=%d total=%s", order_id, decimals["total"])
        return {"id": order_id, "createdAt": created_at, **summary}

    return app


def get_app() -> FastAPI:
    return create_app()
