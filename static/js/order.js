/* Logic giao diện Khách hàng quét QR tại bàn */

const state = {
  tableCode: '',
  settings: {},
  categories: [],
  items: [],
  toppings: [],
  selectedCatId: 'all',
  tableDetail: null,
  cart: [],
  draftItem: null,
  sse: null,
};

const SUGAR_OPTIONS = ['100% (Bình thường)', '70% (Ít ngọt)', '50% (Vừa)', '30% (Ít đường)', '0% (Không đường)'];
const ICE_OPTIONS = ['Đá bình thường', 'Ít đá', 'Không đá', 'Để đá riêng'];

function resolveTableCodeFromUrl() {
  const params = new URLSearchParams(window.location.search);
  const qTable = params.get('table');
  if (qTable) return qTable.trim();
  const m = window.location.pathname.match(/^\/t\/([^/]+)/);
  return m ? decodeURIComponent(m[1]) : '';
}

function cartStorageKey() {
  return `cafe_qr_cart_${state.tableCode}`;
}

function loadCart() {
  try {
    const raw = localStorage.getItem(cartStorageKey());
    state.cart = raw ? JSON.parse(raw) : [];
  } catch {
    state.cart = [];
  }
}

function saveCart() {
  localStorage.setItem(cartStorageKey(), JSON.stringify(state.cart));
  renderStickyCart();
}

function closeModal(id) {
  document.getElementById(id).classList.add('hidden');
}

function openModal(id) {
  document.getElementById(id).classList.remove('hidden');
}

async function initOrderPage() {
  state.tableCode = resolveTableCodeFromUrl();
  if (!state.tableCode) {
    document.getElementById('invalidTableBox').classList.remove('hidden');
    return;
  }

  try {
    const data = await apiFetch(`/api/public/bootstrap?table=${encodeURIComponent(state.tableCode)}`);
    state.settings = data.settings || {};
    state.categories = (data.menu && data.menu.categories) || [];
    state.items = (data.menu && data.menu.items) || [];
    state.toppings = (data.menu && data.menu.toppings) || [];
    state.tableDetail = data.table_detail;

    if (!state.tableDetail || !state.tableDetail.table) {
      document.getElementById('invalidTableBox').classList.remove('hidden');
      return;
    }

    document.getElementById('shopName').textContent = state.settings.shop_name || 'Quán Cafe QR';
    document.getElementById('shopSubtitle').textContent = state.settings.shop_subtitle || 'Menu QR tại bàn';
    document.title = `${state.tableDetail.table.name} - ${state.settings.shop_name || 'Menu QR'}`;

    if (state.settings.wifi_name || state.settings.wifi_password) {
      document.getElementById('wifiBtn').classList.remove('hidden');
    }

    document.getElementById('mainContent').classList.remove('hidden');
    loadCart();
    renderTableBanner();
    renderCategories();
    renderMenu();
    renderStickyCart();
    connectTableEvents();
  } catch (err) {
    showToast('Không tải được thực đơn: ' + err.message, 'error');
  }
}

function connectTableEvents() {
  if (state.sse) state.sse.close();
  const es = new EventSource(`/api/public/table/${encodeURIComponent(state.tableCode)}/events`);
  const refresh = async () => {
    try {
      const detail = await apiFetch(`/api/public/table/${encodeURIComponent(state.tableCode)}`);
      state.tableDetail = detail;
      renderTableBanner();
      if (!document.getElementById('billModal').classList.contains('hidden')) {
        renderBillModalBody();
      }
    } catch {}
  };
  es.addEventListener('connected', refresh);
  es.addEventListener('new_order', refresh);
  es.addEventListener('staff_order', refresh);
  es.addEventListener('order_updated', refresh);
  es.addEventListener('session_updated', refresh);
  es.addEventListener('table_checked_out', () => {
    showToast('Cảm ơn quý khách! Hóa đơn bàn đã được thanh toán.', 'success', 5000);
    refresh();
  });
  es.addEventListener('table_moved', refresh);
  state.sse = es;
}

