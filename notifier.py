"""Gửi thông báo đơn hàng và yêu cầu phục vụ về điện thoại chủ quán miễn phí.

Hỗ trợ hai kênh hoàn toàn miễn phí:
1. Telegram Bot (gửi tin nhắn tức thì vào Telegram cá nhân hoặc nhóm quán).
2. ntfy.sh (ứng dụng push notification miễn phí trên Android/iOS, báo chuông cả khi tắt màn hình).
"""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
from typing import Any

from utils import format_vnd


def _encode_rfc2047(text: str) -> str:
    """Mã hóa tiêu đề UTF-8 an toàn cho HTTP header (tránh lỗi latin-1)."""
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return f"=?utf-8?B?{b64}?="


def _post_telegram(bot_token: str, chat_id: str, message: str) -> tuple[bool, str]:
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()
    if not token or not cid:
        return False, "Chưa cấu hình Telegram Bot Token hoặc Chat ID."
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": cid, "text": message}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if 200 <= resp.status < 300:
                return True, "Đã gửi Telegram thành công."
            return False, f"Telegram trả về mã {resp.status}"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        return False, f"Lỗi Telegram ({exc.code}): {detail[:180]}"
    except Exception as exc:
        return False, f"Không kết nối được Telegram: {exc}"


def _post_ntfy(topic: str, title: str, message: str, priority: str = "high", tags: str = "coffee,bell") -> tuple[bool, str]:
    clean_topic = (topic or "").strip().lstrip("/")
    if not clean_topic:
        return False, "Chưa cấu hình tên kênh ntfy.sh."
    url = f"https://ntfy.sh/{clean_topic}"
    req = urllib.request.Request(
        url,
        data=message.encode("utf-8"),
        headers={
            "Title": _encode_rfc2047(title),
            "Priority": priority,
            "Tags": tags,
            "Content-Type": "text/plain; charset=utf-8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if 200 <= resp.status < 300:
                return True, "Đã gửi ntfy.sh thành công."
            return False, f"ntfy trả về mã {resp.status}"
    except Exception as exc:
        return False, f"Không kết nối được ntfy.sh: {exc}"


def dispatch_phone_notifications(
    settings: dict[str, str],
    title: str,
    message: str,
    priority: str = "high",
    tags: str = "coffee,bell",
) -> None:
    """Chạy nền việc gửi thông báo tới Telegram và/hoặc ntfy.sh để không làm chậm khách đặt món."""
    token = settings.get("telegram_bot_token", "").strip()
    chat_id = settings.get("telegram_chat_id", "").strip()
    ntfy_topic = settings.get("ntfy_topic", "").strip()

    if not ((token and chat_id) or ntfy_topic):
        return

    def _worker() -> None:
        if token and chat_id:
            _post_telegram(token, chat_id, f"{title}\n\n{message}")
        if ntfy_topic:
            _post_ntfy(ntfy_topic, title, message, priority=priority, tags=tags)

    threading.Thread(target=_worker, daemon=True).start()


def send_test_notification(settings: dict[str, str], channel: str) -> tuple[bool, str]:
    """Gửi tin nhắn kiểm tra ngay lập tức và trả về kết quả cho trang Cài đặt."""
    shop_name = settings.get("shop_name", "Quán Cafe QR")
    title = f"[{shop_name}] Kiểm tra thông báo"
    msg = (
        f"Xin chào! Đây là tin nhắn thử từ hệ thống QR Order của {shop_name}.\n"
        "Khi khách quét mã đặt món hoặc gọi tính tiền, thông báo sẽ báo về đây ngay lập tức!"
    )
    if channel == "telegram":
        return _post_telegram(
            settings.get("telegram_bot_token", ""),
            settings.get("telegram_chat_id", ""),
            f"{title}\n\n{msg}",
        )
    if channel == "ntfy":
        return _post_ntfy(settings.get("ntfy_topic", ""), title, msg, priority="high", tags="white_check_mark")
    return False, "Kênh thông báo không hợp lệ."


def format_new_order_message(order_data: dict[str, Any], session_total: int) -> tuple[str, str]:
    """Định dạng nội dung thông báo khi có đơn gọi món mới."""
    table_name = order_data.get("table_name", "Bàn")
    order_code = order_data.get("order_code", "")
    title = f"🔔 ĐƠN MỚI {order_code} - {table_name}"
    lines: list[str] = []
    for item in order_data.get("items", []):
        opts: list[str] = []
        if item.get("size_name"):
            opts.append(f"Size {item['size_name']}")
        if item.get("sugar_level"):
            opts.append(f"Đường {item['sugar_level']}")
        if item.get("ice_level"):
            opts.append(f"Đá {item['ice_level']}")
        toppings = item.get("toppings") or []
        if toppings:
            opts.append("+" + ", ".join(t["name"] for t in toppings))
        opt_str = f" ({' | '.join(opts)})" if opts else ""
        note_str = f"\n   📝 {item['note']}" if item.get("note") else ""
        lines.append(
            f"• {item['quantity']}x {item['item_name']}{opt_str} — {format_vnd(item['line_total'])}{note_str}"
        )
    if order_data.get("note"):
        lines.append(f"💬 Ghi chú đơn: {order_data['note']}")
    lines.append(f"💵 Đơn này: {format_vnd(order_data.get('total_amount', 0))}")
    lines.append(f"💰 Tổng tạm tính bàn: {format_vnd(session_total)}")
    return title, "\n".join(lines)


def format_service_request_message(
    table_name: str,
    request_type: str,
    message: str,
    payment_method: str,
    session_total: int,
) -> tuple[str, str, str]:
    """Định dạng thông báo khi khách bấm gọi nhân viên hoặc gọi tính tiền."""
    if request_type == "request_bill":
        method_label = "Chuyển khoản VietQR" if payment_method == "transfer" else "Tiền mặt"
        title = f"💸 GỌI TÍNH TIỀN - {table_name}"
        body = (
            f"Khách tại {table_name} yêu cầu tính tiền.\n"
            f"• Hình thức: {method_label}\n"
            f"• Tổng thanh toán: {format_vnd(session_total)}"
        )
        if message:
            body += f"\n• Ghi chú: {message}"
        return title, body, "urgent"

    title = f"🙋 GỌI PHỤC VỤ - {table_name}"
    body = f"Khách tại {table_name} đang gọi nhân viên.\n• Nội dung: {message or 'Cần hỗ trợ tại bàn'}"
    return title, body, "high"
