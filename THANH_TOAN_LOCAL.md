# Nhận tiền trực tiếp trên Jiyu

## Xác nhận đơn tại máy Windows

1. Mở ứng dụng ngân hàng hoặc MoMo của chính bạn. Tìm giao dịch **đã ghi có** và kiểm tra tên kênh, tài khoản nhận, số tiền, thời điểm, nội dung và mã giao dịch. Ảnh biên lai do khách gửi không thay thế được bước này.
2. Mở [Doi-chieu.cmd](Doi-chieu.cmd) tại thư mục dự án. Nhập mã đơn đầy đủ, gồm `JIYU` và 15 chữ số, từ nội dung chuyển tiền. So sánh thông tin vừa hiện với giao dịch trong ứng dụng. Nếu khác, đóng cửa sổ để dừng.
3. Nhập số tiền thực nhận bằng chữ số và mã giao dịch ngân hàng hoặc ví. Chỉ gõ `XAC NHAN` khi các thông tin khớp. Máy sẽ ghi nhận đơn, cho khách kiểm tra trên web và thử gửi email. Với sản phẩm cần kích hoạt thủ công, chủ shop vẫn phải giao dịch vụ cho khách.
4. Nếu gửi email lỗi, mở lại đúng đơn và gõ `GUI` khi được hỏi. Không xác nhận giao dịch lần nữa. Khách có thể mở lại liên kết đơn trên trình duyệt đã mua hoặc xem đơn gắn với tài khoản của mình.

Nếu khách nhập thiếu mã, chuyển nhầm số tiền, chuyển hai lần hoặc dùng liên kết payOS cũ, kiểm tra riêng với bên nhận. Không tự ghép giao dịch chỉ theo số tiền. Khi đang chạy chế độ trực tiếp, hệ thống giữ lịch sử cũ và ngừng xác nhận payOS tự động.

## Khách thanh toán bằng QR

Khách chọn KienlongBank, Techcombank hoặc MoMo rồi tạo đơn. Web hiện riêng mã QR cùng thẻ chủ tài khoản, số tài khoản hoặc số ví, mã đơn và số tiền. Mã tĩnh giữ nguyên dữ liệu gốc. Khách cần tự nhập tiền và dùng nguyên mã đơn làm nội dung chuyển tiền. Với MoMo, mã tài khoản nhận qua QR có thể khác số điện thoại của ví. Yêu cầu khách kiểm tra tên người nhận trong ứng dụng trước khi chuyển.

Máy cập nhật trạng thái khi nhận được xác nhận. Nút kiểm tra trên web chỉ đọc trạng thái. Máy không có quyền đọc tài khoản ngân hàng hoặc ví qua số tài khoản, mã QR hay ảnh biên lai. Giao diện vẫn dùng Cloudflare và thông báo dùng SMTP đã cấu hình.

## Dữ liệu và khởi động

