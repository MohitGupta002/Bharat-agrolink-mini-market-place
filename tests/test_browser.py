"""Real-browser Playwright tests (T1-T8, T11-T17, T20, S5 XSS) against live uvicorn."""

from playwright.sync_api import expect


def test_storefront_t1_to_t8_t11_t12(live_server, page):
    base = live_server["base_url"]
    console_errors = []
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda err: console_errors.append(str(err)))

    page.goto(base)
    expect(page.locator(".product-card")).to_have_count(3)

    # T1: name, image loaded, price, stock visible
    imgs_loaded = page.evaluate(
        "[...document.querySelectorAll('.product-card img')].every(i => i.complete && i.naturalWidth > 0)"
    )
    assert imgs_loaded is True
    expect(page.locator(".product-card").nth(0)).to_contain_text("Wheat Seeds")
    expect(page.locator(".product-card").nth(0)).to_contain_text("₹500")
    expect(page.locator(".product-card").nth(0)).to_contain_text("In stock: 10")
    expect(page.locator(".product-card").nth(1)).to_contain_text("Low stock: 5")

    # T3: Mustard Seeds disabled
    expect(page.locator('.add-to-cart-btn[data-product-id="3"]')).to_be_disabled()

    # T11: Empty cart shows message and total ₹0
    expect(page.locator("#cart-container")).to_contain_text("empty")
    expect(page.locator("#summary-container")).to_contain_text("₹0")

    # T2: Category filter pills
    page.get_by_role("button", name="Seeds", exact=True).click()
    expect(page.locator(".product-card")).to_have_count(2)
    page.get_by_role("button", name="Fertilizer", exact=True).click()
    expect(page.locator(".product-card")).to_have_count(1)
    page.get_by_role("button", name="All", exact=True).click()
    expect(page.locator(".product-card")).to_have_count(3)

    # T4, T5, T7, T8: Add Wheat x2 + Urea x1
    page.locator('.add-to-cart-btn[data-product-id="1"]').click()
    page.locator('.add-to-cart-btn[data-product-id="1"]').click()
    page.locator('.add-to-cart-btn[data-product-id="2"]').click()
    expect(page.locator("#cart-count")).to_have_text("3 items")
    expect(page.locator("#summary-container")).to_contain_text("Seller A")
    expect(page.locator("#summary-container")).to_contain_text("₹1,000")
    expect(page.locator("#summary-container")).to_contain_text("Seller B")
    expect(page.locator("#summary-container")).to_contain_text("₹300")
    expect(page.locator("#summary-container")).to_contain_text("₹1,300")
    expect(page.locator("#summary-container")).to_contain_text("₹234")
    expect(page.locator("#summary-container")).to_contain_text("₹1,534")

    # T6: Urea stops at 5, Wheat stops at 10
    urea_inc = page.locator('.qty-btn[data-action="increase"][data-product-id="2"]')
    for _ in range(4):
        urea_inc.click()
    expect(urea_inc).to_be_disabled()
    expect(page.locator('.add-to-cart-btn[data-product-id="2"]')).to_be_disabled()

    wheat_inc = page.locator('.qty-btn[data-action="increase"][data-product-id="1"]')
    for _ in range(8):
        wheat_inc.click()
    expect(wheat_inc).to_be_disabled()

    # T5: Decreasing below 1 removes item
    urea_dec = page.locator('.qty-btn[data-action="decrease"][data-product-id="2"]')
    for _ in range(5):
        urea_dec.click()
    expect(page.locator('.cart-item[data-product-id="2"]')).to_have_count(0)

    # T12: No horizontal scroll at 375px mobile width or 1280px desktop width
    no_scroll_desktop = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert no_scroll_desktop is True
    page.set_viewport_size({"width": 375, "height": 812})
    no_scroll_mobile = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert no_scroll_mobile is True

    assert console_errors == []


