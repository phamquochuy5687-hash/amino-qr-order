"""Tiện ích dùng chung cho hệ thống QR Order."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import socket
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any


# Danh sách ngân hàng phổ biến tại Việt Nam hỗ trợ VietQR chuẩn NAPAS
VIETNAM_BANKS = [
    {"code": "MB", "name": "MB Bank (Quân Đội)"},
    {"code": "VCB", "name": "Vietcombank"},
    {"code": "TCB", "name": "Techcombank"},
    {"code": "BIDV", "name": "BIDV"},
    {"code": "ICB", "name": "VietinBank"},
    {"code": "ACB", "name": "ACB (Á Châu)"},
    {"code": "VPB", "name": "VPBank"},
    {"code": "TPB", "name": "TPBank"},
    {"code": "STB", "name": "Sacombank"},
    {"code": "HDB", "name": "HDBank"},
    {"code": "VIB", "name": "VIB"},
    {"code": "MSB", "name": "MSB (Hàng Hải)"},
    {"code": "OCB", "name": "OCB (Phương Đông)"},
    {"code": "SHB", "name": "SHB"},
    {"code": "LPB", "name": "LPBank (Bưu điện Liên Việt)"},
    {"code": "SEA", "name": "SeABank"},
    {"code": "EIB", "name": "Eximbank"},
    {"code": "CAKE", "name": "CAKE by VPBank"},
    {"code": "Ubank", "name": "Ubank by VPBank"},
    {"code": "TIMO", "name": "Timo (BVBank)"},
    {"code": "VBA", "name": "Agribank"},
]


VN_TZ = timezone(timedelta(hours=int(os.environ.get("TZ_OFFSET_HOURS", "7"))))


def now_iso() -> str:
    """Trả về thời gian hiện tại theo giờ Việt Nam (UTC+7) dạng YYYY-MM-DD HH:MM:SS."""
    return datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def today_date() -> str:
    """Trả về ngày hôm nay theo giờ Việt Nam (UTC+7) dạng YYYY-MM-DD."""
    return datetime.now(VN_TZ).strftime("%Y-%m-%d")


def format_vnd(amount: int | float) -> str:
    """Định dạng tiền tệ VND kiểu 35.000đ."""
    val = int(round(amount or 0))
    return f"{val:,}".replace(",", ".") + "đ"


def slugify_table_code(text: str) -> str:
    """Chuyển tên bàn thành mã đường dẫn an toàn (vd: 'Bàn 01' -> 'ban-01')."""
    replacements = {
        "à": "a", "á": "a", "ả": "a", "ã": "a", "ạ": "a",
        "ă": "a", "ằ": "a", "ắ": "a", "ẳ": "a", "ẵ": "a", "ặ": "a",
        "â": "a", "ầ": "a", "ấ": "a", "ẩ": "a", "ẫ": "a", "ậ": "a",
        "đ": "d",
        "è": "e", "é": "e", "ẻ": "e", "ẽ": "e", "ẹ": "e",
        "ê": "e", "ề": "e", "ế": "e", "ể": "e", "ễ": "e", "ệ": "e",
        "ì": "i", "í": "i", "ỉ": "i", "ĩ": "i", "ị": "i",
        "ò": "o", "ó": "o", "ỏ": "o", "õ": "o", "ọ": "o",
        "ô": "o", "ồ": "o", "ố": "o", "ổ": "o", "ỗ": "o", "ộ": "o",
        "ơ": "o", "ờ": "o", "ớ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
        "ù": "u", "ú": "u", "ủ": "u", "ũ": "u", "ụ": "u",
        "ư": "u", "ừ": "u", "ứ": "u", "ử": "u", "ữ": "u", "ự": "u",
        "ỳ": "y", "ý": "y", "ỷ": "y", "ỹ": "y", "ỵ": "y",
    }
    lowered = text.strip().lower()
    normalized = "".join(replacements.get(ch, ch) for ch in lowered)
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    return slug or f"ban-{int(time.time()) % 10000}"


def get_lan_ip() -> str:
    """Tìm địa chỉ IP mạng LAN/Wi-Fi của máy chủ để các thiết bị trong quán truy cập."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()

    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def build_vietqr_url(
    bank_code: str,
    account_no: str,
    amount: int,
    add_info: str,
    account_name: str = "",
    template: str = "compact2",
) -> str:
    """Tạo URL ảnh VietQR miễn phí theo chuẩn img.vietqr.io."""
    bank = (bank_code or "").strip()
    acc = re.sub(r"\s+", "", account_no or "")
    if not bank or not acc:
        return ""
    safe_info = re.sub(r"[^A-Za-z0-9 ]+", "", add_info or "").strip()[:50]
    params: dict[str, str] = {}
    if amount and amount > 0:
        params["amount"] = str(int(amount))
    if safe_info:
        params["addInfo"] = safe_info
    if account_name.strip():
        params["accountName"] = account_name.strip()
    query = urllib.parse.urlencode(params)
    base = f"https://img.vietqr.io/image/{urllib.parse.quote(bank)}-{urllib.parse.quote(acc)}-{template}.png"
    return f"{base}?{query}" if query else base


def hash_pin(pin: str, secret: str) -> str:
    """Băm mã PIN bằng SHA-256 kèm salt để lưu an toàn."""
    return hashlib.sha256(f"{secret}:{pin}".encode("utf-8")).hexdigest()


def create_admin_token(secret: str, ttl_seconds: int = 86400 * 7) -> str:
    """Tạo token xác thực admin có chữ ký HMAC và thời hạn."""
    exp = int(time.time()) + ttl_seconds
    payload = str(exp)
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_admin_token(token: str, secret: str) -> bool:
    """Kiểm tra token xác thực admin còn hợp lệ và chưa hết hạn."""
    if not token or "." not in token:
        return False
    parts = token.split(".", 1)
    if len(parts) != 2:
        return False
    payload, sig = parts
    expected = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        return int(payload) >= int(time.time())
    except ValueError:
        return False


def safe_json_loads(raw: str | None, default: Any) -> Any:
    """Parse JSON an toàn, trả về giá trị mặc định nếu lỗi."""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def ensure_dir(path: str) -> None:
    """Đảm bảo thư mục tồn tại."""
    os.makedirs(path, exist_ok=True)
