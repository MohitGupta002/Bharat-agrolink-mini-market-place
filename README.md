# Mini Agriculture Marketplace (Bharat Agrolink Demo)

A full-stack, security-hardened agriculture marketplace demo built for the Bharat Agrolink internship assessment. Includes a farm-fresh customer storefront, stock-aware cart, seller-grouped GST calculation, atomic order placement, a session-protected Admin Panel (`/admin`), full pytest/Playwright test coverage (`T1–T20`), and OWASP Top 10:2025 hardening (`S1–S10`).

## Tech Stack

- **Backend:** Python + FastAPI (served via Uvicorn factory)
- **Database:** SQLite via Python's built-in `sqlite3` (WAL mode, `PRAGMA foreign_keys = ON`, parameterised queries only, no ORM)
- **Frontend:** Plain HTML, CSS, and JavaScript served by FastAPI (no framework, no CDN scripts, zero `innerHTML`)
- **Tests:** `pytest`, FastAPI `TestClient`, and `pytest-playwright` (real browser)
- **Security checks:** `bandit`, `pip-audit`, and automated `S1–S10` attack tests

## Project Structure

```text
.
├── app/
│   ├── __init__.py
│   ├── main.py          # App factory, public APIs, atomic POST /api/orders, uploads, headers
│   ├── db.py            # SQLite schema & parameterised queries
│   ├── calculator.py    # Strict validation, duplicate merging, seller grouping, Decimal GST math
│   ├── auth.py          # scrypt hashing, SHA-256 session digests, idle expiry, login lockout
│   ├── security.py      # CSP, security headers, 2 MB body cap, Origin check, rate limiter, image check
│   └── admin.py         # /api/admin/* routes (login, logout, dashboard, products, sellers, orders)
├── seed.py              # Idempotent schema creation + sample sellers and products
├── static/
│   ├── index.html       # Customer storefront
│   ├── admin.html       # Admin login & panel
│   ├── style.css        # Farm-fresh theme (responsive at 375px & 1280px)
│   ├── app.js           # Storefront logic (DOM APIs + textContent only)
│   ├── admin.js         # Admin panel logic (DOM APIs + textContent, in-page confirm modal)
│   └── images/          # Local SVGs (favicon, hero-field, placeholder, 3 products)
├── tests/
│   ├── conftest.py      # Fresh temp DB, random test-only admin creds, live uvicorn & Playwright fixtures
│   ├── test_unit.py     # Unit tests (T8, Decimal rounding, scrypt, image signatures)
│   ├── test_api.py      # API tests (T2, T6-T11, T13-T14, T16-T20)
│   ├── test_security.py # OWASP Top 10:2025 tests (S1-S10)
│   └── test_browser.py  # Real-browser Playwright tests (T1-T8, T11-T17, T20, S5 XSS)
├── screenshots/         # 5 required screenshots
├── .env.example         # Environment variable template (never commit .env)
├── requirements.txt     # Pinned dependency versions
├── PROGRESS.md          # Build-and-verify loop log
├── SECURITY.md          # OWASP S1-S10 audit report
└── README.md
```

## Setup & Run (Fresh Clone)

See `.env.example` for required environment variables. The app **refuses to start** unless `ADMIN_PASSWORD` is at least **12 characters**.

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe seed.py

$env:ADMIN_USERNAME = "admin"
$env:ADMIN_PASSWORD = "Replace-With-A-Strong-12+-Char-Password"
.\.venv\Scripts\python.exe -m uvicorn app.main:get_app --factory --reload
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python seed.py

export ADMIN_USERNAME="admin"
export ADMIN_PASSWORD="Replace-With-A-Strong-12+-Char-Password"
uvicorn app.main:get_app --factory --reload
```

- Storefront: `http://127.0.0.1:8000`
- Admin Panel: `http://127.0.0.1:8000/admin`
- Interactive OpenAPI docs (`/docs`) are disabled by default; set `DEBUG=1` only for local development.
- Set `COOKIE_SECURE=1` when deployed behind HTTPS.

## Docker Deployment

```bash
docker build -t bharat-agrolink-mini-marketplace .
docker run -d -p 8000:8000 \
  -e ADMIN_USERNAME="admin" \
  -e ADMIN_PASSWORD="Replace-With-A-Strong-12+-Char-Password" \
  -v agrolink_data:/app/data \
  bharat-agrolink-mini-marketplace
```

## Vercel Deployment

- `app/main.py` exports a top-level `app` FastAPI instance and auto-seeds SQLite in `/tmp/marketplace.db` when running on Vercel (`VERCEL=1`).
- Set `ADMIN_USERNAME` and `ADMIN_PASSWORD` (at least 12 characters) in your Vercel Project Environment Variables to enable `/admin` login; if omitted, the storefront stays online and admin login returns `503`.
- Note: Vercel serverless `/tmp` storage is ephemeral across cold starts/instances; use Docker with a mounted volume (or migrate to an external database) for persistent production data.

## Running Tests & Security Scans