def test_admin_t13_to_t17_t20_and_s5_xss(live_server, page):
    base = live_server["base_url"]
    admin = live_server["admin"]
    dialogs_triggered = []
    console_errors = []
    page.on("dialog", lambda d: (dialogs_triggered.append(d.message), d.dismiss()))
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

    # T13: Admin page shows login gate and hides admin data without login
    page.goto(f"{base}/admin")
    expect(page.locator("#login-view")).to_be_visible()
    expect(page.locator("#admin-view")).to_be_hidden()

    # T14: Wrong password rejected
    page.fill("#login-username", admin["username"])
    page.fill("#login-password", "WrongPassword123")
    page.get_by_role("button", name="Sign In").click()
    expect(page.locator("#login-error")).to_contain_text("Invalid username or password")

    # Valid login opens dashboard
    page.fill("#login-password", admin["password"])
    page.get_by_role("button", name="Sign In").click()
    expect(page.locator("#admin-view")).to_be_visible()
    expect(page.locator("#kpi-grid")).to_contain_text("3")

    # T15 + S5 XSS: Add product containing <script> tag; must render as literal text!
    xss_name = "<script>window.__xss=1;alert(1)</script> Rice Seeds"
    page.get_by_role("button", name="Products", exact=True).click()
    page.get_by_role("button", name="Add Product").click()
    page.fill("#product-name-input", xss_name)
    page.fill("#product-category-input", "Grains")
    page.fill("#product-price-input", "400")
    page.fill("#product-stock-input", "8")
    page.get_by_role("button", name="Save Product").click()
    expect(page.locator("#admin-products-body")).to_contain_text(xss_name)

    # Customer storefront shows the new product and renders XSS payload strictly as text
    page.goto(base)
    expect(page.locator("#product-grid")).to_contain_text(xss_name)
    assert page.evaluate("window.__xss === undefined") is True
    assert dialogs_triggered == []

    # T20: Place Order in browser reduces stock
    page.locator('.add-to-cart-btn[data-product-id="1"]').click()
    page.locator("#place-order-btn").click()
    expect(page.locator("#order-success")).to_contain_text("Order #1 placed")
    expect(page.locator('.product-card[data-product-id="1"]')).to_contain_text("In stock: 9")

    # T16 + T17: Admin edits price/stock, deletes product, old order still shows it
    page.goto(f"{base}/admin")
    page.get_by_role("button", name="Orders", exact=True).click()
    expect(page.locator("#admin-orders-body")).to_contain_text("#1")
    page.get_by_role("button", name="View").click()
    expect(page.locator("#order-detail-panel")).to_contain_text("Wheat Seeds")

    page.get_by_role("button", name="Products", exact=True).click()
    wheat_row = page.locator("#admin-products-body tr").filter(has_text="Wheat Seeds")
    wheat_row.get_by_role("button", name="Edit").click()
    page.fill("#product-price-input", "550")
    page.get_by_role("button", name="Save Product").click()
    expect(page.locator("#admin-products-body")).to_contain_text("₹550")

    wheat_row.get_by_role("button", name="Delete").click()
    expect(page.locator("#confirm-modal")).to_be_visible()
    page.locator("#confirm-yes-btn").click()
    expect(page.locator("#admin-products-body")).not_to_contain_text("Wheat Seeds")

    # Old order still displays deleted Wheat Seeds at ₹500
    page.get_by_role("button", name="Orders", exact=True).click()
    page.get_by_role("button", name="View").click()
    expect(page.locator("#order-detail-panel")).to_contain_text("Wheat Seeds (inactive)")
    expect(page.locator("#order-detail-panel")).to_contain_text("₹500")

    # T14: Logout returns to login screen and kills session
    page.get_by_role("button", name="Logout").click()
    expect(page.locator("#login-view")).to_be_visible()
    page.reload()
    expect(page.locator("#login-view")).to_be_visible()

    # Customer storefront no longer lists deleted Wheat Seeds
    page.goto(base)
    expect(page.locator("#product-grid")).not_to_contain_text("Wheat Seeds")
    assert dialogs_triggered == []
    # Note: zero unexpected console errors on normal storefront/admin navigation
    # (the intentional wrong-password 401 emits a browser resource message).
    non_auth_errors = [e for e in console_errors if "401" not in e]
    assert non_auth_errors == []
