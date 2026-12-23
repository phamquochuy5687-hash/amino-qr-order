/* Logic Trang Quản Lý / Thu Ngân / Pha Chế cho Chủ Quán */

const adminState = {
  authenticated: false,
  activeTab: 'pos',
  activeMenuSubtab: 'items',
  tables: [],
  openRequests: [],
  baristaQueue: [],
  settings: {},
  banks: [],
  network: {},
  categories: [],
  menuItems: [],
  toppings: [],
  selectedTableId: null,
  selectedTableDetail: null,
  soundEnabled: true,
  audioCtx: null,
  sse: null,
  lastReport: null,
};

function openAdminModal(id) {
  document.getElementById(id).classList.remove('hidden');
}

function closeAdminModal(id) {
  document.getElementById(id).classList.add('hidden');
}

/* ---------------- Âm thanh chuông báo Ting-Ting bằng Web Audio API ---------------- */

function unlockAudio() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!adminState.audioCtx) adminState.audioCtx = new AudioCtx();
    if (adminState.audioCtx.state === 'suspended') adminState.audioCtx.resume();
  } catch {}
}

function playBellChime(urgent = false) {
  if (!adminState.soundEnabled) return;
  try {
    unlockAudio();
    const ctx = adminState.audioCtx;
    if (!ctx) return;
    const notes = urgent ? [1046.5, 1318.5, 1567.98, 1318.5] : [1046.5, 1318.5];
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(freq, ctx.currentTime + idx * 0.14);
      gain.gain.setValueAtTime(0.001, ctx.currentTime + idx * 0.14);
      gain.gain.exponentialRampToValueAtTime(0.28, ctx.currentTime + idx * 0.14 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + idx * 0.14 + 0.36);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(ctx.currentTime + idx * 0.14);
      osc.stop(ctx.currentTime + idx * 0.14 + 0.38);
    });
    if (navigator.vibrate) navigator.vibrate(urgent ? [250, 100, 250] : [180]);
  } catch {}
}

function toggleSound() {
  adminState.soundEnabled = !adminState.soundEnabled;
  const btn = document.getElementById('soundToggleBtn');
  btn.textContent = adminState.soundEnabled ? '🔔 BẬT' : '🔕 TẮT';
  if (adminState.soundEnabled) {
    playBellChime(false);
    showToast('Đã bật chuông báo đơn mới!', 'success');
  } else {
    showToast('Đã tắt âm chuông (vẫn hiện popup).', 'default');
  }
}

function testBellSound() {
  const prev = adminState.soundEnabled;
  adminState.soundEnabled = true;
  playBellChime(true);
  adminState.soundEnabled = prev;
  showToast('Đã phát chuông thử!', 'success');
}

function showBrowserNotification(title, body) {
  if (!('Notification' in window)) return;
  if (Notification.permission === 'granted') {
    new Notification(title, { body, icon: '/static/icon.svg' });
  }
}

/* ---------------- Đăng nhập & Khởi tạo ---------------- */

async function checkAuthOnStart() {
  try {
    await apiFetch('/api/admin/me');
    showAdminApp();
  } catch {
    document.getElementById('loginScreen').classList.remove('hidden');
    document.getElementById('adminApp').classList.add('hidden');
  }
}