function renderTableBanner() {
  const detail = state.tableDetail;
  if (!detail || !detail.table) return;
  document.getElementById('tableNameLabel').textContent = detail.table.name;
  document.getElementById('tableAreaLabel').textContent = detail.table.area || '';

  const sess = detail.session;
  const total = sess ? Number(sess.total_amount || 0) : 0;
  document.getElementById('bannerTotal').textContent = formatVND(total);

  const liveCard = document.getElementById('liveOrderCard');
  const orders = detail.orders || [];
  if (sess && orders.length > 0) {
    liveCard.classList.remove('hidden');
    let itemCount = 0;
    let pending = 0;
    let preparing = 0;
    let served = 0;
    orders.forEach(o => {
      (o.items || []).forEach(it => {
        if (it.status === 'cancelled') return;
        itemCount += it.quantity;
        if (it.status === 'pending') pending += it.quantity;
        else if (it.status === 'preparing') preparing += it.quantity;
        else if (it.status === 'served') served += it.quantity;
      });
    });
    const parts = [];
    if (pending) parts.push(`${pending} chờ xác nhận`);
    if (preparing) parts.push(`${preparing} đang pha chế`);
    if (served) parts.push(`${served} đã lên món`);
    document.getElementById('liveOrderSummary').textContent = `${itemCount} món • ${parts.join(', ') || 'Đã gọi'}`;
  } else {
    liveCard.classList.add('hidden');
  }
}

function renderCategories() {
  const wrap = document.getElementById('categoryPills');
  const pills = [{ id: 'all', name: 'Tất cả', icon: '✨' }, ...state.categories];
  wrap.innerHTML = pills.map(c => `
    <button class="cat-pill ${String(state.selectedCatId) === String(c.id) ? 'active' : ''}"
            onclick="selectCategory('${c.id}')">
      ${escapeHtml(c.icon)} ${escapeHtml(c.name)}
    </button>
  `).join('');
}

function selectCategory(catId) {
  state.selectedCatId = catId;
  renderCategories();
  renderMenu();
}

function categoryIcon(catId) {
  const cat = state.categories.find(c => c.id === catId);
  return cat ? cat.icon : '☕';
}

function renderMenu() {
  const q = (document.getElementById('menuSearchInput').value || '').trim().toLowerCase();
  const filtered = state.items.filter(it => {
    if (state.selectedCatId !== 'all' && String(it.category_id) !== String(state.selectedCatId)) return false;
    if (q && !it.name.toLowerCase().includes(q) && !(it.description || '').toLowerCase().includes(q)) return false;
    return true;
  });

  const list = document.getElementById('menuList');
  if (filtered.length === 0) {
    list.innerHTML = `<div class="card" style="text-align:center; color:var(--text-muted);">Không tìm thấy món phù hợp.</div>`;
    return;
  }

  list.innerHTML = filtered.map(it => {
    const thumb = it.image_url
      ? `<img src="${escapeHtml(it.image_url)}" alt="${escapeHtml(it.name)}" />`
      : `<span>${escapeHtml(categoryIcon(it.category_id))}</span>`;
    const actionBtn = it.is_available
      ? `<button class="add-circle-btn" aria-label="Chọn món">+</button>`
      : `<span class="badge badge-danger">Tạm hết</span>`;
    return `
      <div class="menu-card ${it.is_available ? '' : 'sold-out'}" ${it.is_available ? `onclick="openItemModal(${it.id})"` : ''}>
        <div class="menu-thumb">${thumb}</div>
        <div class="menu-info">
          <div class="menu-name">${escapeHtml(it.name)}</div>
          <div class="menu-desc">${escapeHtml(it.description || '')}</div>
          <div class="menu-bottom">
            <div class="menu-price">${formatVND(it.price)}</div>
            ${actionBtn}
          </div>
        </div>
      </div>
    `;
  }).join('');
}

function openItemModal(itemId) {
  const item = state.items.find(x => x.id === itemId);
  if (!item || !item.is_available) return;

  const defaultSize = (item.has_size && item.sizes && item.sizes.length) ? item.sizes[0].name : '';
  state.draftItem = {
    item,
    size_name: defaultSize,
    sugar_level: item.has_ice_sugar ? SUGAR_OPTIONS[0] : '',
    ice_level: item.has_ice_sugar ? ICE_OPTIONS[0] : '',
    topping_ids: [],
    quantity: 1,
    note: '',
  };
  document.getElementById('itemModalTitle').textContent = item.name;
  renderItemModalBody();
  openModal('itemModal');
}