```powershell
# Run all unit, API, security (S1-S10), and Playwright browser tests (T1-T20)
.\.venv\Scripts\pytest.exe -v

# Static security scan
.\.venv\Scripts\bandit.exe -r app seed.py

# Dependency vulnerability audit
.\.venv\Scripts\pip-audit.exe -r requirements.txt
```

> `tests/conftest.py` launches Playwright against installed **Microsoft Edge** (`channel="msedge"`). On systems without Edge, install Chromium via `python -m playwright install chromium` and remove `channel="msedge"` in `tests/conftest.py`.

## Sample Data

| Product | Seller | Category | Price (₹) | Stock |
| --- | --- | --- | ---: | ---: |
| Wheat Seeds | Seller A | Seeds | 500 | 10 |
| Urea Fertilizer | Seller B | Fertilizer | 300 | 5 |
| Mustard Seeds | Seller A | Seeds | 700 | 0 |

## API Examples

### List Products & Categories

```bash
curl "http://127.0.0.1:8000/api/products"
curl "http://127.0.0.1:8000/api/products?category=Seeds"
curl "http://127.0.0.1:8000/api/categories"
```

### Calculate Order Summary (`POST /api/orders/calculate`)

```bash
curl -X POST "http://127.0.0.1:8000/api/orders/calculate" \
  -H "Content-Type: application/json" \
  -d '{"items":[{"productId":1,"quantity":2},{"productId":2,"quantity":1}]}'
```

Response (`200 OK`):

```json
{
  "groups": [
    {
      "sellerId": 1,
      "seller": "Seller A",
      "items": [
        { "productId": 1, "name": "Wheat Seeds", "unitPrice": 500, "quantity": 2, "lineTotal": 1000 }
      ],
      "subtotal": 1000
    },
    {
      "sellerId": 2,
      "seller": "Seller B",
      "items": [
        { "productId": 2, "name": "Urea Fertilizer", "unitPrice": 300, "quantity": 1, "lineTotal": 300 }
      ],
      "subtotal": 300
    }
  ],
  "subtotal": 1300,
  "gstRate": 0.18,
  "gst": 234,
  "total": 1534
}
```

### Place Order (`POST /api/orders`)

```bash
curl -X POST "http://127.0.0.1:8000/api/orders" \
  -H "Content-Type: application/json" \
  -d '{"items":[{"productId":1,"quantity":2},{"productId":2,"quantity":1}]}'
```

Returns `201 Created` with the saved order `id`, `createdAt`, seller groups, subtotal, GST, and total. Rejected fields (like client-supplied `"price"`) or insufficient stock return `400` and leave the database unchanged.

## Short Explanation of the Logic

- **Order calculation (`app/calculator.py`):** Accepts strictly `{"items":[{"productId": int, "quantity": int}]}` with up to 50 lines and rejects unknown keys (including tampered `"price"` fields). Duplicate `productId` entries are summed *before* stock validation. All prices come from SQLite as `Decimal` strings (`"500.00"`) to avoid floating-point drift; GST 18% is rounded with `ROUND_HALF_UP` to 2 decimal places.
- **Atomic orders (`app/main.py`):** `POST /api/orders` runs inside a single SQLite `BEGIN IMMEDIATE` transaction. It re-reads active products and stock, inserts `orders` and `order_items` (saving `unit_price` at purchase time), and decrements stock with `WHERE id = ? AND active = 1 AND stock >= ?`. If any item fails—or two buyers race for the last unit—only one succeeds and the failed transaction rolls back cleanly.
- **Soft delete (`app/admin.py`):** Deleting a product sets `active = 0` so it disappears from the storefront while historical orders continue to display its name and purchase-time price. Sellers cannot be deleted while products reference them.
- **Security (`app/auth.py`, `app/security.py`):** Passwords use `scrypt` + constant-time comparison; session tokens use `secrets` and only their SHA-256 digests are stored in SQLite; cookies carry `HttpOnly`, `SameSite=Strict`, and `Secure` on HTTPS; failed logins lock out for 15 minutes after 5 attempts; sessions expire after 30 minutes of inactivity. See [SECURITY.md](SECURITY.md) for the full OWASP S1–S10 report.

## Production GST Note

This demo applies a **flat 18% GST** on the order subtotal to match the assessment scope. In a real agricultural marketplace, GST is **product-wise** (HSN-based slabs—for example, many untreated seeds at 0%, fertilizers typically at 5%, and certain agri-chemicals/equipment at 12% or 18%), with explicit **tax-inclusive vs tax-exclusive** pricing rules stored per SKU and split into CGST/SGST (intra-state) or IGST (inter-state).

## Screenshots

- `screenshots/01-product-list.png` — Storefront hero banner and full product catalog
- `screenshots/02-filtered-view.png` — Category pill filter (`Seeds`)
- `screenshots/03-order-summary.png` — Cart, seller-grouped summary (`₹1,300` + `₹234` GST = `₹1,534`), and Place Order button
- `screenshots/04-admin-dashboard.png` — Admin KPI overview after placing an order
- `screenshots/05-admin-products.png` — Admin product table showing updated stock and search/edit/delete controls
