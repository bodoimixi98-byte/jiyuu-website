# Jiyu — Thanh toán payOS & Bảo vệ file mod

Hệ thống đã được tùy biến để bán bản mod **Attack on Titan 3 Việt hóa** qua cổng **payOS**, kết hợp nhiều lớp bảo vệ chống chia sẻ link và truy vết phát tán file.

## 1. Cấu trúc tệp
- [HTML/Jiyu.html](HTML/Jiyu.html): Giao diện bán hàng (tự động bật form payOS khi chạy qua server `https://` hoặc `http://localhost`; nếu mở trực tiếp bằng `file://` sẽ tự quay về chế độ nhắn tin Facebook/Zalo).
- [server.py](server.py): Máy chủ Python thuần (không cần cài thêm thư viện ngoài) xử lý tạo đơn payOS, nhận webhook, kiểm tra trạng thái đơn và phát file mod có watermark.
- [payos_core.py](payos_core.py): Xử lý chữ ký HMAC-SHA256 chuẩn payOS v2, lưu đơn SQLite, khóa trình duyệt tải lần đầu, nhúng watermark 3 lớp vào file `.zip` và gửi email SMTP (tùy chọn).
- [tools/trace_leak.py](tools/trace_leak.py): Công cụ giúp bạn quét file `.zip` bị lộ trên mạng để truy ra đúng mã đơn payOS & email đã tải file đó.
- [.env.example](.env.example): Mẫu cấu hình khóa payOS, đường dẫn file mod và email.

## 2. Các lớp bảo mật file đã tích hợp
1. **Không lộ link gốc:** File mod nằm trong thư mục `storage/` trên server, khách không bao giờ thấy link Google Drive/Mega.
2. **Vé tải ký HMAC + Hạn 24 giờ + Tối đa 3 lượt:** Vé tải (`orderCode.hmac`) chỉ cấp sau khi payOS xác nhận đã nhận đủ `25.000₫`.
3. **Khóa theo trình duyệt tải lần đầu:** Lần tải đầu tiên sẽ gắn cookie `HttpOnly` riêng cho trình duyệt đó. Nếu người mua copy link gửi cho người khác mở trên máy/trình duyệt khác, hệ thống sẽ từ chối.
4. **Đánh dấu bản quyền cá nhân (Forensic Watermark) cho mỗi đơn hàng:** Khi đặt file mod dạng `.zip` tại `storage/AOT3-VietHoa-Jiyu.zip`, server tự động tạo bản tải riêng cho từng đơn hàng (không sửa đổi file nhị phân của game) với 3 dấu vết:
   - Comment ẩn trong header file `.zip` (`JIYU-WM|...`)
   - Tệp metadata `.jiyu_license`
   - Watermark ẩn bằng ký tự zero-width trong `JIYU_BAN_QUYEN.txt`

## 3. Hướng dẫn cài đặt & chạy

### Bước 1: Tạo tệp `.env`
Sao chép `.env.example` thành `.env` và điền thông tin từ trang quản trị [my.payos.vn](https://my.payos.vn):
- `PAYOS_CLIENT_ID`
- `PAYOS_API_KEY`
- `PAYOS_CHECKSUM_KEY`
- Đổi `APP_SECRET` và `WATERMARK_SECRET` thành chuỗi ngẫu nhiên dài.
- Nếu chạy trên domain thật (ví dụ `https://jiyumod.vn`), đặt `APP_BASE_URL=https://jiyumod.vn`.

### Bước 2: Đặt file mod vào thư mục `storage/`
Đặt tệp nén mod của bạn vào `storage/AOT3-VietHoa-Jiyu.zip` (hoặc chỉnh `MOD_FILE_PATH` trong `.env`). Khuyến nghị dùng định dạng `.zip` để bật tự động gắn watermark theo từng đơn hàng.

### Bước 3: Chạy máy chủ
```powershell
python server.py
```
Mở trình duyệt vào `http://localhost:8000` (hoặc domain HTTPS của bạn).

### Bước 4: Cấu hình Webhook trên payOS (khi đưa lên mạng)
Trong kênh thanh toán tại `my.payos.vn`, cấu hình Webhook URL trỏ về:
```text
https://ten-mien-cua-ban/api/payos-webhook
```
*(Ngoài webhook, khi payOS chuyển hướng khách về `returnUrl`, backend cũng tự gọi API `GET /v2/payment-requests/{orderCode}` để xác nhận ngay lập tức trong trường hợp webhook chậm hoặc test trên `localhost`.)*

### Bước 5: Kiểm tra nếu phát hiện file bị phát tán
```powershell
python tools/trace_leak.py duong-dan/toi/file-bi-leak.zip
```
Lệnh này sẽ giải mã watermark trong file (kể cả watermark ẩn trong `.txt`) và đối chiếu với `data/orders.db` để hiển thị mã đơn payOS, email, thời gian thanh toán và lịch sử IP tải file.