async function handleLogin(e) {
  e.preventDefault();
  const pin = document.getElementById('pinInput').value.trim();
  try {
    const res = await apiFetch('/api/admin/login', {
      method: 'POST',
      body: JSON.stringify({ pin }),
    });
    if (res.token) {
      sessionStorage.setItem('admin_token', res.token);
      localStorage.setItem('admin_token', res.token);
    }
    unlockAudio();
    if ('Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission().catch(() => {});
    }
    showAdminApp();
    playBellChime(false);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function logoutAdmin() {
  await apiFetch('/api/admin/logout', { method: 'POST' }).catch(() => {});
  sessionStorage.removeItem('admin_token');
  localStorage.removeItem('admin_token');
  if (adminState.sse) adminState.sse.close();
  window.location.reload();
}

async function showAdminApp() {
  adminState.authenticated = true;
  document.getElementById('loginScreen').classList.add('hidden');
  document.getElementById('adminApp').classList.remove('hidden');
  await loadDashboard();
  connectAdminSSE();
  setReportRange('today', false);
}

function connectAdminSSE() {
  if (adminState.sse) adminState.sse.close();
  const token = sessionStorage.getItem('admin_token') || localStorage.getItem('admin_token') || '';
  const es = new EventSource(`/api/admin/events?token=${encodeURIComponent(token)}`);
  const statusEl = document.getElementById('sseStatusLabel');

  es.addEventListener('connected', () => {
    statusEl.textContent = '🟢 Kết nối trực tiếp';
    loadDashboard();
  });
  es.onerror = () => {
    statusEl.textContent = '🟠 Đang kết nối lại...';
  };

  es.addEventListener('new_order', (ev) => {
    const data = JSON.parse(ev.data || '{}');
    playBellChime(false);
    const msg = `🔔 Đơn mới ${data.order?.order_code || ''} tại ${data.table_name || 'Bàn'} (${formatVND(data.order?.total_amount || 0)})`;
    showToast(msg, 'warning', 5500);
    showBrowserNotification('Đơn hàng mới!', msg);
    loadDashboard();
    if (adminState.selectedTableId && Number(adminState.selectedTableId) === Number(data.table_id)) {
      openTableDetail(adminState.selectedTableId);
    }
  });

  es.addEventListener('service_request', (ev) => {
    const data = JSON.parse(ev.data || '{}');
    const isBill = data.request_type === 'request_bill';
    playBellChime(isBill);
    const msg = isBill
      ? `💸 ${data.table_name} gọi TÍNH TIỀN (${formatVND(data.session_total || 0)})`
      : `🙋 ${data.table_name}: ${data.message || 'Gọi nhân viên'}`;
    showToast(msg, 'error', 6500);
    showBrowserNotification('Yêu cầu từ khách!', msg);
    loadDashboard();
    if (adminState.selectedTableId && Number(adminState.selectedTableId) === Number(data.table_id)) {
      openTableDetail(adminState.selectedTableId);
    }
  });

  const refreshQuietly = () => {
    loadDashboard();
    if (adminState.selectedTableId && !document.getElementById('tableDetailModal').classList.contains('hidden')) {
      openTableDetail(adminState.selectedTableId);
    }
  };
  es.addEventListener('staff_order', refreshQuietly);
  es.addEventListener('order_updated', refreshQuietly);
  es.addEventListener('request_resolved', refreshQuietly);
  es.addEventListener('session_updated', refreshQuietly);
  es.addEventListener('table_checked_out', refreshQuietly);
  es.addEventListener('table_moved', refreshQuietly);
  es.addEventListener('tables_updated', refreshQuietly);
  es.addEventListener('menu_updated', () => loadMenuCatalog());
  es.addEventListener('settings_updated', refreshQuietly);

  adminState.sse = es;
}

/* ---------------- Chuyển Tab ---------------- */

function switchTab(tabName) {
  adminState.activeTab = tabName;
  document.querySelectorAll('.admin-tab').forEach(el => el.classList.add('hidden'));
  document.getElementById(`tab-${tabName}`).classList.remove('hidden');

  document.querySelectorAll('.admin-nav-btn, .nav-tab-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
    if (btn.classList.contains('admin-nav-btn')) {
      btn.classList.toggle('btn-primary', btn.dataset.tab === tabName);
      btn.classList.toggle('btn-secondary', btn.dataset.tab !== tabName);
    }
  });

  if (tabName === 'menu') loadMenuCatalog();
  if (tabName === 'reports') loadReports();
  if (tabName === 'settings') populateSettingsForm();
}

function switchMenuSubtab(sub) {
  adminState.activeMenuSubtab = sub;
  ['items', 'categories', 'toppings', 'qrs'].forEach(k => {
    document.getElementById(`menu-sub-${k}`).classList.toggle('hidden', k !== sub);
    document.getElementById(`subtab-btn-${k}`).classList.toggle('selected', k === sub);
  });
  if (sub === 'qrs') loadTableQrs();
}

/* ---------------- Tab 1: Bàn & POS ---------------- */

async function loadDashboard() {
  try {
    const data = await apiFetch('/api/admin/dashboard');
    adminState.tables = data.tables || [];
    adminState.openRequests = data.open_requests || [];
    adminState.baristaQueue = data.barista_queue || [];
    adminState.settings = data.settings || {};
    adminState.banks = data.banks || [];
    adminState.network = data.network || {};

    document.getElementById('adminShopName').textContent = adminState.settings.shop_name || 'Quản lý Quán';
    renderDashboard();
    renderBaristaQueue();
    if (adminState.activeTab === 'settings') populateSettingsForm();
  } catch (err) {
    if (err.status === 401) checkAuthOnStart();
    else showToast(err.message, 'error');
  }
}

function renderDashboard() {
  const occupied = adminState.tables.filter(t => t.session).length;
  const pendingMoney = adminState.tables.reduce((s, t) => s + Number(t.session?.total_amount || 0), 0);
  const baristaCount = adminState.baristaQueue.reduce((s, it) => s + Number(it.quantity || 0), 0);
  const reqCount = adminState.openRequests.length;

  document.getElementById('kpiOccupied').textContent = `${occupied} / ${adminState.tables.length}`;
  document.getElementById('kpiPendingAmount').textContent = formatVND(pendingMoney);
  document.getElementById('kpiBaristaCount').textContent = baristaCount;
  document.getElementById('kpiRequestCount').textContent = reqCount;

  const mobPos = document.getElementById('mobilePosBadge');
  mobPos.textContent = occupied + reqCount;
  mobPos.classList.toggle('hidden', occupied + reqCount === 0);

  const mobBar = document.getElementById('mobileBaristaBadge');
  mobBar.textContent = baristaCount;
  mobBar.classList.toggle('hidden', baristaCount === 0);

  // Yêu cầu đang chờ xử lý
  const reqBox = document.getElementById('openRequestsBox');
  if (reqCount === 0) {
    reqBox.classList.add('hidden');
  } else {
    reqBox.classList.remove('hidden');
    reqBox.innerHTML = `
      <div class="card" style="background:#fef2f2; border-color:#fca5a5;">
        <div style="font-weight:800; color:var(--danger); margin-bottom:8px;">🚨 Khách đang gọi (${reqCount})</div>
        <div style="display:flex; flex-direction:column; gap:8px;">
          ${adminState.openRequests.map(r => {
            const isBill = r.request_type === 'request_bill';
            return `
              <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; background:#fff; padding:9px 12px; border-radius:10px; border:1px solid #fecaca;">
                <div>
                  <strong>${isBill ? '💸 Tính tiền' : '🙋 Gọi NV'} — ${escapeHtml(r.table_name)}</strong>
                  <div style="font-size:13px; color:var(--text-muted);">
                    ${escapeHtml(r.message || '')} ${isBill ? `• <strong>${formatVND(r.session_total)}</strong>` : ''}
                  </div>
                </div>
                <div style="display:flex; gap:6px;">
                  <button class="btn btn-sm btn-primary" onclick="openTableDetail(${r.table_id})">Mở bàn</button>
                  <button class="btn btn-sm btn-success" onclick="resolveRequest(${r.id})">✓ Xong</button>
                </div>
              </div>
            `;
          }).join('')}
        </div>
      </div>
    `;
  }

  // Sơ đồ bàn
  const grid = document.getElementById('adminTablesGrid');
  grid.innerHTML = adminState.tables.map(t => {
    const hasSess = Boolean(t.session);
    const hasAlert = t.open_requests_count > 0;
    const cls = hasAlert || t.status === 'paying' ? 'paying has-alert' : hasSess ? 'occupied' : '';
    const statusBadge = hasAlert || t.status === 'paying'
      ? '<span class="badge badge-danger">Đang gọi!</span>'
      : hasSess
      ? '<span class="badge badge-warning">Đang ngồi</span>'
      : '<span class="badge badge-muted">Trống</span>';

    return `
      <button class="table-card ${cls}" onclick="openTableDetail(${t.id})">
        <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:6px; width:100%;">
          <div>
            <div style="font-size:12px; color:var(--text-muted);">${escapeHtml(t.area)}</div>
            <div style="font-size:18px; font-weight:800;">${escapeHtml(t.name)}</div>
          </div>
          ${statusBadge}
        </div>
        <div style="margin-top:12px; width:100%;">
          ${hasSess
            ? `<div style="font-size:17px; font-weight:800; color:var(--primary);">${formatVND(t.session.total_amount)}</div>
               <div style="font-size:12px; color:var(--text-muted);">${t.pending_items_count > 0 ? `⏳ ${t.pending_items_count} món đang chờ` : '✅ Đã lên đủ món'}</div>`
            : `<div style="font-size:12.5px; color:var(--text-muted);">Chạm để tạo đơn / xem QR</div>`
          }
        </div>
      </button>
    `;
  }).join('');
}

async function resolveRequest(reqId) {
  try {
    await apiFetch(`/api/admin/request/${reqId}/resolve`, { method: 'POST', body: '{}' });
    loadDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function openTableDetail(tableId) {
  adminState.selectedTableId = tableId;
  try {
    const detail = await apiFetch(`/api/admin/table/${tableId}`);
    adminState.selectedTableDetail = detail;
    renderTableDetailModal();
    openAdminModal('tableDetailModal');
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function renderTableDetailModal() {
  const detail = adminState.selectedTableDetail;
  if (!detail) return;
  const tbl = detail.table;
  const sess = detail.session;
  const orders = detail.orders || [];
  const reqs = detail.requests || [];

  document.getElementById('tableModalTitle').textContent = `${tbl.name} (${tbl.area})`;
  const body = document.getElementById('tableModalBody');

  let html = `
    <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px;">
      <button class="btn btn-sm btn-primary" onclick="openStaffAddItemPicker(${tbl.id})">+ Thêm món hộ khách</button>
      <a href="/order?table=${encodeURIComponent(tbl.code)}" target="_blank" class="btn btn-sm btn-outline">🔗 Mở link QR bàn</a>
      ${sess ? `<button class="btn btn-sm btn-secondary" onclick="openMoveMergeForm(${tbl.id})">🔀 Chuyển / Gộp bàn</button>` : ''}
    </div>
  `;

  if (reqs.length) {
    html += `<div style="margin-bottom:12px; display:flex; flex-direction:column; gap:6px;">`;
    reqs.forEach(r => {
      html += `
        <div style="display:flex; justify-content:space-between; align-items:center; background:#fef2f2; border:1px solid #fecaca; padding:8px 10px; border-radius:10px;">
          <span style="font-size:13px;"><strong>${r.request_type === 'request_bill' ? '💸 Gọi tính tiền' : '🙋 Gọi NV'}:</strong> ${escapeHtml(r.message)}</span>
          <button class="btn btn-sm btn-success" onclick="resolveRequest(${r.id}).then(()=>openTableDetail(${tbl.id}))">✓ Đã xử lý</button>
        </div>
      `;
    });
    html += `</div>`;
  }

  if (!sess || orders.length === 0) {
    html += `
      <div style="text-align:center; padding:24px 0; color:var(--text-muted);">
        <div style="font-size:34px;">🪑</div>
        <p style="margin:6px 0 12px;">Bàn hiện đang trống.</p>
        ${sess ? `<button class="btn btn-sm btn-outline" onclick="closeEmptyTable(${tbl.id})">Đóng phiên bàn trống</button>` : ''}
      </div>
    `;
    body.innerHTML = html;
    return;
  }

  orders.forEach(o => {
    html += `
      <div style="background:var(--surface-alt); border-radius:12px; padding:10px 12px; margin-bottom:10px;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
          <strong style="font-size:13.5px;">Đơn ${escapeHtml(o.order_code)} (${o.source === 'staff' ? 'Nhân viên' : 'Khách QR'}) • ${(o.created_at || '').slice(11, 16)}</strong>
          <div style="display:flex; gap:4px;">
            ${o.status === 'pending' ? `<button class="btn btn-sm btn-primary" onclick="setOrderStatus(${o.id}, 'preparing')">Nhận pha chế</button>` : ''}
            ${o.status !== 'served' && o.status !== 'cancelled' ? `<button class="btn btn-sm btn-success" onclick="setOrderStatus(${o.id}, 'served')">Lên hết</button>` : ''}
          </div>
        </div>
        ${o.note ? `<div style="font-size:12.5px; color:var(--primary); margin-bottom:6px;">💬 ${escapeHtml(o.note)}</div>` : ''}
        ${(o.items || []).map(it => {
          const st = statusLabel(it.status);
          const opts = [];
          if (it.size_name) opts.push(`Size ${it.size_name}`);
          if (it.sugar_level) opts.push(it.sugar_level);
          if (it.ice_level) opts.push(it.ice_level);
          if (it.toppings && it.toppings.length) opts.push('+' + it.toppings.map(t => t.name).join(', '));
          return `
            <div style="display:flex; justify-content:space-between; gap:8px; padding:7px 0; border-top:1px dashed var(--border); align-items:center;">
              <div style="flex:1;">
                <div style="font-weight:600; ${it.status==='cancelled'?'text-decoration:line-through;opacity:0.55;':''}">
                  ${it.quantity}x ${escapeHtml(it.item_name)} — ${formatVND(it.line_total)}
                </div>
                ${opts.length ? `<div style="font-size:12px; color:var(--text-muted);">${escapeHtml(opts.join(' • '))}</div>` : ''}
                ${it.note ? `<div style="font-size:12px; color:var(--primary);">📝 ${escapeHtml(it.note)}</div>` : ''}
                <span class="badge ${st.cls}" style="margin-top:4px;">${st.text}</span>
              </div>
              <div style="display:flex; gap:4px; flex-wrap:wrap;">
                ${it.status === 'pending' ? `<button class="btn btn-sm btn-outline" onclick="setItemStatus(${it.id}, 'preparing')">Pha</button>` : ''}
                ${(it.status === 'pending' || it.status === 'preparing') ? `<button class="btn btn-sm btn-success" onclick="setItemStatus(${it.id}, 'served')">Xong</button>` : ''}
                ${it.status !== 'cancelled' ? `<button class="btn btn-sm btn-danger" onclick="setItemStatus(${it.id}, 'cancelled')">Hủy</button>` : ''}
              </div>
            </div>
          `;
        }).join('')}
      </div>
    `;
  });

  const discAmt = Math.max(0, Number(sess.subtotal || 0) - Number(sess.total_amount || 0));
  html += `
    <div style="border-top:2px solid var(--border); padding-top:10px; margin-top:8px;">
      <div style="display:flex; justify-content:space-between; font-size:14px;">
        <span>Tạm tính</span><span>${formatVND(sess.subtotal)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; align-items:center; font-size:14px; margin-top:4px;">
        <span>Giảm giá <button class="btn btn-sm btn-outline" style="padding:2px 8px; font-size:12px;" onclick="openDiscountPrompt(${tbl.id})">Chỉnh</button></span>
        <span style="color:var(--success);">-${formatVND(discAmt)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:20px; font-weight:800; margin:8px 0 12px;">
        <span>Tổng thanh toán</span>
        <span style="color:var(--primary);">${formatVND(sess.total_amount)}</span>
      </div>

      ${detail.vietqr_url ? `
        <div style="text-align:center; margin-bottom:12px;">
          <button class="btn btn-sm btn-outline" onclick="document.getElementById('adminVietQrPreview').classList.toggle('hidden')">📱 Hiện/Ẩn mã VietQR cho khách quét</button>
          <div id="adminVietQrPreview" class="hidden" style="margin-top:8px;">
            <img src="${escapeHtml(detail.vietqr_url)}" style="max-width:210px; border-radius:10px; border:1px solid var(--border);" alt="VietQR" />
          </div>
        </div>
      ` : ''}

      <div class="grid-3">
        <button class="btn btn-outline" onclick="printReceiptFromDetail()">🖨️ In bill</button>
        <button class="btn btn-success" onclick="checkoutTable(${tbl.id}, 'cash')">💵 Tiền mặt</button>
        <button class="btn btn-primary" onclick="checkoutTable(${tbl.id}, 'transfer')">💳 Chuyển khoản</button>
      </div>
    </div>
  `;
  body.innerHTML = html;
}

async function setOrderStatus(orderId, status) {
  try {
    await apiFetch(`/api/admin/order/${orderId}/status`, { method: 'POST', body: JSON.stringify({ status }) });
    await loadDashboard();
    if (adminState.selectedTableId) await openTableDetail(adminState.selectedTableId);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function setItemStatus(itemId, status) {
  if (status === 'cancelled' && !confirm('Xác nhận hủy món này khỏi hóa đơn?')) return;
  try {
    await apiFetch(`/api/admin/order-item/${itemId}/status`, { method: 'POST', body: JSON.stringify({ status }) });
    await loadDashboard();
    if (adminState.selectedTableId) await openTableDetail(adminState.selectedTableId);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function closeEmptyTable(tableId) {
  await apiFetch(`/api/admin/table/${tableId}/close-empty`, { method: 'POST', body: '{}' });
  closeAdminModal('tableDetailModal');
  loadDashboard();
}

async function checkoutTable(tableId, method) {
  const detail = adminState.selectedTableDetail;
  const total = detail?.session?.total_amount || 0;
  const label = method === 'transfer' ? 'Chuyển khoản' : 'Tiền mặt';
  if (!confirm(`Xác nhận đã thu ${formatVND(total)} (${label}) và đóng ${detail.table.name}?`)) return;
  try {
    await apiFetch(`/api/admin/table/${tableId}/checkout`, {
      method: 'POST',
      body: JSON.stringify({ payment_method: method }),
    });
    showToast(`Đã thanh toán ${detail.table.name} (${formatVND(total)})`, 'success');
    closeAdminModal('tableDetailModal');
    adminState.selectedTableId = null;
    loadDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function openDiscountPrompt(tableId) {
  document.getElementById('formModalTitle').textContent = 'Áp dụng giảm giá cho bàn';
  document.getElementById('formModalBody').innerHTML = `
    <div class="form-group">
      <label class="form-label">Kiểu giảm giá</label>
      <select id="discType" class="select">
        <option value="none">Không giảm giá</option>
        <option value="percent">Giảm theo % (ví dụ 10%)</option>
        <option value="amount">Giảm số tiền trực tiếp (VNĐ)</option>
      </select>
    </div>
    <div class="form-group">
      <label class="form-label">Giá trị giảm</label>
      <input type="number" id="discValue" class="input" value="0" min="0" />
    </div>
    <button class="btn btn-primary btn-block" onclick="saveDiscount(${tableId})">Áp dụng giảm giá</button>
  `;
  openAdminModal('formModal');
}

async function saveDiscount(tableId) {
  try {
    await apiFetch(`/api/admin/table/${tableId}/discount`, {
      method: 'POST',
      body: JSON.stringify({
        discount_type: document.getElementById('discType').value,
        discount_value: Number(document.getElementById('discValue').value || 0),
      }),
    });
    closeAdminModal('formModal');
    await openTableDetail(tableId);
    loadDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function openMoveMergeForm(sourceTableId) {
  const others = adminState.tables.filter(t => t.id !== sourceTableId);
  document.getElementById('formModalTitle').textContent = 'Chuyển bàn / Gộp bàn';
  document.getElementById('formModalBody').innerHTML = `
    <p style="font-size:13.5px; color:var(--text-muted); margin-top:0;">
      Nếu chọn bàn trống sẽ chuyển khách sang bàn mới. Nếu chọn bàn đang có khách sẽ gộp chung hóa đơn vào bàn đó.
    </p>
    <div class="form-group">
      <label class="form-label">Chọn bàn đích</label>
      <select id="targetMoveTable" class="select">
        ${others.map(t => `<option value="${t.id}">${escapeHtml(t.name)} (${t.session ? 'Đang có khách - Gộp' : 'Trống - Chuyển'})</option>`).join('')}
      </select>
    </div>
    <button class="btn btn-primary btn-block" onclick="submitMoveMerge(${sourceTableId})">Xác nhận thực hiện</button>
  `;
  openAdminModal('formModal');
}

async function submitMoveMerge(sourceTableId) {
  const targetId = Number(document.getElementById('targetMoveTable').value);
  try {
    await apiFetch('/api/admin/table/move-merge', {
      method: 'POST',
      body: JSON.stringify({ source_table_id: sourceTableId, target_table_id: targetId }),
    });
    closeAdminModal('formModal');
    closeAdminModal('tableDetailModal');
    showToast('Đã chuyển / gộp bàn thành công!', 'success');
    loadDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

/* ---------------- Nhân viên thêm món hộ khách / Tạo đơn tại quầy ---------------- */

function openQuickOrderForAnyTable() {
  const takeAway = adminState.tables.find(t => t.code === 'mang-ve') || adminState.tables[0];
  if (!takeAway) return;
  document.getElementById('formModalTitle').textContent = 'Chọn bàn để tạo đơn tại quầy';
  document.getElementById('formModalBody').innerHTML = `
    <div class="tables-grid">
      ${adminState.tables.map(t => `
        <button class="btn btn-outline" onclick="closeAdminModal('formModal'); openStaffAddItemPicker(${t.id});">
          ${escapeHtml(t.name)}
        </button>
      `).join('')}
    </div>
  `;
  openAdminModal('formModal');
}

async function openStaffAddItemPicker(tableId) {
  adminState.selectedTableId = tableId;
  if (!adminState.menuItems.length) await loadMenuCatalog();
  const tbl = adminState.tables.find(t => t.id === tableId);
  document.getElementById('formModalTitle').textContent = `Thêm món vào ${tbl ? tbl.name : 'bàn'}`;

  const availItems = adminState.menuItems.filter(m => m.is_available);
  document.getElementById('formModalBody').innerHTML = `
    <input type="search" id="staffPickSearch" class="input" placeholder="🔍 Tìm món..." oninput="filterStaffPicker()" style="margin-bottom:10px;" />
    <div id="staffPickList" style="max-height:52vh; overflow-y:auto; display:flex; flex-direction:column; gap:8px;">
      ${availItems.map(m => `
        <div class="staff-pick-row" data-name="${escapeHtml(m.name.toLowerCase())}"
             style="display:flex; justify-content:space-between; align-items:center; gap:8px; padding:8px 10px; border:1px solid var(--border); border-radius:10px;">
          <div>
            <div style="font-weight:700;">${escapeHtml(m.name)}</div>
            <div style="font-size:12.5px; color:var(--primary);">${formatVND(m.price)}</div>
          </div>
          <div style="display:flex; gap:6px; align-items:center;">
            ${m.has_size && m.sizes?.length ? `
              <select class="select" id="pickSize_${m.id}" style="width:auto; padding:5px 8px;">
                ${m.sizes.map(s => `<option value="${escapeHtml(s.name)}">Size ${escapeHtml(s.name)}</option>`).join('')}
              </select>
            ` : ''}
            <button class="btn btn-sm btn-primary" onclick="staffAddSingleItem(${tableId}, ${m.id})">+ Thêm</button>
          </div>
        </div>
      `).join('')}
    </div>
    <button class="btn btn-success btn-block" style="margin-top:12px;" onclick="closeAdminModal('formModal'); openTableDetail(${tableId});">
      ✓ Xong — Xem bàn & Tính tiền
    </button>
  `;
  openAdminModal('formModal');
}

function filterStaffPicker() {
  const q = (document.getElementById('staffPickSearch').value || '').trim().toLowerCase();
  document.querySelectorAll('.staff-pick-row').forEach(el => {
    el.classList.toggle('hidden', !el.dataset.name.includes(q));
  });
}

async function staffAddSingleItem(tableId, menuItemId) {
  const sizeEl = document.getElementById(`pickSize_${menuItemId}`);
  const sizeName = sizeEl ? sizeEl.value : '';
  try {
    await apiFetch('/api/admin/orders', {
      method: 'POST',
      body: JSON.stringify({
        table_id: tableId,
        items: [{ menu_item_id: menuItemId, quantity: 1, size_name: sizeName }],
      }),
    });
    showToast('Đã thêm món vào bàn!', 'success');
    await loadDashboard();
    if (adminState.selectedTableId === tableId) await openTableDetail(tableId);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

/* ---------------- Tab 2: Pha chế / Bếp ---------------- */

function renderBaristaQueue() {
  const grid = document.getElementById('baristaQueueGrid');
  if (!adminState.baristaQueue.length) {
    grid.innerHTML = `<div class="card" style="text-align:center; color:var(--text-muted); grid-column:1/-1; padding:28px;">✨ Tuyệt vời! Không có món nào đang chờ pha chế.</div>`;
    return;
  }
  grid.innerHTML = adminState.baristaQueue.map(it => {
    const opts = [];
    if (it.size_name) opts.push(`Size ${it.size_name}`);
    if (it.sugar_level) opts.push(`Đường: ${it.sugar_level}`);
    if (it.ice_level) opts.push(`Đá: ${it.ice_level}`);
    if (it.toppings && it.toppings.length) opts.push('Topping: ' + it.toppings.map(t => t.name).join(', '));
    const st = statusLabel(it.status);
    return `
      <div class="card" style="border-left:5px solid ${it.status === 'pending' ? 'var(--warning)' : 'var(--primary)'};">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
          <strong style="font-size:16px;">${escapeHtml(it.table_name)} • ${escapeHtml(it.order_code)}</strong>
          <span class="badge ${st.cls}">${st.text}</span>
        </div>
        <div style="font-size:18px; font-weight:800; color:var(--primary); margin-bottom:4px;">
          ${it.quantity}x ${escapeHtml(it.item_name)}
        </div>
        ${opts.length ? `<div style="font-size:13px; color:var(--text-muted); margin-bottom:4px;">${escapeHtml(opts.join(' • '))}</div>` : ''}
        ${it.note ? `<div style="font-size:13px; color:var(--danger); font-weight:600; margin-bottom:6px;">📝 ${escapeHtml(it.note)}</div>` : ''}
        <div style="font-size:12px; color:var(--text-muted); margin-bottom:10px;">Gọi lúc: ${(it.created_at || '').slice(11, 16)}</div>
        <div style="display:flex; gap:8px;">
          ${it.status === 'pending' ? `<button class="btn btn-primary btn-sm" style="flex:1;" onclick="baristaSetItem(${it.id}, 'preparing')">🔥 Bắt đầu pha</button>` : ''}
          <button class="btn btn-success btn-sm" style="flex:1;" onclick="baristaSetItem(${it.id}, 'served')">✅ Xong món</button>
        </div>
      </div>
    `;
  }).join('');
}

async function baristaSetItem(itemId, status) {
  await apiFetch(`/api/admin/order-item/${itemId}/status`, { method: 'POST', body: JSON.stringify({ status }) });
  loadDashboard();
}

/* ---------------- Tab 3: Thực đơn, Danh mục, Topping & QR ---------------- */

async function loadMenuCatalog() {
  try {
    const [cats, items, tops] = await Promise.all([
      apiFetch('/api/admin/categories'),
      apiFetch('/api/admin/menu'),
      apiFetch('/api/admin/toppings'),
    ]);
    adminState.categories = cats;
    adminState.menuItems = items;
    adminState.toppings = tops;
    renderAdminMenuList();
    renderAdminCategoriesList();
    renderAdminToppingsList();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function renderAdminMenuList() {
  const q = (document.getElementById('adminMenuSearch')?.value || '').trim().toLowerCase();
  const list = adminState.menuItems.filter(m => !q || m.name.toLowerCase().includes(q));
  const wrap = document.getElementById('adminMenuList');
  if (!list.length) {
    wrap.innerHTML = `<div class="card" style="text-align:center; color:var(--text-muted);">Chưa có món nào.</div>`;
    return;
  }
  wrap.innerHTML = list.map(m => `
    <div class="card" style="display:flex; justify-content:space-between; align-items:center; gap:12px; padding:12px;">
      <div style="display:flex; gap:10px; align-items:center; flex:1; min-width:0;">
        <div class="menu-thumb" style="width:54px; height:54px; font-size:22px;">
          ${m.image_url ? `<img src="${escapeHtml(m.image_url)}" />` : '☕'}
        </div>
        <div style="min-width:0;">
          <div style="font-weight:700;">${escapeHtml(m.name)}</div>
          <div style="font-size:12.5px; color:var(--text-muted);">${escapeHtml(m.category_name || '')} • <strong style="color:var(--primary);">${formatVND(m.price)}</strong></div>
        </div>
      </div>
      <div style="display:flex; align-items:center; gap:8px;">
        <label class="switch" title="Bật/tắt còn hàng">
          <input type="checkbox" ${m.is_available ? 'checked' : ''} onchange="toggleMenuItemAvail(${m.id}, this.checked)" />
          <span class="slider"></span>
        </label>
        <button class="btn btn-sm btn-outline" onclick="openMenuItemForm(${m.id})">Sửa</button>
        <button class="btn btn-sm btn-danger" onclick="deleteMenuItem(${m.id})">Xóa</button>
      </div>
    </div>
  `).join('');
}

async function toggleMenuItemAvail(id, isAvail) {
  try {
    await apiFetch(`/api/admin/menu/${id}/availability`, {
      method: 'POST',
      body: JSON.stringify({ is_available: isAvail }),
    });
    showToast(isAvail ? 'Đã bật: Còn món' : 'Đã tắt: Tạm hết món', 'success');
  } catch (err) {
    showToast(err.message, 'error');
    loadMenuCatalog();
  }
}

function openMenuItemForm(itemId) {
  const item = itemId ? adminState.menuItems.find(m => m.id === itemId) : null;
  document.getElementById('formModalTitle').textContent = item ? `Sửa món: ${item.name}` : 'Thêm món mới';
  const sizesStr = (item?.sizes || []).map(s => `${s.name}:${s.price_delta}`).join(', ');
  document.getElementById('formModalBody').innerHTML = `
    <div class="form-group">
      <label class="form-label">Tên món</label>
      <input type="text" id="fItemName" class="input" value="${escapeHtml(item?.name || '')}" placeholder="VD: Trà sữa Oolong nhài" />
    </div>
    <div class="grid-2">
      <div class="form-group">
        <label class="form-label">Danh mục</label>
        <select id="fItemCat" class="select">
          ${adminState.categories.map(c => `<option value="${c.id}" ${item?.category_id === c.id ? 'selected' : ''}>${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`).join('')}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Giá cơ bản (VNĐ)</label>
        <input type="number" id="fItemPrice" class="input" value="${item?.price ?? 30000}" min="0" step="1000" />
      </div>
    </div>
    <div class="form-group">
      <label class="form-label">Mô tả ngắn</label>
      <input type="text" id="fItemDesc" class="input" value="${escapeHtml(item?.description || '')}" placeholder="Thơm béo, trân châu mềm dẻo..." />
    </div>
    <div class="form-group">
      <label class="form-label">Ảnh món (chọn ảnh từ máy hoặc dán URL)</label>
      <div style="display:flex; gap:8px;">
        <input type="text" id="fItemImg" class="input" value="${escapeHtml(item?.image_url || '')}" placeholder="/uploads/... hoặc https://..." />
        <label class="btn btn-outline btn-sm" style="cursor:pointer;">
          📷 Tải ảnh
          <input type="file" accept="image/*" class="hidden" onchange="uploadMenuImage(event)" />
        </label>
      </div>
    </div>
    <div class="form-group">
      <label style="display:flex; gap:8px; align-items:center; font-size:13.5px; font-weight:600;">
        <input type="checkbox" id="fItemHasSize" ${item?.has_size ? 'checked' : ''} /> Có chọn Size (nhập dạng <code>M:0, L:5000</code>)
      </label>
      <input type="text" id="fItemSizes" class="input" style="margin-top:6px;" value="${escapeHtml(sizesStr || 'M:0, L:5000')}" />
    </div>
    <div style="display:flex; gap:16px; flex-wrap:wrap; margin-bottom:14px;">
      <label style="font-size:13.5px; font-weight:600;"><input type="checkbox" id="fItemIceSugar" ${item ? (item.has_ice_sugar ? 'checked' : '') : 'checked'} /> Cho chọn Đường/Đá</label>
      <label style="font-size:13.5px; font-weight:600;"><input type="checkbox" id="fItemToppings" ${item ? (item.allow_toppings ? 'checked' : '') : 'checked'} /> Cho thêm Topping</label>
      <label style="font-size:13.5px; font-weight:600;"><input type="checkbox" id="fItemAvail" ${item ? (item.is_available ? 'checked' : '') : 'checked'} /> Đang bán (còn hàng)</label>
    </div>
    <button class="btn btn-primary btn-block" onclick="saveMenuItem(${item ? item.id : 'null'})">💾 Lưu món</button>
  `;
  openAdminModal('formModal');
}

function uploadMenuImage(event) {
  const file = event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const res = await apiFetch('/api/admin/upload', {
        method: 'POST',
        body: JSON.stringify({ filename: file.name, data_base64: reader.result }),
      });
      document.getElementById('fItemImg').value = res.url;
      showToast('Đã tải ảnh lên!', 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
  };
  reader.readAsDataURL(file);
}

async function saveMenuItem(itemId) {
  const rawSizes = (document.getElementById('fItemSizes').value || '').split(',');
  const sizes = rawSizes.map(s => {
    const [name, delta] = s.split(':').map(x => x.trim());
    return name ? { name, price_delta: Number(delta || 0) } : null;
  }).filter(Boolean);

  const payload = {
    name: document.getElementById('fItemName').value.trim(),
    category_id: Number(document.getElementById('fItemCat').value),
    price: Number(document.getElementById('fItemPrice').value || 0),
    description: document.getElementById('fItemDesc').value.trim(),
    image_url: document.getElementById('fItemImg').value.trim(),
    has_size: document.getElementById('fItemHasSize').checked,
    sizes,
    has_ice_sugar: document.getElementById('fItemIceSugar').checked,
    allow_toppings: document.getElementById('fItemToppings').checked,
    is_available: document.getElementById('fItemAvail').checked,
  };
  try {
    if (itemId) await apiFetch(`/api/admin/menu/${itemId}`, { method: 'PUT', body: JSON.stringify(payload) });
    else await apiFetch('/api/admin/menu', { method: 'POST', body: JSON.stringify(payload) });
    closeAdminModal('formModal');
    showToast('Đã lưu món thành công!', 'success');
    loadMenuCatalog();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function deleteMenuItem(id) {
  if (!confirm('Xóa món này khỏi thực đơn?')) return;
  await apiFetch(`/api/admin/menu/${id}`, { method: 'DELETE' });
  loadMenuCatalog();
}

function renderAdminCategoriesList() {
  document.getElementById('adminCategoriesList').innerHTML = adminState.categories.map(c => `
    <div class="card" style="display:flex; justify-content:space-between; align-items:center; padding:12px;">
      <div><strong>${escapeHtml(c.icon)} ${escapeHtml(c.name)}</strong></div>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm btn-outline" onclick="openCategoryForm(${c.id})">Sửa</button>
        <button class="btn btn-sm btn-danger" onclick="deleteCategory(${c.id})">Xóa</button>
      </div>
    </div>
  `).join('');
}

function openCategoryForm(catId) {
  const cat = catId ? adminState.categories.find(c => c.id === catId) : null;
  document.getElementById('formModalTitle').textContent = cat ? 'Sửa danh mục' : 'Thêm danh mục';
  document.getElementById('formModalBody').innerHTML = `
    <div class="grid-2">
      <div class="form-group"><label class="form-label">Biểu tượng (Emoji)</label><input id="fCatIcon" class="input" value="${escapeHtml(cat?.icon || '☕')}" /></div>
      <div class="form-group"><label class="form-label">Thứ tự</label><input type="number" id="fCatSort" class="input" value="${cat?.sort_order ?? 0}" /></div>
    </div>
    <div class="form-group"><label class="form-label">Tên danh mục</label><input id="fCatName" class="input" value="${escapeHtml(cat?.name || '')}" /></div>
    <button class="btn btn-primary btn-block" onclick="saveCategory(${cat ? cat.id : 'null'})">Lưu danh mục</button>
  `;
  openAdminModal('formModal');
}

async function saveCategory(catId) {
  const payload = {
    icon: document.getElementById('fCatIcon').value.trim(),
    name: document.getElementById('fCatName').value.trim(),
    sort_order: Number(document.getElementById('fCatSort').value || 0),
    is_active: true,
  };
  try {
    if (catId) await apiFetch(`/api/admin/categories/${catId}`, { method: 'PUT', body: JSON.stringify(payload) });
    else await apiFetch('/api/admin/categories', { method: 'POST', body: JSON.stringify(payload) });
    closeAdminModal('formModal');
    loadMenuCatalog();
  } catch (err) { showToast(err.message, 'error'); }
}

async function deleteCategory(id) {
  if (!confirm('Xóa danh mục này?')) return;
  try {
    await apiFetch(`/api/admin/categories/${id}`, { method: 'DELETE' });
    loadMenuCatalog();
  } catch (err) { showToast(err.message, 'error'); }
}

function renderAdminToppingsList() {
  document.getElementById('adminToppingsList').innerHTML = adminState.toppings.map(t => `
    <div class="card" style="display:flex; justify-content:space-between; align-items:center; padding:12px;">
      <div><strong>${escapeHtml(t.name)}</strong> • <span style="color:var(--primary);">${formatVND(t.price)}</span></div>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm btn-outline" onclick="openToppingForm(${t.id})">Sửa</button>
        <button class="btn btn-sm btn-danger" onclick="deleteTopping(${t.id})">Xóa</button>
      </div>
    </div>
  `).join('');
}

function openToppingForm(tid) {
  const top = tid ? adminState.toppings.find(t => t.id === tid) : null;
  document.getElementById('formModalTitle').textContent = top ? 'Sửa topping' : 'Thêm topping';
  document.getElementById('formModalBody').innerHTML = `
    <div class="form-group"><label class="form-label">Tên topping</label><input id="fTopName" class="input" value="${escapeHtml(top?.name || '')}" /></div>
    <div class="form-group"><label class="form-label">Giá (VNĐ)</label><input type="number" id="fTopPrice" class="input" value="${top?.price ?? 7000}" step="1000" /></div>
    <label style="font-size:13.5px; font-weight:600; display:block; margin-bottom:12px;">
      <input type="checkbox" id="fTopAvail" ${top ? (top.is_available ? 'checked' : '') : 'checked'} /> Còn hàng
    </label>
    <button class="btn btn-primary btn-block" onclick="saveTopping(${top ? top.id : 'null'})">Lưu topping</button>
  `;
  openAdminModal('formModal');
}

async function saveTopping(tid) {
  const payload = {
    name: document.getElementById('fTopName').value.trim(),
    price: Number(document.getElementById('fTopPrice').value || 0),
    is_available: document.getElementById('fTopAvail').checked,
  };
  try {
    if (tid) await apiFetch(`/api/admin/toppings/${tid}`, { method: 'PUT', body: JSON.stringify(payload) });
    else await apiFetch('/api/admin/toppings', { method: 'POST', body: JSON.stringify(payload) });
    closeAdminModal('formModal');
    loadMenuCatalog();
  } catch (err) { showToast(err.message, 'error'); }
}

async function deleteTopping(id) {
  if (!confirm('Xóa topping này?')) return;
  await apiFetch(`/api/admin/toppings/${id}`, { method: 'DELETE' });
  loadMenuCatalog();
}

/* ---------------- Bàn & In mã QR ---------------- */

async function loadTableQrs() {
  const inputEl = document.getElementById('qrBaseUrlInput');
  const customBase = inputEl.value.trim();
  const qs = customBase ? `?base_url=${encodeURIComponent(customBase)}` : '';
  try {
    const res = await apiFetch(`/api/admin/tables/qrs${qs}`);
    if (!customBase) inputEl.value = res.base_url;
    const shopName = adminState.settings.shop_name || 'Quán Cafe QR';
    document.getElementById('qrPrintGrid').innerHTML = res.qrs.map(q => `
      <div class="qr-card">
        <div style="font-size:12px; font-weight:700; color:var(--primary); text-transform:uppercase;">${escapeHtml(shopName)}</div>
        <div style="font-size:19px; font-weight:800; margin:2px 0;">${escapeHtml(q.name)}</div>
        <div style="font-size:12px; color:var(--text-muted);">${escapeHtml(q.area)}</div>
        ${q.svg}
        <div style="font-size:12px; font-weight:600; margin-top:4px;">Quét mã để gọi món & tính tiền</div>
        <div style="font-size:10px; color:var(--text-muted); word-break:break-all; margin:4px 0 8px;">${escapeHtml(q.url)}</div>
        <div style="display:flex; gap:6px; justify-content:center;">
          <button class="btn btn-sm btn-outline" onclick="downloadQrSvg(${q.id}, '${escapeHtml(q.code)}')">⬇️ Tải SVG</button>
          <button class="btn btn-sm btn-outline" onclick="openTableForm(${q.id})">Sửa</button>
          <button class="btn btn-sm btn-danger" onclick="deleteTable(${q.id})">Xóa</button>
        </div>
      </div>
    `).join('');
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function downloadQrSvg(tableId, code) {
  const baseUrl = document.getElementById('qrBaseUrlInput').value.trim();
  const token = sessionStorage.getItem('admin_token') || localStorage.getItem('admin_token') || '';
  const url = `/api/admin/tables/${tableId}/qr.svg?base_url=${encodeURIComponent(baseUrl)}&token=${encodeURIComponent(token)}`;
  const a = document.createElement('a');
  a.href = url;
  a.download = `qr-${code}.svg`;
  a.click();
}

function printAllQrs() {
  document.body.classList.add('printing-qrs');
  window.print();
  setTimeout(() => document.body.classList.remove('printing-qrs'), 600);
}

function openTableForm(tableId) {
  const tbl = tableId ? adminState.tables.find(t => t.id === tableId) : null;
  document.getElementById('formModalTitle').textContent = tbl ? `Sửa ${tbl.name}` : 'Thêm bàn mới';
  document.getElementById('formModalBody').innerHTML = `
    <div class="form-group"><label class="form-label">Tên bàn</label><input id="fTblName" class="input" value="${escapeHtml(tbl?.name || '')}" placeholder="VD: Bàn 11" /></div>
    <div class="form-group"><label class="form-label">Khu vực</label><input id="fTblArea" class="input" value="${escapeHtml(tbl?.area || 'Tầng 1')}" /></div>
    <div class="form-group"><label class="form-label">Mã đường dẫn (để trống tự tạo)</label><input id="fTblCode" class="input" value="${escapeHtml(tbl?.code || '')}" placeholder="VD: ban-11" /></div>
    <button class="btn btn-primary btn-block" onclick="saveTable(${tbl ? tbl.id : 'null'})">Lưu bàn</button>
  `;
  openAdminModal('formModal');
}

async function saveTable(tableId) {
  const payload = {
    name: document.getElementById('fTblName').value.trim(),
    area: document.getElementById('fTblArea').value.trim(),
    code: document.getElementById('fTblCode').value.trim(),
  };
  try {
    if (tableId) await apiFetch(`/api/admin/tables/${tableId}`, { method: 'PUT', body: JSON.stringify(payload) });
    else await apiFetch('/api/admin/tables', { method: 'POST', body: JSON.stringify(payload) });
    closeAdminModal('formModal');
    await loadDashboard();
    loadTableQrs();
  } catch (err) { showToast(err.message, 'error'); }
}

async function deleteTable(tableId) {
  if (!confirm('Ngừng sử dụng bàn này?')) return;
  try {
    await apiFetch(`/api/admin/tables/${tableId}`, { method: 'DELETE' });
    await loadDashboard();
    loadTableQrs();
  } catch (err) { showToast(err.message, 'error'); }
}

/* ---------------- Tab 4: Doanh thu & Lịch sử Hóa đơn ---------------- */

function isoDateOffset(days) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function setReportRange(preset, fetchNow = true) {
  const end = isoDateOffset(0);
  let start = end;
  if (preset === '7days') start = isoDateOffset(-6);
  if (preset === '30days') start = isoDateOffset(-29);
  document.getElementById('reportStartDate').value = start;
  document.getElementById('reportEndDate').value = end;
  if (fetchNow) loadReports();
}

async function loadReports() {
  const s = document.getElementById('reportStartDate').value || isoDateOffset(0);
  const e = document.getElementById('reportEndDate').value || isoDateOffset(0);
  try {
    const rep = await apiFetch(`/api/admin/reports?start_date=${s}&end_date=${e}`);
    adminState.lastReport = rep;
    const sum = rep.summary;
    document.getElementById('reportKpiGrid').innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Tổng doanh thu</div><div class="kpi-value">${formatVND(sum.revenue)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Số hóa đơn</div><div class="kpi-value">${sum.bill_count}</div></div>
      <div class="kpi-card"><div class="kpi-label">Tiền mặt</div><div class="kpi-value" style="color:var(--success);">${formatVND(sum.cash_revenue)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Chuyển khoản</div><div class="kpi-value" style="color:#2563eb;">${formatVND(sum.transfer_revenue)}</div></div>
    `;

    document.getElementById('topItemsBox').innerHTML = rep.top_items.length
      ? rep.top_items.map((it, i) => `
          <div style="display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid var(--border); font-size:13.5px;">
            <span><strong>#${i + 1}</strong> ${escapeHtml(it.item_name)} (x${it.qty})</span>
            <strong>${formatVND(it.revenue)}</strong>
          </div>
        `).join('')
      : '<div style="color:var(--text-muted); font-size:13px;">Chưa có dữ liệu.</div>';

    const maxRev = Math.max(1, ...rep.daily_revenue.map(d => d.revenue));
    document.getElementById('dailyRevenueBox').innerHTML = rep.daily_revenue.length
      ? rep.daily_revenue.map(d => {
          const pct = Math.round((d.revenue / maxRev) * 100);
          return `
            <div style="margin-bottom:8px; font-size:13px;">
              <div style="display:flex; justify-content:space-between;">
                <span>${d.day} (${d.bills} đơn)</span><strong>${formatVND(d.revenue)}</strong>
              </div>
              <div style="height:7px; background:var(--surface-alt); border-radius:4px; overflow:hidden; margin-top:3px;">
                <div style="height:100%; width:${pct}%; background:var(--primary);"></div>
              </div>
            </div>
          `;
        }).join('')
      : '<div style="color:var(--text-muted); font-size:13px;">Chưa có dữ liệu.</div>';

    document.getElementById('billHistoryList').innerHTML = rep.bills.length
      ? rep.bills.map(b => {
          const items = b.orders.flatMap(o => o.items).filter(it => it.status !== 'cancelled');
          return `
            <div style="border:1px solid var(--border); border-radius:12px; padding:10px 12px; margin-bottom:8px;">
              <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;">
                <div>
                  <strong>HD-${String(b.id).padStart(4, '0')} • ${escapeHtml(b.table_name)}</strong>
                  <span class="badge ${b.payment_method === 'transfer' ? 'badge-primary' : 'badge-success'}">
                    ${b.payment_method === 'transfer' ? 'Chuyển khoản' : 'Tiền mặt'}
                  </span>
                </div>
                <div style="display:flex; gap:8px; align-items:center;">
                  <strong style="color:var(--primary); font-size:16px;">${formatVND(b.total_amount)}</strong>
                  <button class="btn btn-sm btn-outline" onclick="printSavedBill(${b.id})">🖨️ In lại</button>
                </div>
              </div>
              <div style="font-size:12.5px; color:var(--text-muted); margin-top:4px;">
                Vào: ${b.opened_at} → Thanh toán: ${b.closed_at || ''}
              </div>
              <div style="font-size:13px; margin-top:6px;">
                ${items.map(it => `${it.quantity}x ${escapeHtml(it.item_name)} (${formatVND(it.line_total)})`).join(' • ')}
              </div>
            </div>
          `;
        }).join('')
      : '<div style="color:var(--text-muted); font-size:13.5px;">Chưa có hóa đơn nào trong khoảng thời gian này.</div>';
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function exportReportsCsv() {
  const s = document.getElementById('reportStartDate').value || isoDateOffset(0);
  const e = document.getElementById('reportEndDate').value || isoDateOffset(0);
  const token = sessionStorage.getItem('admin_token') || localStorage.getItem('admin_token') || '';
  window.location.href = `/api/admin/reports/export.csv?start_date=${s}&end_date=${e}&token=${encodeURIComponent(token)}`;
}

/* ---------------- In Hóa Đơn K80 ---------------- */

function renderReceiptHtml(tableName, sess, orders) {
  const s = adminState.settings;
  const items = orders.flatMap(o => o.items).filter(it => it.status !== 'cancelled');
  const disc = Math.max(0, Number(sess.subtotal || 0) - Number(sess.total_amount || 0));
  return `
    <div style="text-align:center; border-bottom:1px dashed #000; padding-bottom:6px; margin-bottom:6px;">
      <div style="font-size:15px; font-weight:bold;">${escapeHtml(s.shop_name || 'QUÁN CAFE')}</div>
      ${s.shop_address ? `<div>${escapeHtml(s.shop_address)}</div>` : ''}
      ${s.shop_phone ? `<div>ĐT: ${escapeHtml(s.shop_phone)}</div>` : ''}
    </div>
    <div style="margin-bottom:6px;">
      <div><strong>HÓA ĐƠN THANH TOÁN</strong></div>
      <div>Bàn: ${escapeHtml(tableName)} • Mã: HD-${String(sess.id).padStart(4, '0')}</div>
      <div>Giờ: ${escapeHtml(sess.closed_at || sess.opened_at || '')}</div>
    </div>
    <table style="width:100%; border-collapse:collapse; border-top:1px dashed #000; border-bottom:1px dashed #000;">
      <tbody>
        ${items.map(it => `
          <tr>
            <td style="padding:3px 0;">${it.quantity}x ${escapeHtml(it.item_name)} ${it.size_name ? '('+escapeHtml(it.size_name)+')' : ''}</td>
            <td style="text-align:right; padding:3px 0;">${formatVND(it.line_total)}</td>
          </tr>
        `).join('')}
      </tbody>
    </table>
    <div style="margin-top:6px;">
      <div style="display:flex; justify-content:space-between;"><span>Tạm tính:</span><span>${formatVND(sess.subtotal)}</span></div>
      ${disc > 0 ? `<div style="display:flex; justify-content:space-between;"><span>Giảm giá:</span><span>-${formatVND(disc)}</span></div>` : ''}
      <div style="display:flex; justify-content:space-between; font-size:14px; font-weight:bold; margin-top:4px;">
        <span>TỔNG CỘNG:</span><span>${formatVND(sess.total_amount)}</span>
      </div>
    </div>
    <div style="text-align:center; margin-top:10px; border-top:1px dashed #000; padding-top:6px;">
      Cảm ơn quý khách & Hẹn gặp lại!
    </div>
  `;
}

function printReceiptFromDetail() {
  const d = adminState.selectedTableDetail;
  if (!d || !d.session) return;
  document.getElementById('printArea').innerHTML = renderReceiptHtml(d.table.name, d.session, d.orders);
  document.body.classList.add('printing-receipt');
  window.print();
  setTimeout(() => document.body.classList.remove('printing-receipt'), 600);
}

function printSavedBill(billId) {
  const bill = (adminState.lastReport?.bills || []).find(b => b.id === billId);
  if (!bill) return;
  document.getElementById('printArea').innerHTML = renderReceiptHtml(bill.table_name, bill, bill.orders);
  document.body.classList.add('printing-receipt');
  window.print();
  setTimeout(() => document.body.classList.remove('printing-receipt'), 600);
}

/* ---------------- Tab 5: Cài đặt & Thông báo Điện thoại ---------------- */

function populateSettingsForm() {
  const s = adminState.settings;
  document.getElementById('setShopName').value = s.shop_name || '';
  document.getElementById('setShopSubtitle').value = s.shop_subtitle || '';
  document.getElementById('setShopPhone').value = s.shop_phone || '';
  document.getElementById('setShopAddress').value = s.shop_address || '';
  document.getElementById('setWifiName').value = s.wifi_name || '';
  document.getElementById('setWifiPassword').value = s.wifi_password || '';
  document.getElementById('setNewPin').value = '';
  document.getElementById('setAutoAccept').checked = s.auto_accept_order === '1';

  const bankSel = document.getElementById('setBankCode');
  bankSel.innerHTML = `<option value="">-- Chọn ngân hàng --</option>` + adminState.banks.map(b =>
    `<option value="${escapeHtml(b.code)}" ${s.bank_code === b.code ? 'selected' : ''}>${escapeHtml(b.name)}</option>`
  ).join('');
  document.getElementById('setBankAccount').value = s.bank_account || '';
  document.getElementById('setBankOwner').value = s.bank_owner || '';
  document.getElementById('setPublicBaseUrl').value = s.public_base_url || '';
  document.getElementById('setNtfyTopic').value = s.ntfy_topic || '';
  document.getElementById('setTgToken').value = s.telegram_bot_token || '';
  document.getElementById('setTgChatId').value = s.telegram_chat_id || '';

  const net = adminState.network || {};
  document.getElementById('networkInfoBox').innerHTML = `
    <div><strong>Link quản lý qua Wi-Fi quán:</strong> <code>${escapeHtml(net.lan_url || '')}/admin</code></div>
    <div style="margin-top:4px;"><strong>Link gốc tạo QR hiện tại:</strong> <code>${escapeHtml(net.base_url || '')}</code></div>
  `;
}

function collectSettingsPayload() {
  return {
    shop_name: document.getElementById('setShopName').value.trim(),
    shop_subtitle: document.getElementById('setShopSubtitle').value.trim(),
    shop_phone: document.getElementById('setShopPhone').value.trim(),
    shop_address: document.getElementById('setShopAddress').value.trim(),
    wifi_name: document.getElementById('setWifiName').value.trim(),
    wifi_password: document.getElementById('setWifiPassword').value.trim(),
    new_pin: document.getElementById('setNewPin').value.trim(),
    auto_accept_order: document.getElementById('setAutoAccept').checked ? '1' : '0',
    bank_code: document.getElementById('setBankCode').value,
    bank_account: document.getElementById('setBankAccount').value.trim(),
    bank_owner: document.getElementById('setBankOwner').value.trim(),
    public_base_url: document.getElementById('setPublicBaseUrl').value.trim(),
    ntfy_topic: document.getElementById('setNtfyTopic').value.trim(),
    telegram_bot_token: document.getElementById('setTgToken').value.trim(),
    telegram_chat_id: document.getElementById('setTgChatId').value.trim(),
  };
}

async function saveSettings() {
  try {
    const updated = await apiFetch('/api/admin/settings', {
      method: 'PUT',
      body: JSON.stringify(collectSettingsPayload()),
    });
    adminState.settings = updated;
    document.getElementById('setNewPin').value = '';
    showToast('Đã lưu cài đặt thành công!', 'success');
    loadDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function testNotify(channel) {
  try {
    await apiFetch('/api/admin/settings', {
      method: 'PUT',
      body: JSON.stringify(collectSettingsPayload()),
    });
    const res = await apiFetch('/api/admin/test-notify', {
      method: 'POST',
      body: JSON.stringify({ channel }),
    });
    showToast(res.message || 'Đã gửi tin nhắn thử!', 'success', 4500);
  } catch (err) {
    showToast(err.message, 'error', 5000);
  }
}

checkAuthOnStart();

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && adminState.authenticated) {
    loadDashboard();
    if (!adminState.sse || adminState.sse.readyState === EventSource.CLOSED) {
      connectAdminSSE();
    }
  }
});

setInterval(() => {
  if (!document.hidden && adminState.authenticated && (!adminState.sse || adminState.sse.readyState !== EventSource.OPEN)) {
    loadDashboard();
  }
}, 10000);
