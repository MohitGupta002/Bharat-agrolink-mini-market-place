"""Create database tables and seed initial sellers and products (idempotent)."""

from pathlib import Path

from app.db import DEFAULT_DB_PATH, init_db, open_db

SELLERS = [
    (1, "Seller A"),
    (2, "Seller B"),
]

PRODUCTS = [
    (1, 1, "Wheat Seeds", "Seeds", "/static/images/wheat-seeds.svg", "500.00", 10, 1),
    (2, 2, "Urea Fertilizer", "Fertilizer", "/static/images/urea-fertilizer.svg", "300.00", 5, 1),
    (3, 1, "Mustard Seeds", "Seeds", "/static/images/mustard-seeds.svg", "700.00", 0, 1),
]


def seed_db(db_path: Path | str = DEFAULT_DB_PATH) -> None:
    """Create schema and upsert default sellers/products without touching existing orders."""
    init_db(db_path)
    with open_db(db_path) as conn:
        conn.execute("BEGIN")
        try:
            conn.executemany(
                """
                INSERT INTO sellers (id, name) VALUES (?, ?)
                ON CONFLICT(id) DO UPDATE SET name = excluded.name
                """,
                SELLERS,
            )
            conn.executemany(
                """
                INSERT INTO products (id, seller_id, name, category, image, price, stock, active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    seller_id = excluded.seller_id,
                    name = excluded.name,
                    category = excluded.category,
                    image = excluded.image,
                    price = excluded.price,
                    stock = excluded.stock,
                    active = excluded.active
                """,
                PRODUCTS,
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


if __name__ == "__main__":
    seed_db()
    print(f"Seeded {DEFAULT_DB_PATH} with {len(SELLERS)} sellers and {len(PRODUCTS)} products.")
