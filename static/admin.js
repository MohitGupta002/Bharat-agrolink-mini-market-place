"use strict";

const adminState = {
  sellers: [],
  products: [],
  activeTab: "dashboard",
  pendingConfirm: null,
};

const loginView = document.getElementById("login-view");
const adminView = document.getElementById("admin-view");
const loginForm = document.getElementById("login-form");
const loginError = document.getElementById("login-error");
const adminUserPill = document.getElementById("admin-user-pill");
const logoutBtn = document.getElementById("logout-btn");
const adminFeedback = document.getElementById("admin-feedback");
const adminError = document.getElementById("admin-error");
const tabButtons = document.querySelectorAll(".tab-btn");
const kpiGrid = document.getElementById("kpi-grid");

const productSearch = document.getElementById("product-search");
const toggleProductFormBtn = document.getElementById("toggle-product-form-btn");
const productForm = document.getElementById("product-form");
const productFormTitle = document.getElementById("product-form-title");
const productIdInput = document.getElementById("product-id-input");
const productNameInput = document.getElementById("product-name-input");
const productCategoryInput = document.getElementById("product-category-input");
const productSellerInput = document.getElementById("product-seller-input");
const productPriceInput = document.getElementById("product-price-input");
const productStockInput = document.getElementById("product-stock-input");
const productImageInput = document.getElementById("product-image-input");
const cancelProductBtn = document.getElementById("cancel-product-btn");
const adminProductsBody = document.getElementById("admin-products-body");

const sellerForm = document.getElementById("seller-form");
const sellerIdInput = document.getElementById("seller-id-input");
const sellerNameInput = document.getElementById("seller-name-input");
const sellerSaveBtn = document.getElementById("seller-save-btn");
const sellerCancelBtn = document.getElementById("seller-cancel-btn");
const adminSellersBody = document.getElementById("admin-sellers-body");

const adminOrdersBody = document.getElementById("admin-orders-body");
const orderDetailPanel = document.getElementById("order-detail-panel");

const confirmModal = document.getElementById("confirm-modal");
const confirmMessage = document.getElementById("confirm-message");
const confirmYesBtn = document.getElementById("confirm-yes-btn");
const confirmNoBtn = document.getElementById("confirm-no-btn");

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

function clearAlerts() {
  adminFeedback.hidden = true;
  adminFeedback.textContent = "";
  adminError.hidden = true;
  adminError.textContent = "";
}

function showSuccess(msg) {
  adminError.hidden = true;
  adminFeedback.hidden = false;
  adminFeedback.textContent = msg;
}

function showError(msg) {
  adminFeedback.hidden = true;
  adminError.hidden = false;
  adminError.textContent = msg;
}

function showLogin() {
  loginView.hidden = false;
  adminView.hidden = true;
  adminUserPill.hidden = true;
  logoutBtn.hidden = true;
  clearAlerts();
}

