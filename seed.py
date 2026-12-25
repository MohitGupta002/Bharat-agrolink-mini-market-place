"""Create database tables and seed initial sellers and products (idempotent)."""

from app.db import (
    DEFAULT_DB_PATH,
    DEFAULT_PRODUCTS as PRODUCTS,
    DEFAULT_SELLERS as SELLERS,
    seed_db,
)

__all__ = ["PRODUCTS", "SELLERS", "seed_db"]


if __name__ == "__main__":
    seed_db()
    print(f"Seeded {DEFAULT_DB_PATH} with {len(SELLERS)} sellers and {len(PRODUCTS)} products.")