- Giữ máy chủ Windows có mạng. Để khởi động lại sau khi tắt máy, mở [Bat-Jiyuu.cmd](Bat-Jiyuu.cmd) một lần. Máy dùng Python trong `.venv`. Nếu cần tạo lại, chạy `python -m venv .venv` rồi chạy `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
- Cấu hình nhận trực tiếp trong `.env` dùng `PAYMENT_MODE=local`, `PAYOS_MOCK=0`, `MOMO_ENV=off`, `RECEIVER_NAME`, `KLB_ACCOUNT`, `TCB_ACCOUNT` và `MOMO_PHONE`. Giữ số 0 đầu. Không nhập mật khẩu ngân hàng, PIN hoặc OTP.
- Máy đọc các chuỗi VietQR gốc từ `.local/qr-jiyu.json` theo các khóa `klb`, `tcb`, `momo_wallet`. Khi `LOCAL_QR_SHA256` đã đặt, máy so sánh SHA-256 của tệp, kiểm tra mã ngân hàng, số tài khoản ngân hàng và mã kiểm tra của QR trước khi khởi động. Nếu có lỗi, khôi phục bản đã kiểm chứng. Chỉ cập nhật dấu kiểm tra sau khi tự xác minh đích nhận qua ứng dụng chính thức. Dấu kiểm tra không bảo vệ được khi cả tệp và cấu hình cùng bị sửa.
- Nếu bỏ trống `LOCAL_QR_SHA256`, ứng dụng chuyển sang tạo VietQR ngân hàng theo đơn khi có thư viện QR và dùng số ví cho MoMo. Để dùng ba mã gốc, hãy giữ giá trị SHA-256 đã đặt.
- Sao lưu riêng cơ sở dữ liệu SQLite bằng chức năng backup của SQLite, tệp nhận tiền, `.env`, token tunnel và tệp giao hàng. Giới hạn quyền truy cập và mã hóa bản sao lưu. Các tệp riêng tư không được đưa lên Git hoặc thư mục web.

## Tùy chọn đối chiếu tệp

Máy theo dõi thư mục `giao-dich` cạnh cơ sở dữ liệu, mặc định là `data/giao-dich`. **Bất cứ ai ghi được tệp vào đó đều có thể xác nhận đơn.** Chỉ cho phép chủ máy và tiến trình máy chủ ghi vào thư mục này. Để trống nếu đang đối chiếu thủ công. Không lưu tệp khách gửi vào đây.

Khi có nguồn báo có đáng tin cậy, chuẩn hóa thành CSV UTF-8 với tiêu đề chính xác theo thứ tự dưới đây, ghi hoàn chỉnh ở thư mục riêng rồi chuyển tệp vào. Đây là định dạng nội bộ, không mặc định tương thích với tệp xuất của ngân hàng.

```csv
method,account,transaction_id,amount,currency,direction,status,memo,booked_at
```

- `method` nhận `klb`, `tcb` hoặc `momo_wallet`. `account` là số tài khoản hoặc số điện thoại ví trong cấu hình.
- Mã giao dịch phải duy nhất trên từng kênh. Số tiền là số nguyên VND, không phân cách hàng nghìn. Các trường tiếp theo lần lượt là `VND`, `CREDIT`, `BOOKED`.
- Nội dung có duy nhất một mã đơn. Thời điểm ghi có theo ISO 8601 có múi giờ, sau lúc tạo đơn và không ở tương lai. Kiểm tra riêng các dòng bị từ chối.

Muốn tự động hoàn toàn, cần nguồn giao dịch chính thức do ngân hàng hoặc ví cho phép. API ở đây là kết nối để máy chủ nhận dữ liệu ghi có có thể kiểm chứng. Hiện không có kết nối đó. Tùy chọn doanh nghiệp có [quy trình tích hợp MoMo](https://developers.momo.vn/v3/vi/docs/payment/onboarding/integration-process/) riêng, đang tắt.

## Bảo mật hằng ngày

- Bật xác minh hai bước cho email, GitHub và Cloudflare. Kiểm tra thiết bị, địa chỉ khôi phục, bộ lọc và chuyển tiếp trong [hướng dẫn Google](https://support.google.com/accounts/answer/6294825?hl=vi). Dùng thông tin SMTP riêng và thu hồi khi nghi lộ.
- Không xin mật khẩu hoặc OTP của khách. Giới hạn đăng nhập và kiểm tra quyền xem đơn hỗ trợ bảo vệ khách. Xác minh email và khả năng thu hồi phiên đăng nhập từ xa là các bước tiếp theo cần cân nhắc theo [OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html).
- Cập nhật Windows và quét tệp tải về, nhất là bản mod, trước khi phát hành bằng [Microsoft Defender](https://support.microsoft.com/vi-vn/windows/security/threat-malware-protection/virus-and-threat-protection-in-the-windows-security-app). Khi nghi máy bị xâm nhập hoặc QR bị thay, ngừng nhận đơn, cô lập máy, đổi các khóa liên quan từ máy sạch và kiểm tra lại đích nhận tiền.