function computeDraftUnitPrice() {
  const d = state.draftItem;
  if (!d) return 0;
  let unit = Number(d.item.price || 0);
  if (d.item.has_size && d.item.sizes) {
    const s = d.item.sizes.find(sz => sz.name === d.size_name);
    if (s) unit += Number(s.price_delta || 0);
  }
  if (d.item.allow_toppings && d.topping_ids.length) {
    d.topping_ids.forEach(tid => {
      const top = state.toppings.find(t => t.id === tid);
      if (top) unit += Number(top.price || 0);
    });
  }
  return Math.max(0, unit);
}

function renderItemModalBody() {
  const d = state.draftItem;
  const item = d.item;
  const unitPrice = computeDraftUnitPrice();
  const total = unitPrice * d.quantity;

  let html = '';
  if (item.description) {
    html += `<p style="margin:0 0 12px; color:var(--text-muted); font-size:13.5px;">${escapeHtml(item.description)}</p>`;
  }

  if (item.has_size && item.sizes && item.sizes.length) {
    html += `<div class="form-group"><div class="form-label">Chọn Size</div><div class="chip-grid">`;
    html += item.sizes.map((s, idx) => {
      const deltaText = s.price_delta > 0 ? ` (+${formatVND(s.price_delta)})` : s.price_delta < 0 ? ` (${formatVND(s.price_delta)})` : '';
      return `<button class="choice-chip ${d.size_name === s.name ? 'selected' : ''}" onclick="setDraftSize(${idx})">Size ${escapeHtml(s.name)}${deltaText}</button>`;
    }).join('');
    html += `</div></div>`;
  }

  if (item.has_ice_sugar) {
    html += `<div class="form-group"><div class="form-label">Mức đường</div><div class="chip-grid">`;
    html += SUGAR_OPTIONS.map((opt, idx) => `
      <button class="choice-chip ${d.sugar_level === opt ? 'selected' : ''}" onclick="setDraftSugar(${idx})">${escapeHtml(opt)}</button>
    `).join('');
    html += `</div></div>`;

    html += `<div class="form-group"><div class="form-label">Mức đá</div><div class="chip-grid">`;
    html += ICE_OPTIONS.map((opt, idx) => `
      <button class="choice-chip ${d.ice_level === opt ? 'selected' : ''}" onclick="setDraftIce(${idx})">${escapeHtml(opt)}</button>
    `).join('');
    html += `</div></div>`;
  }

  const availToppings = state.toppings.filter(t => t.is_available);
  if (item.allow_toppings && availToppings.length) {
    html += `<div class="form-group"><div class="form-label">Thêm Topping</div><div class="chip-grid">`;
    html += availToppings.map(t => {
      const active = d.topping_ids.includes(t.id);
      return `<button class="choice-chip ${active ? 'selected' : ''}" onclick="toggleDraftTopping(${t.id})">${active ? '✓ ' : '+ '}${escapeHtml(t.name)} (+${formatVND(t.price)})</button>`;
    }).join('');
    html += `</div></div>`;
  }

  html += `
    <div class="form-group">
      <label class="form-label">Ghi chú cho món này (tùy chọn)</label>
      <input type="text" class="input" id="draftNoteInput" value="${escapeHtml(d.note)}"
             placeholder="Ví dụ: Ít sữa, không trân châu..." oninput="state.draftItem.note = this.value" />
    </div>
    <div style="display:flex; align-items:center; justify-content:space-between; gap:12px; margin-top:16px;">
      <div style="display:flex; align-items:center; gap:10px; background:var(--surface-alt); padding:6px 10px; border-radius:12px;">
        <button class="btn btn-sm btn-outline" onclick="changeDraftQty(-1)">−</button>
        <strong style="min-width:22px; text-align:center;">${d.quantity}</strong>
        <button class="btn btn-sm btn-outline" onclick="changeDraftQty(1)">+</button>
      </div>
      <button class="btn btn-primary btn-lg" style="flex:1;" onclick="addDraftToCart()">
        Thêm vào giỏ • ${formatVND(total)}
      </button>
    </div>
  `;
  document.getElementById('itemModalBody').innerHTML = html;
}

function setDraftSize(idx) {
  const s = state.draftItem.item.sizes[idx];
  if (s) state.draftItem.size_name = s.name;
  renderItemModalBody();
}
function setDraftSugar(idx) { state.draftItem.sugar_level = SUGAR_OPTIONS[idx] || ''; renderItemModalBody(); }
function setDraftIce(idx) { state.draftItem.ice_level = ICE_OPTIONS[idx] || ''; renderItemModalBody(); }
function changeDraftQty(delta) {
  state.draftItem.quantity = Math.max(1, Math.min(50, state.draftItem.quantity + delta));
  renderItemModalBody();
}
function toggleDraftTopping(tid) {
  const arr = state.draftItem.topping_ids;
  const idx = arr.indexOf(tid);
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(tid);
  renderItemModalBody();
}

