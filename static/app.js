"use strict";

const state = {
  products: [],
  productsById: {},
  categories: [],
  activeCategory: "",
  cart: {},
};

const filterBar = document.getElementById("filter-bar");
const productGrid = document.getElementById("product-grid");
const catalogCount = document.getElementById("catalog-count");
const catalogStatus = document.getElementById("catalog-status");
const cartContainer = document.getElementById("cart-container");
const cartCount = document.getElementById("cart-count");
const headerCartBadge = document.getElementById("header-cart-badge");
const summaryContainer = document.getElementById("summary-container");
const summaryError = document.getElementById("summary-error");
const orderSuccess = document.getElementById("order-success");
const placeOrderBtn = document.getElementById("place-order-btn");

let summaryRequestId = 0;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatRupees(amount) {
  return `₹${Number(amount).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

function safeImageUrl(url) {
  if (typeof url === "string" && (url.startsWith("/static/") || url.startsWith("/api/uploads/"))) {
    return url;
  }
  return "/static/images/placeholder.svg";
}

function cartItemsPayload() {
  return Object.entries(state.cart).map(([productId, quantity]) => ({
    productId: Number(productId),
    quantity,
  }));
}

async function loadCategories() {
  try {
    const res = await fetch("/api/categories");
    if (!res.ok) return;
    state.categories = await res.json();
    renderFilters();
  } catch {
    // Keep existing filters if transient error occurs.
  }
}

function renderFilters() {
  filterBar.replaceChildren();
  const options = ["", ...state.categories];
  options.forEach((category) => {
    const btn = el("button", "filter-btn", category || "All");
    btn.type = "button";
    btn.dataset.category = category;
    if (category === state.activeCategory) {
      btn.classList.add("active");
    }
    btn.addEventListener("click", () => {
      state.activeCategory = category;
      renderFilters();
      loadProducts(category);
    });
    filterBar.appendChild(btn);
  });
}

async function loadProducts(category = state.activeCategory) {
  state.activeCategory = category;
  catalogStatus.hidden = false;
  catalogStatus.textContent = "Loading products...";

  const url = category
    ? `/api/products?category=${encodeURIComponent(category)}`
    : "/api/products";

  try {
    const res = await fetch(url);
    if (!res.ok) {
      throw new Error(`Failed to load products (${res.status})`);
    }
    const products = await res.json();
    state.products = products;
    products.forEach((product) => {
      state.productsById[product.id] = product;
    });
    catalogStatus.hidden = true;
    renderProducts();
  } catch (err) {
    productGrid.replaceChildren();
    catalogCount.textContent = "";
    catalogStatus.textContent = err.message;
  }
}

function renderProducts() {
  const count = state.products.length;
  const label = count === 1 ? "1 product" : `${count} products`;
  catalogCount.textContent = state.activeCategory
    ? `${label} in ${state.activeCategory}`
    : label;

  productGrid.replaceChildren();
  if (count === 0) {
    productGrid.appendChild(el("p", "empty-state", "No products found in this category."));
    return;
  }

  state.products.forEach((product) => {
    const outOfStock = product.stock === 0;
    const lowStock = !outOfStock && product.stock <= 5;
    const inCart = state.cart[product.id] || 0;
    const atMaxStock = !outOfStock && inCart >= product.stock;

    const card = el("article", "product-card");
    card.dataset.productId = String(product.id);

    const media = el("div", "product-media");
    const img = document.createElement("img");
    img.src = safeImageUrl(product.image);
    img.alt = product.name;
    media.appendChild(img);
    media.appendChild(el("span", "category-tag", product.category));

    const body = el("div", "product-body");
    body.appendChild(el("div", "seller-label", product.seller));
    body.appendChild(el("h3", "product-name", product.name));

    const priceRow = el("div", "price-stock-row");
    priceRow.appendChild(el("div", "product-price", formatRupees(product.price)));

    let badgeClass = "stock-pill";
    let badgeText = `In stock: ${product.stock}`;
    if (outOfStock) {
      badgeClass = "stock-pill out";
      badgeText = "Out of stock";
    } else if (lowStock) {
      badgeClass = "stock-pill low";
      badgeText = `Low stock: ${product.stock}`;
    }
    priceRow.appendChild(el("span", badgeClass, badgeText));
    body.appendChild(priceRow);

    const buttonText = outOfStock
      ? "Out of Stock"
      : atMaxStock
        ? "Max Stock in Cart"
        : "Add to Cart";
    const addBtn = el("button", "btn-primary add-to-cart-btn", buttonText);
    addBtn.type = "button";
    addBtn.dataset.productId = String(product.id);
    addBtn.disabled = outOfStock || atMaxStock;
    addBtn.addEventListener("click", () => addToCart(product.id));
    body.appendChild(addBtn);

    card.appendChild(media);
    card.appendChild(body);
    productGrid.appendChild(card);
  });
}

function renderCart() {
  const entries = Object.entries(state.cart);
  const totalUnits = entries.reduce((sum, [, qty]) => sum + qty, 0);
  cartCount.textContent = totalUnits === 1 ? "1 item" : `${totalUnits} items`;
  headerCartBadge.textContent = `Cart: ${totalUnits}`;
  placeOrderBtn.disabled = entries.length === 0;

  cartContainer.replaceChildren();
  if (entries.length === 0) {
    cartContainer.appendChild(
      el("p", "empty-state", "Your cart is empty. Add products to get started.")
    );
    return;
  }

  const list = el("ul", "cart-list");
  entries.forEach(([idStr, qty]) => {
    const product = state.productsById[Number(idStr)];
    if (!product) return;

    const li = el("li", "cart-item");
    li.dataset.productId = String(product.id);

    const info = el("div", "cart-item-info");
    const thumb = document.createElement("img");
    thumb.className = "cart-thumb";
    thumb.src = safeImageUrl(product.image);
    thumb.alt = "";
    const textBox = el("div");
    textBox.appendChild(el("div", "cart-item-title", product.name));
    textBox.appendChild(
      el("div", "cart-item-sub", `${product.seller} · ${formatRupees(product.price)} each`)
    );
    info.appendChild(thumb);
    info.appendChild(textBox);

    const controls = el("div", "qty-controls");
    const decBtn = el("button", "qty-btn", "−");
    decBtn.type = "button";
    decBtn.dataset.action = "decrease";
    decBtn.dataset.productId = String(product.id);
    decBtn.setAttribute("aria-label", `Decrease quantity of ${product.name}`);
    decBtn.addEventListener("click", () => updateCartQuantity(product.id, -1));

    const val = el("span", "qty-value", String(qty));

    const incBtn = el("button", "qty-btn", "+");
    incBtn.type = "button";
    incBtn.dataset.action = "increase";
    incBtn.dataset.productId = String(product.id);
    incBtn.setAttribute("aria-label", `Increase quantity of ${product.name}`);
    incBtn.disabled = qty >= product.stock;
    incBtn.addEventListener("click", () => updateCartQuantity(product.id, 1));

    controls.appendChild(decBtn);
    controls.appendChild(val);
    controls.appendChild(incBtn);

    li.appendChild(info);
    li.appendChild(controls);
    list.appendChild(li);
  });

  cartContainer.appendChild(list);
}

function renderEmptySummary() {
  summaryError.hidden = true;
  summaryError.textContent = "";
  summaryContainer.replaceChildren();
  summaryContainer.appendChild(el("p", "empty-state", "No items selected."));
  const row = el("div", "totals-row grand-total");
  row.appendChild(el("span", "", "Total"));
  row.appendChild(el("span", "", "₹0"));
  summaryContainer.appendChild(row);
}

function renderSummary(summary) {
  summaryError.hidden = true;
  summaryError.textContent = "";
  summaryContainer.replaceChildren();

  if (!summary.groups || summary.groups.length === 0) {
    renderEmptySummary();
    return;
  }

  summary.groups.forEach((group) => {
    const box = el("div", "seller-group");
    box.dataset.sellerId = String(group.sellerId);

    const header = el("div", "seller-group-header");
    header.appendChild(el("span", "", group.seller));
    header.appendChild(el("span", "", formatRupees(group.subtotal)));
    box.appendChild(header);

    group.items.forEach((item) => {
      const line = el("div", "seller-line");
      line.appendChild(el("span", "", `${item.name} × ${item.quantity}`));
      line.appendChild(el("span", "", formatRupees(item.lineTotal)));
      box.appendChild(line);
    });
    summaryContainer.appendChild(box);
  });

  const totals = el("div", "totals");
  const gstPercent = Math.round(summary.gstRate * 100);

  const subRow = el("div", "totals-row");
  subRow.appendChild(el("span", "", "Subtotal"));
  subRow.appendChild(el("span", "", formatRupees(summary.subtotal)));

  const gstRow = el("div", "totals-row");
  gstRow.appendChild(el("span", "", `GST (${gstPercent}%)`));
  gstRow.appendChild(el("span", "", formatRupees(summary.gst)));

  const grandRow = el("div", "totals-row grand-total");
  grandRow.appendChild(el("span", "", "Total"));
  grandRow.appendChild(el("span", "", formatRupees(summary.total)));

  totals.appendChild(subRow);
  totals.appendChild(gstRow);
  totals.appendChild(grandRow);
  summaryContainer.appendChild(totals);
}

async function refreshSummary() {
  const items = cartItemsPayload();
  const requestId = ++summaryRequestId;

  if (items.length === 0) {
    renderEmptySummary();
    return;
  }

  try {
    const res = await fetch("/api/orders/calculate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    if (requestId !== summaryRequestId) return;

    const data = await res.json();
    if (!res.ok) {
      summaryError.hidden = false;
      summaryError.textContent = data.detail || "Could not calculate order summary.";
      return;
    }
    renderSummary(data);
  } catch {
    if (requestId !== summaryRequestId) return;
    summaryError.hidden = false;
    summaryError.textContent = "Unable to reach the server to calculate totals.";
  }
}

async function placeOrder() {
  const items = cartItemsPayload();
  if (items.length === 0) return;

  orderSuccess.hidden = true;
  summaryError.hidden = true;
  placeOrderBtn.disabled = true;

  try {
    const res = await fetch("/api/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    const data = await res.json();
    if (!res.ok) {
      summaryError.hidden = false;
      summaryError.textContent = data.detail || "Could not place order.";
      placeOrderBtn.disabled = false;
      return;
    }

    state.cart = {};
    orderSuccess.hidden = false;
    orderSuccess.textContent = `Order #${data.id} placed for ${formatRupees(data.total)}.`;
    renderCart();
    renderEmptySummary();
    await loadCategories();
    await loadProducts(state.activeCategory);
  } catch {
    summaryError.hidden = false;
    summaryError.textContent = "Unable to reach the server to place order.";
    placeOrderBtn.disabled = false;
  }
}

function addToCart(productId) {
  const product = state.productsById[productId];
  if (!product || product.stock === 0) return;
  const current = state.cart[productId] || 0;
  if (current >= product.stock) return;
  orderSuccess.hidden = true;
  state.cart[productId] = current + 1;
  renderProducts();
  renderCart();
  refreshSummary();
}

function updateCartQuantity(productId, delta) {
  const product = state.productsById[productId];
  const current = state.cart[productId] || 0;
  if (!product || current === 0) return;
  orderSuccess.hidden = true;
  const next = current + delta;
  if (next < 1) {
    delete state.cart[productId];
  } else if (next > product.stock) {
    state.cart[productId] = product.stock;
  } else {
    state.cart[productId] = next;
  }
  renderProducts();
  renderCart();
  refreshSummary();
}

placeOrderBtn.addEventListener("click", placeOrder);

renderCart();
renderEmptySummary();
loadCategories();
loadProducts("");
