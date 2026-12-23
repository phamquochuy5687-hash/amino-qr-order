/* Tiện ích dùng chung cho phía Khách hàng và Chủ quán */

function formatVND(amount) {
  const n = Math.round(Number(amount || 0));
  return n.toLocaleString('vi-VN') + 'đ';
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function showToast(message, type = 'default', duration = 3400) {
  let container = document.getElementById('toastContainer');
  if (!container) {
    container = document.createElement('div');
    container.id = 'toastContainer';
    container.className = 'toast-container';
    document.body.appendChild(container);
  }
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    setTimeout(() => el.remove(), 220);
  }, duration);
}

async function apiFetch(url, options = {}) {
  const token = sessionStorage.getItem('admin_token') || localStorage.getItem('admin_token') || '';
  const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
  if (token && url.startsWith('/api/admin')) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  const resp = await fetch(url, Object.assign({}, options, { headers }));
  const contentType = resp.headers.get('Content-Type') || '';
  const data = contentType.includes('application/json') ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const msg = (data && data.error) ? data.error : `Lỗi HTTP ${resp.status}`;
    const err = new Error(msg);
    err.status = resp.status;
    throw err;
  }
  return data;
}

function statusLabel(status) {
  const map = {
    pending: { text: 'Chờ xác nhận', cls: 'badge-warning' },
    preparing: { text: 'Đang pha chế', cls: 'badge-primary' },
    served: { text: 'Đã lên món', cls: 'badge-success' },
    cancelled: { text: 'Đã hủy', cls: 'badge-muted' },
  };
  return map[status] || { text: status, cls: 'badge-muted' };
}
