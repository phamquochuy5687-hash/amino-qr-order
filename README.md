# Hệ Thống QR Order & Quản Lý Quán Cafe / Trà Sữa (0 Đồng)

Hệ thống gọi món bằng mã QR tại bàn hoàn chỉnh, miễn phí 100% chi phí thuê bao hàng tháng, không cần cài thư viện ngoài (chạy trực tiếp bằng Python 3 + SQLite).

## Tính năng chính

### Phía Khách Hàng (`/order?table=ban-01`)
- Quét mã QR trên bàn bằng Camera hoặc Zalo, mở ngay menu không cần tải app hay đăng nhập.
- Chọn món với đầy đủ tùy chọn: **Size (S/M/L)**, **Mức đường**, **Mức đá**, **Topping**, **Ghi chú món**.
- Tự động ẩn / báo *"Tạm hết"* với những món chủ quán đã tắt.
- Gửi đơn nhiều đợt, tự gom chung hóa đơn theo bàn và cập nhật trạng thái món trực tiếp (*Chờ xác nhận → Đang pha chế → Đã lên món*).
- Nút **Gọi nhân viên** (xin đá, khăn giấy, nước lọc...) và **Gọi tính tiền** (Tiền mặt hoặc **Chuyển khoản VietQR** tự điền sẵn đúng số tiền bàn).

### Phía Chủ Quán / Thu Ngân (`/admin` — PIN mặc định: `1234`)
- **Bàn & POS trực tiếp**: Sơ đồ bàn cập nhật theo thời gian thực (SSE), phát chuông **"Ting ting"** trên điện thoại/máy tính khi có đơn mới hoặc khách gọi tính tiền.
- **Nhận thông báo về Điện thoại 0 đồng (kể cả khi khóa màn hình)**: Hỗ trợ tích hợp miễn phí **ntfy.sh** và **Telegram Bot** trong mục *Cài đặt*.
- **Pha chế / Bếp**: Màn hình hàng đợi đồ uống theo thứ tự gọi trước làm trước.
- **Quản lý Thực đơn & Bàn**: Thêm/sửa/xóa món, tải ảnh từ máy, gạt công tắc *Còn/Hết món* 1 chạm, quản lý danh mục, topping, chuyển/gộp bàn, giảm giá.
- **Tạo & In mã QR hàng loạt**: Tự sinh mã QR chuẩn SVG cho từng bàn để in A4 dán lên bàn.
- **Thống kê doanh thu & Lịch sử hóa đơn**: Xem doanh thu tiền mặt/chuyển khoản, top món bán chạy, xem lại chi tiết từng bill, in hóa đơn K80 và xuất file Excel (CSV).

---

## Cách chạy nhanh trên Windows (0 đồng)

1. Mở thư mục dự án và nhấp đúp vào file `start_quan_cafe.bat` (hoặc mở terminal chạy `python app.py`).
2. Trình duyệt sẽ mở trang Quản lý tại `http://127.0.0.1:8000/admin` (mã PIN mặc định: `1234`).
3. Để mở trên **điện thoại của bạn** (cùng mạng Wi-Fi với máy tính): vào mục **Cài đặt** xem dòng *Link quản lý qua Wi-Fi quán* (dạng `http://192.168.x.x:8000/admin`), mở trên Chrome/Safari điện thoại và có thể bấm *"Thêm vào màn hình chính"* để dùng như một app.

> **Lưu ý tường lửa Windows (nếu điện thoại báo "mất quá nhiều thời gian để phản hồi" khi vào IP Wi-Fi):**
> Bấm chuột phải vào file `mo_cong_wifi.bat` → chọn **Run as administrator** để mở cổng `8000` (hoặc chạy 1 lần trong PowerShell Admin: `New-NetFirewallRule -DisplayName "AMINO QR Order 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Profile Any -Action Allow`).

---

## Cách cho khách dùng 4G/5G quét QR vẫn 0 đồng

- **Cách 1 (Dùng Cloudflare Tunnel miễn phí tại quán):**
  1. Tải `cloudflared` miễn phí từ Cloudflare về máy tính quán.
  2. Chạy song song lệnh: `cloudflared tunnel --url http://localhost:8000`
  3. Copy đường link `https://....trycloudflare.com` dán vào **Cài đặt → Link Public 4G/5G**, bấm Lưu rồi vào **Menu & QR → Cập nhật QR** để in dán bàn.
- **Cách 2 (Đưa lên Hosting miễn phí Render + Neon Database để có link CỐ ĐỊNH VĨNH VIỄN, không cần bật máy tính ở quán):**
  Xem hướng dẫn chi tiết từng bước trong file **[HUONG_DAN_DEPLOY_CLOUD.md](HUONG_DAN_DEPLOY_CLOUD.md)**. Dự án đã cấu hình sẵn `render.yaml`, `Procfile`, `requirements.txt` (`psycopg[binary]`) và hỗ trợ lưu dữ liệu + ảnh món ăn trực tiếp trong PostgreSQL.