function showAdmin(username) {
  loginView.hidden = true;
  adminView.hidden = false;
  adminUserPill.hidden = false;
  adminUserPill.textContent = username;
  logoutBtn.hidden = false;
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  if (res.status === 401 && url !== "/api/admin/login") {
    showLogin();
    throw new Error("Session expired. Please sign in again.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status}).`);
  }
  return data;
}

function askConfirm(message, onConfirm) {
  confirmMessage.textContent = message;
  adminState.pendingConfirm = onConfirm;
  confirmModal.hidden = false;
  confirmYesBtn.focus();
}

function closeConfirm() {
  confirmModal.hidden = true;
  adminState.pendingConfirm = null;
}

confirmNoBtn.addEventListener("click", closeConfirm);
confirmYesBtn.addEventListener("click", async () => {
  const action = adminState.pendingConfirm;
  closeConfirm();
  if (action) await action();
});

function switchTab(tabName) {
  adminState.activeTab = tabName;
  clearAlerts();
  tabButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  ["dashboard", "products", "sellers", "orders"].forEach((name) => {
    document.getElementById(`tab-${name}`).hidden = name !== tabName;
  });
  if (tabName === "dashboard") loadDashboard();
  if (tabName === "products") {
    loadSellers().then(() => loadProducts(productSearch.value));
  }
  if (tabName === "sellers") loadSellers();
  if (tabName === "orders") loadOrders();
}

tabButtons.forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

async function loadDashboard() {
  try {
    const data = await apiFetch("/api/admin/dashboard");
    kpiGrid.replaceChildren();
    const cards = [
      ["Total Products", String(data.totalProducts)],
      ["Out of Stock", String(data.outOfStock)],
      ["Low Stock (1–5)", String(data.lowStock)],
      ["Total Orders", String(data.totalOrders)],
      ["Total Sales", formatRupees(data.totalSales)],
    ];
    cards.forEach(([label, value]) => {
      const card = el("div", "kpi-card");
      card.appendChild(el("div", "kpi-label", label));
      card.appendChild(el("div", "kpi-value", value));
      kpiGrid.appendChild(card);
    });
  } catch (err) {
    showError(err.message);
  }
}

function populateSellerDropdown() {
  const current = productSellerInput.value;
  productSellerInput.replaceChildren();
  adminState.sellers.forEach((seller) => {
    const opt = document.createElement("option");
    opt.value = String(seller.id);
    opt.textContent = seller.name;
    productSellerInput.appendChild(opt);
  });
  if (current) productSellerInput.value = current;
}

function resetProductForm() {
  productForm.reset();
  productIdInput.value = "";
  productFormTitle.textContent = "Add Product";
  productForm.hidden = true;
}

async function loadProducts(search = "") {
  try {
    const url = search.trim()
      ? `/api/admin/products?search=${encodeURIComponent(search.trim())}`
      : "/api/admin/products";
    adminState.products = await apiFetch(url);
    renderProductsTable();
  } catch (err) {
    showError(err.message);
  }
}

function renderProductsTable() {
  adminProductsBody.replaceChildren();
  if (adminState.products.length === 0) {
    const tr = document.createElement("tr");
    const td = el("td", "muted-text", "No products found.");
    td.colSpan = 7;
    tr.appendChild(td);
    adminProductsBody.appendChild(tr);
    return;
  }

  adminState.products.forEach((product) => {
    const tr = document.createElement("tr");

    const imgTd = document.createElement("td");
    const img = document.createElement("img");
    img.className = "table-thumb";
    img.src = safeImageUrl(product.image);
    img.alt = product.name;
    imgTd.appendChild(img);

    const actionsTd = document.createElement("td");
    const actions = el("div", "action-group");

    const editBtn = el("button", "btn-secondary btn-compact", "Edit");
    editBtn.type = "button";
    editBtn.addEventListener("click", () => {
      populateSellerDropdown();
      productIdInput.value = String(product.id);
      productNameInput.value = product.name;
      productCategoryInput.value = product.category;
      productSellerInput.value = String(product.sellerId);
      productPriceInput.value = String(product.price);
      productStockInput.value = String(product.stock);
      productImageInput.value = "";
      productFormTitle.textContent = `Edit Product #${product.id}`;
      productForm.hidden = false;
      productNameInput.focus();
    });

    const delBtn = el("button", "btn-danger btn-compact", "Delete");
    delBtn.type = "button";
    delBtn.addEventListener("click", () => {
      askConfirm(
        `Mark "${product.name}" inactive? Old orders will still show it.`,
        async () => {
          try {
            await apiFetch(`/api/admin/products/${product.id}`, { method: "DELETE" });
            showSuccess(`Product "${product.name}" deleted.`);
            await loadProducts(productSearch.value);
            await loadDashboard();
          } catch (err) {
            showError(err.message);
          }
        }
      );
    });

    actions.appendChild(editBtn);
    actions.appendChild(delBtn);
    actionsTd.appendChild(actions);

    tr.appendChild(imgTd);
    tr.appendChild(el("td", "", product.name));
    tr.appendChild(el("td", "", product.seller));
    tr.appendChild(el("td", "", product.category));
    tr.appendChild(el("td", "", formatRupees(product.price)));
    tr.appendChild(el("td", "", String(product.stock)));
    tr.appendChild(actionsTd);
    adminProductsBody.appendChild(tr);
  });
}

async function loadSellers() {
  try {
    adminState.sellers = await apiFetch("/api/admin/sellers");
    populateSellerDropdown();
    renderSellersTable();
  } catch (err) {
    showError(err.message);
  }
}

function renderSellersTable() {
  adminSellersBody.replaceChildren();
  adminState.sellers.forEach((seller) => {
    const tr = document.createElement("tr");
    const actionsTd = document.createElement("td");
    const actions = el("div", "action-group");

    const editBtn = el("button", "btn-secondary btn-compact", "Edit");
    editBtn.type = "button";
    editBtn.addEventListener("click", () => {
      sellerIdInput.value = String(seller.id);
      sellerNameInput.value = seller.name;
      sellerSaveBtn.textContent = "Update Seller";
      sellerCancelBtn.hidden = false;
      sellerNameInput.focus();
    });

    const delBtn = el("button", "btn-danger btn-compact", "Delete");
    delBtn.type = "button";
    delBtn.addEventListener("click", () => {
      askConfirm(`Delete seller "${seller.name}"?`, async () => {
        try {
          await apiFetch(`/api/admin/sellers/${seller.id}`, { method: "DELETE" });
          showSuccess(`Seller "${seller.name}" deleted.`);
          await loadSellers();
        } catch (err) {
          showError(err.message);
        }
      });
    });

    actions.appendChild(editBtn);
    actions.appendChild(delBtn);
    actionsTd.appendChild(actions);

    tr.appendChild(el("td", "", String(seller.id)));
    tr.appendChild(el("td", "", seller.name));
    tr.appendChild(el("td", "", String(seller.productCount)));
    tr.appendChild(actionsTd);
    adminSellersBody.appendChild(tr);
  });
}

async function loadOrders() {
  try {
    const orders = await apiFetch("/api/admin/orders");
    adminOrdersBody.replaceChildren();
    if (orders.length === 0) {
      const tr = document.createElement("tr");
      const td = el("td", "muted-text", "No orders placed yet.");
      td.colSpan = 5;
      tr.appendChild(td);
      adminOrdersBody.appendChild(tr);
      return;
    }

    orders.forEach((order) => {
      const tr = document.createElement("tr");
      const created = new Date(order.createdAt).toLocaleString("en-IN");
      const actionTd = document.createElement("td");
      const viewBtn = el("button", "btn-secondary btn-compact", "View");
      viewBtn.type = "button";
      viewBtn.addEventListener("click", () => loadOrderDetail(order.id));
      actionTd.appendChild(viewBtn);

      tr.appendChild(el("td", "", `#${order.id}`));
      tr.appendChild(el("td", "", created));
      tr.appendChild(el("td", "", String(order.itemCount)));
      tr.appendChild(el("td", "", formatRupees(order.total)));
      tr.appendChild(actionTd);
      adminOrdersBody.appendChild(tr);
    });
  } catch (err) {
    showError(err.message);
  }
}

async function loadOrderDetail(orderId) {
  try {
    const detail = await apiFetch(`/api/admin/orders/${orderId}`);
    orderDetailPanel.replaceChildren();
    orderDetailPanel.appendChild(el("h3", "", `Order #${detail.id}`));
    orderDetailPanel.appendChild(
      el("p", "muted-text", new Date(detail.createdAt).toLocaleString("en-IN"))
    );

    detail.items.forEach((item) => {
      const row = el("div", "order-detail-item");
      const suffix = item.productActive ? "" : " (inactive)";
      row.appendChild(
        el(
          "span",
          "",
          `${item.name}${suffix} · ${item.seller} × ${item.quantity} @ ${formatRupees(item.unitPrice)}`
        )
      );
      row.appendChild(el("span", "", formatRupees(item.lineTotal)));
      orderDetailPanel.appendChild(row);
    });

    const totals = el("div", "totals");
    const subRow = el("div", "totals-row");
    subRow.appendChild(el("span", "", "Subtotal"));
    subRow.appendChild(el("span", "", formatRupees(detail.subtotal)));
    const gstRow = el("div", "totals-row");
    gstRow.appendChild(el("span", "", "GST (18%)"));
    gstRow.appendChild(el("span", "", formatRupees(detail.gst)));
    const totalRow = el("div", "totals-row grand-total");
    totalRow.appendChild(el("span", "", "Total"));
    totalRow.appendChild(el("span", "", formatRupees(detail.total)));

    totals.appendChild(subRow);
    totals.appendChild(gstRow);
    totals.appendChild(totalRow);
    orderDetailPanel.appendChild(totals);
  } catch (err) {
    showError(err.message);
  }
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginError.hidden = true;
  try {
    const data = await apiFetch("/api/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.getElementById("login-username").value,
        password: document.getElementById("login-password").value,
      }),
    });
    loginForm.reset();
    showAdmin(data.username);
    switchTab("dashboard");
  } catch (err) {
    loginError.hidden = false;
    loginError.textContent = err.message;
  }
});

