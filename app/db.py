"""SQLite database helpers using built-in sqlite3 and parameterised queries only."""

from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import sqlite3

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "marketplace.db"


@contextmanager
def open_db(db_path: Path | str = DEFAULT_DB_PATH):
    """Yield a SQLite connection configured with Row factory, foreign keys, and busy timeout."""
    conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    try:
        yield conn
    finally:
        conn.close()


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> None:
    """Create all marketplace, order, session, and lockout tables if missing."""
    with open_db(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sellers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                image TEXT NOT NULL,
                price TEXT NOT NULL CHECK (CAST(price AS REAL) > 0),
                stock INTEGER NOT NULL CHECK (stock >= 0),
                active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                FOREIGN KEY (seller_id) REFERENCES sellers (id)
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                subtotal TEXT NOT NULL,
                gst TEXT NOT NULL,
                total TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                unit_price TEXT NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders (id),
                FOREIGN KEY (product_id) REFERENCES products (id)
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS login_attempts (
                key TEXT PRIMARY KEY,
                failed_count INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT
            );
            """
        )


def _format_money(raw: str | int | float) -> int | float:
    """Convert stored decimal text to int when exact whole rupee, else float rounded to 2dp."""
    dec = Decimal(str(raw)).quantize(Decimal("0.01"))
    if dec == dec.to_integral_value():
        return int(dec)
    return float(dec)


def _product_row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "sellerId": row["sellerId"],
        "seller": row["seller"],
        "name": row["name"],
        "category": row["category"],
        "image": row["image"],
        "price": _format_money(row["price"]),
        "priceDecimal": str(Decimal(str(row["price"])).quantize(Decimal("0.01"))),
        "stock": row["stock"],
        "active": bool(row["active"]),
    }


def _public_product(product: dict) -> dict:
    return {
        "id": product["id"],
        "sellerId": product["sellerId"],
        "seller": product["seller"],
        "name": product["name"],
        "category": product["category"],
        "image": product["image"],
        "price": product["price"],
        "stock": product["stock"],
    }


def list_active_products(
    db_path: Path | str = DEFAULT_DB_PATH,
    category: str | None = None,
    search: str | None = None,
) -> list[dict]:
    """Return active products, optionally filtered by category or search term."""
    query = """
        SELECT
            p.id,
            p.seller_id AS sellerId,
            s.name AS seller,
            p.name,
            p.category,
            p.image,
            p.price,
            p.stock,
            p.active
        FROM products p
        JOIN sellers s ON s.id = p.seller_id
        WHERE p.active = 1
    """
    params: list[object] = []

    if category is not None and category.strip():
        query += " AND LOWER(p.category) = LOWER(?)"
        params.append(category.strip())

    if search is not None and search.strip():
        pattern = f"%{search.strip()}%"
        query += (
            " AND (LOWER(p.name) LIKE LOWER(?)"
            " OR LOWER(p.category) LIKE LOWER(?)"
            " OR LOWER(s.name) LIKE LOWER(?))"
        )
        params.extend([pattern, pattern, pattern])

    query += " ORDER BY p.id"

    with open_db(db_path) as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_public_product(_product_row_to_dict(row)) for row in rows]


def list_categories(db_path: Path | str = DEFAULT_DB_PATH) -> list[str]:
    """Return distinct categories for active products sorted alphabetically."""
    with open_db(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT category
            FROM products
            WHERE active = 1
            ORDER BY LOWER(category)
            """
        ).fetchall()
    return [row["category"] for row in rows]


def fetch_active_products_by_ids(
    conn: sqlite3.Connection,
    product_ids: list[int],
) -> dict[int, dict]:
    """Fetch active products keyed by id inside an existing connection."""
    if not product_ids:
        return {}

    rows = []
    for product_id in product_ids:
        row = conn.execute(
            """
            SELECT p.id, p.seller_id AS sellerId, s.name AS seller,
                   p.name, p.category, p.image, p.price, p.stock, p.active
            FROM products p
            JOIN sellers s ON s.id = p.seller_id
            WHERE p.active = 1 AND p.id = ?
            """,
            (product_id,),
        ).fetchone()
        if row is not None:
            rows.append(row)
    return {row["id"]: _product_row_to_dict(row) for row in rows}