function addDraftToCart() {
  const d = state.draftItem;
  const unitPrice = computeDraftUnitPrice();
  const toppingObjects = d.topping_ids.map(tid => state.toppings.find(t => t.id === tid)).filter(Boolean);
  const key = JSON.stringify({
    id: d.item.id,
    size: d.size_name,
    sugar: d.sugar_level,
    ice: d.ice_level,
    tops: [...d.topping_ids].sort(),
    note: d.note.trim(),
  });
  const existing = state.cart.find(c => c.key === key);
  if (existing) {
    existing.quantity += d.quantity;
  } else {
    state.cart.push({
      key,
      menu_item_id: d.item.id,
      name: d.item.name,
      unit_price: unitPrice,
      quantity: d.quantity,
      size_name: d.size_name,
      sugar_level: d.sugar_level,
      ice_level: d.ice_level,
      topping_ids: [...d.topping_ids],
      toppings: toppingObjects,
      note: d.note.trim(),
    });
  }
  saveCart();
  closeModal('itemModal');
  showToast(`Đã thêm ${d.quantity}x ${d.item.name} vào giỏ`, 'success');
}

function renderStickyCart() {
  const bar = document.getElementById('stickyCartBar');
  const count = state.cart.reduce((s, c) => s + c.quantity, 0);
  const total = state.cart.reduce((s, c) => s + c.unit_price * c.quantity, 0);
  if (count === 0) {
    bar.classList.add('hidden');
  } else {
    bar.classList.remove('hidden');
    document.getElementById('cartCount').textContent = count;
    document.getElementById('cartTotalLabel').textContent = formatVND(total);
  }
}

function openCartModal() {
  renderCartModalBody();
  openModal('cartModal');
}

function renderCartModalBody() {
  const body = document.getElementById('cartModalBody');
  if (state.cart.length === 0) {
    body.innerHTML = `<p style="text-align:center; color:var(--text-muted); padding:20px 0;">Giỏ hàng đang trống.</p>`;
    return;
  }
  const total = state.cart.reduce((s, c) => s + c.unit_price * c.quantity, 0);
  let html = state.cart.map((c, idx) => {
    const opts = [];
    if (c.size_name) opts.push(`Size ${c.size_name}`);
    if (c.sugar_level) opts.push(c.sugar_level);
    if (c.ice_level) opts.push(c.ice_level);
    if (c.toppings && c.toppings.length) opts.push('+' + c.toppings.map(t => t.name).join(', '));
    return `
      <div style="display:flex; justify-content:space-between; gap:10px; padding:10px 0; border-bottom:1px solid var(--border);">
        <div style="flex:1;">
          <div style="font-weight:700;">${escapeHtml(c.name)}</div>
          <div style="font-size:12px; color:var(--text-muted);">${escapeHtml(opts.join(' • '))}</div>
          ${c.note ? `<div style="font-size:12px; color:var(--primary);">📝 ${escapeHtml(c.note)}</div>` : ''}
          <div style="font-weight:700; color:var(--primary); margin-top:4px;">${formatVND(c.unit_price * c.quantity)}</div>
        </div>
        <div style="display:flex; align-items:center; gap:6px;">
          <button class="btn btn-sm btn-outline" onclick="updateCartItemQty(${idx}, -1)">−</button>
          <strong style="min-width:18px; text-align:center;">${c.quantity}</strong>
          <button class="btn btn-sm btn-outline" onclick="updateCartItemQty(${idx}, 1)">+</button>
        </div>
      </div>
    `;
  }).join('');

  html += `
    <div class="form-group" style="margin-top:12px;">
      <label class="form-label">Ghi chú chung cho đơn (tùy chọn)</label>
      <input type="text" id="orderOverallNote" class="input" placeholder="Ví dụ: Mang ra cùng lúc giúp mình..." />
    </div>
    <div style="display:flex; justify-content:space-between; font-size:16px; font-weight:800; margin:12px 0;">
      <span>Tổng tiền đơn này</span>
      <span style="color:var(--primary);">${formatVND(total)}</span>
    </div>
    <button class="btn btn-primary btn-lg btn-block" id="submitOrderBtn" onclick="submitCustomerOrder()">
      🚀 Gửi đơn gọi món xuống quầy
    </button>
  `;
  body.innerHTML = html;
}

