# Progress Log — Mini Agriculture Marketplace (v2: Admin Panel & OWASP Hardening)

Internship assessment demo for Bharat Agrolink (`LOOP_PROMPT (3).md`).
Budget: 60 iterations. (Earlier v1 iterations 1–10 are preserved in git history.)

## v2 Milestones

- [x] **1. setup** — `app/` package, pinned `requirements.txt`, `.env.example`, `.gitignore`, tools installed (`pytest-playwright`, `bandit`, `pip-audit`, `python-multipart`).
- [x] **2. database** — SQLite schema (`sellers`, `products` + `active`, `orders`, `order_items`, `sessions`, `login_attempts`) and idempotent `seed.py`.
- [x] **3. order logic** — `app/calculator.py` (`Decimal` money, GST 18% rounded to 2 places, duplicate merging, strict unknown-field rejection).
- [x] **4. security & auth** — `app/security.py` (CSP, headers, 2 MB body cap, Origin check, rate limiter, image signature check, audit logger) and `app/auth.py` (scrypt, constant-time compare, hashed sessions, 30-min idle expiry, 5-fail/15-min lockout).
- [x] **5. API & orders** — `app/main.py` (`GET /api/products`, `GET /api/categories`, `POST /api/orders/calculate`, atomic `POST /api/orders`, `/api/uploads/{name}`, generic 500 handler).
- [x] **6. admin login & panel** — `app/admin.py` (`/api/admin/*` routes: login, logout, me, dashboard, products CRUD + image upload + search, sellers CRUD, orders list/detail).
- [x] **7. UI & design** — Farm-fresh `static/index.html`, `static/admin.html`, `static/style.css`, `static/app.js`, `static/admin.js`, local SVGs (hero field, placeholder, favicon, 3 products) — zero `innerHTML`, zero inline scripts/styles.
- [x] **8. cart and summary** — Storefront cart controls, seller-grouped summary, empty cart ₹0, Place Order transaction flow, live stock updates.
- [x] **9. tests (T1–T20)** — Write unit, API, and Playwright browser tests from T1–T20 before/with verification and run against fresh temp DBs.
- [x] **10. security (S1–S10)** — OWASP Top 10:2025 attack tests, `bandit`, `pip-audit`, fix root causes, record in `SECURITY.md`.
- [x] **11. design review & screenshots** — Capture and inspect 5 screenshots (product list, filtered view, order summary, admin dashboard, admin products) + 375px mobile checks; polish up to 3 rounds.
- [x] **12. README** — Setup, run, test commands, API examples, logic walkthrough, production GST note, final report.

## Iteration Log

*(Updated after each milestone verification.)*

- **v2 Iteration 1 (setup):** Passed. Created `app/`, `.env.example`, updated `.gitignore`, pinned all 11 dependencies in `requirements.txt`, verified `pytest-playwright` launches system Edge (`159.0.4402.78`), removed old v1 root modules. Commit `4856940`.
- **v2 Iteration 2 (database):** Passed. Created `app/db.py` (`Decimal` string prices, WAL, `PRAGMA foreign_keys = ON`, parameterised queries only) and idempotent `seed.py`. Ran `seed.py` twice: verified all 6 tables (`login_attempts`, `order_items`, `orders`, `products`, `sellers`, `sessions`), 3 products, 2 categories. Next: calculator, security, and auth modules.
- **v2 Iteration 3–6 (calculator, security, auth, API, admin):** Passed. Built `app/calculator.py`, `app/security.py`, `app/auth.py`, `app/admin.py`, and `app/main.py` with `BEGIN IMMEDIATE` atomic order placement and `scrypt` hashed server-side sessions. Commits `5f5e78e`, `044b77e`.
- **v2 Iteration 7–8 (UI, design, cart, summary):** Passed. Built farm-fresh storefront and admin panel (`static/index.html`, `admin.html`, `style.css`, `app.js`, `admin.js`, local SVGs). Verified zero `innerHTML`, zero `window.confirm`, zero inline scripts/styles, and `node --check` exit `0`. Commit `4cf566e`.
- **v2 Iteration 9–10 (tests T1–T20 & OWASP S1–S10):** First run found 3 failures: real ASGI bug in `BodySizeLimitMiddleware` (synthetic `http.disconnect` aborted `FileResponse` on `GET /` and `GET /admin`), rate-limit ordering in `test_s6`, and Bandit `B608` warning on dynamic `IN (...)` query. Fixed all 3 (`replay_receive` delegates to real `receive()` and skips buffering bodyless `GET`/`HEAD`/`OPTIONS`; isolated 51-line check in `test_s6`; replaced dynamic `IN` query with static parameterised `WHERE p.active = 1 AND p.id = ?`). Re-run: `pytest` **42 passed, 0 failed** (`9.58s`), `bandit -r app seed.py` **0 issues, 0 `# nosec`**, `pip-audit -r requirements.txt` **No known vulnerabilities found**.
- **v2 Iteration 11–12 (screenshots, mobile check, SECURITY.md, README.md):** Passed. Captured and visually inspected all 5 required screenshots (`01-product-list.png` through `05-admin-products.png`) plus `375px` mobile check (`scrollWidth <= innerWidth: True`). Wrote `SECURITY.md` and updated `README.md`. All T1–T20 and S1–S10 passed.