logoutBtn.addEventListener("click", async () => {
  try {
    await apiFetch("/api/admin/logout", { method: "POST" });
  } catch {
    // Clear UI regardless.
  }
  showLogin();
});

toggleProductFormBtn.addEventListener("click", () => {
  populateSellerDropdown();
  if (productForm.hidden || productIdInput.value) {
    productForm.reset();
    productIdInput.value = "";
    productFormTitle.textContent = "Add Product";
    productForm.hidden = false;
    productNameInput.focus();
  } else {
    productForm.hidden = true;
  }
});

cancelProductBtn.addEventListener("click", resetProductForm);

productSearch.addEventListener("input", () => {
  loadProducts(productSearch.value);
});

productForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearAlerts();
  const formData = new FormData();
  formData.append("name", productNameInput.value);
  formData.append("category", productCategoryInput.value);
  formData.append("sellerId", productSellerInput.value);
  formData.append("price", productPriceInput.value);
  formData.append("stock", productStockInput.value);
  if (productImageInput.files && productImageInput.files.length > 0) {
    formData.append("image", productImageInput.files[0]);
  }

  const editId = productIdInput.value;
  const url = editId ? `/api/admin/products/${editId}` : "/api/admin/products";
  const method = editId ? "PUT" : "POST";

  try {
    await apiFetch(url, { method, body: formData });
    showSuccess(editId ? "Product updated." : "Product created.");
    resetProductForm();
    await loadProducts(productSearch.value);
    await loadDashboard();
  } catch (err) {
    showError(err.message);
  }
});

sellerCancelBtn.addEventListener("click", () => {
  sellerIdInput.value = "";
  sellerNameInput.value = "";
  sellerSaveBtn.textContent = "Add Seller";
  sellerCancelBtn.hidden = true;
});

sellerForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearAlerts();
  const editId = sellerIdInput.value;
  const url = editId ? `/api/admin/sellers/${editId}` : "/api/admin/sellers";
  const method = editId ? "PUT" : "POST";
  try {
    await apiFetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: sellerNameInput.value }),
    });
    showSuccess(editId ? "Seller updated." : "Seller added.");
    sellerIdInput.value = "";
    sellerNameInput.value = "";
    sellerSaveBtn.textContent = "Add Seller";
    sellerCancelBtn.hidden = true;
    await loadSellers();
  } catch (err) {
    showError(err.message);
  }
});

async function init() {
  try {
    const me = await fetch("/api/admin/me");
    if (me.ok) {
      const data = await me.json();
      showAdmin(data.username);
      switchTab("dashboard");
      return;
    }
  } catch {
    // Fall back to login view.
  }
  showLogin();
}

init();