function updateCartItemQty(idx, delta) {
  const item = state.cart[idx];
  if (!item) return;
  item.quantity += delta;
  if (item.quantity <= 0) state.cart.splice(idx, 1);
  saveCart();
  renderCartModalBody();
  if (state.cart.length === 0) closeModal('cartModal');
}

async function submitCustomerOrder() {
  if (state.cart.length === 0) return;
  const btn = document.getElementById('submitOrderBtn');
  btn.disabled = true;
  btn.textContent = 'Đang gửi đơn...';
  const note = (document.getElementById('orderOverallNote')?.value || '').trim();
  try {
    const res = await apiFetch('/api/public/orders', {
      method: 'POST',
      body: JSON.stringify({
        table_code: state.tableCode,
        note,
        items: state.cart.map(c => ({
          menu_item_id: c.menu_item_id,
          quantity: c.quantity,
          size_name: c.size_name,
          sugar_level: c.sugar_level,
          ice_level: c.ice_level,
          topping_ids: c.topping_ids,
          note: c.note,
        })),
      }),
    });
    state.cart = [];
    saveCart();
    closeModal('cartModal');
    showToast(`Đã gửi đơn ${res.order.order_code} thành công! Quán đã nhận thông báo.`, 'success', 4500);
    const detail = await apiFetch(`/api/public/table/${encodeURIComponent(state.tableCode)}`);
    state.tableDetail = detail;
    renderTableBanner();
    openBillModal();
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = '🚀 Gửi đơn gọi món xuống quầy';
    }
  }
}

function openBillModal() {
  renderBillModalBody();
  openModal('billModal');
}

function renderBillModalBody() {
  const body = document.getElementById('billModalBody');
  const detail = state.tableDetail;
  const sess = detail?.session;
  const orders = detail?.orders || [];

  if (!sess || orders.length === 0) {
    body.innerHTML = `
      <div style="text-align:center; padding:22px 0; color:var(--text-muted);">
        <div style="font-size:38px; margin-bottom:6px;">🧋</div>
        <p style="margin:0;">Bàn chưa có món nào được gọi. Hãy chọn món trên thực đơn nhé!</p>
      </div>
    `;
    return;
  }

  let html = '';
  orders.forEach(o => {
    html += `
      <div style="background:var(--surface-alt); border-radius:12px; padding:10px 12px; margin-bottom:10px;">
        <div style="display:flex; justify-content:space-between; font-size:12.5px; color:var(--text-muted); margin-bottom:6px;">
          <strong>Đơn ${escapeHtml(o.order_code)}</strong>
          <span>${escapeHtml((o.created_at || '').slice(11, 16))}</span>
        </div>
        ${(o.items || []).map(it => {
          const st = statusLabel(it.status);
          const opts = [];
          if (it.size_name) opts.push(`Size ${it.size_name}`);
          if (it.sugar_level) opts.push(it.sugar_level);
          if (it.ice_level) opts.push(it.ice_level);
          if (it.toppings && it.toppings.length) opts.push('+' + it.toppings.map(t => t.name).join(', '));
          return `
            <div style="display:flex; justify-content:space-between; gap:8px; padding:6px 0; border-top:1px dashed var(--border);">
              <div>
                <div style="font-weight:600; ${it.status==='cancelled'?'text-decoration:line-through;opacity:0.6;':''}">
                  ${it.quantity}x ${escapeHtml(it.item_name)}
                </div>
                ${opts.length ? `<div style="font-size:12px; color:var(--text-muted);">${escapeHtml(opts.join(' • '))}</div>` : ''}
                ${it.note ? `<div style="font-size:12px; color:var(--primary);">📝 ${escapeHtml(it.note)}</div>` : ''}
                <span class="badge ${st.cls}" style="margin-top:4px;">${st.text}</span>
              </div>
              <div style="font-weight:700; white-space:nowrap;">${formatVND(it.line_total)}</div>
            </div>
          `;
        }).join('')}
      </div>
    `;
  });

  const discountAmt = Math.max(0, Number(sess.subtotal || 0) - Number(sess.total_amount || 0));
  html += `
    <div style="border-top:2px solid var(--border); padding-top:10px; margin-top:8px;">
      <div style="display:flex; justify-content:space-between; font-size:14px; color:var(--text-muted);">
        <span>Tạm tính</span><span>${formatVND(sess.subtotal)}</span>
      </div>
      ${discountAmt > 0 ? `
        <div style="display:flex; justify-content:space-between; font-size:14px; color:var(--success);">
          <span>Giảm giá</span><span>-${formatVND(discountAmt)}</span>
        </div>` : ''}
      <div style="display:flex; justify-content:space-between; font-size:18px; font-weight:800; margin-top:6px;">
        <span>Cần thanh toán</span>
        <span style="color:var(--primary);">${formatVND(sess.total_amount)}</span>
      </div>
    </div>
  `;

  html += `
    <div style="margin-top:14px;" class="grid-2">
      <button class="btn btn-outline" onclick="requestBill('cash')">💵 Gọi trả tiền mặt</button>
      <button class="btn btn-primary" onclick="requestBill('transfer')">📱 Chuyển khoản VietQR</button>
    </div>
    <div id="customerVietQrBox" class="hidden" style="margin-top:14px; text-align:center; background:#f8fafc; border:1px solid var(--border); border-radius:14px; padding:14px;"></div>
  `;
  body.innerHTML = html;
}

async function requestBill(method) {
  try {
    const res = await apiFetch('/api/public/service-request', {
      method: 'POST',
      body: JSON.stringify({
        table_code: state.tableCode,
        request_type: 'request_bill',
        payment_method: method,
        message: method === 'transfer' ? 'Khách quét VietQR thanh toán' : 'Khách gọi thanh toán tiền mặt',
      }),
    });
    showToast('Đã báo thu ngân đến tính tiền cho bàn bạn!', 'success', 4000);
    if (method === 'transfer') {
      const qrBox = document.getElementById('customerVietQrBox');
      qrBox.classList.remove('hidden');
      if (res.vietqr_url) {
        qrBox.innerHTML = `
          <div style="font-weight:700; margin-bottom:6px;">Quét mã VietQR để chuyển khoản</div>
          <img src="${escapeHtml(res.vietqr_url)}" alt="VietQR" style="max-width:250px; width:100%; border-radius:10px; border:1px solid #e2e8f0;" />
          <div style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">
            Chủ TK: <strong>${escapeHtml(state.settings.bank_owner || '')}</strong> • ${escapeHtml(state.settings.bank_account || '')}
          </div>
        `;
      } else {
        qrBox.innerHTML = `<div style="color:var(--text-muted); font-size:13.5px;">Quán chưa cài đặt mã QR ngân hàng. Nhân viên sẽ hỗ trợ thanh toán tại bàn cho bạn ngay nhé!</div>`;
      }
    }
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function openStaffModal() {
  document.getElementById('staffNoteInput').value = '';
  openModal('staffModal');
}

async function sendStaffRequest(msg) {
  try {
    await apiFetch('/api/public/service-request', {
      method: 'POST',
      body: JSON.stringify({
        table_code: state.tableCode,
        request_type: 'call_staff',
        message: (msg || '').trim() || 'Cần nhân viên hỗ trợ',
      }),
    });
    closeModal('staffModal');
    showToast('Đã gửi yêu cầu! Nhân viên sẽ tới bàn ngay.', 'success');
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function openWifiModal() {
  const name = state.settings.wifi_name || 'Chưa cập nhật';
  const pass = state.settings.wifi_password || 'Không có mật khẩu';
  document.getElementById('wifiModalBody').innerHTML = `
    <div style="font-size:14px; color:var(--text-muted);">Tên Wi-Fi</div>
    <div style="font-size:20px; font-weight:800; margin-bottom:12px;">${escapeHtml(name)}</div>
    <div style="font-size:14px; color:var(--text-muted);">Mật khẩu</div>
    <div style="font-size:22px; font-weight:800; color:var(--primary); letter-spacing:1px;">${escapeHtml(pass)}</div>
  `;
  openModal('wifiModal');
}

initOrderPage();

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && state.tableCode) {
    apiFetch(`/api/public/table/${encodeURIComponent(state.tableCode)}`)
      .then((detail) => {
        state.tableDetail = detail;
        renderTableBanner();
        if (!document.getElementById('billModal').classList.contains('hidden')) {
          renderBillModalBody();
        }
      })
      .catch(() => {});
    if (!state.sse || state.sse.readyState === EventSource.CLOSED) {
      connectTableEvents();
    }
  }
});
