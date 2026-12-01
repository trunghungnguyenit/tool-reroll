# TFT License Admin

Công cụ quản lý Key offline cho **người bán** (không đưa cho khách). Đóng gói thành `TFT_License_Admin.exe` giống TFT Auto Buy.

## Chạy và đóng gói

| Việc                         | Lệnh                                                                                              |
| ---------------------------- | ------------------------------------------------------------------------------------------------- |
| Chạy từ mã nguồn             | `.\run_admin.bat` (hoặc `python -m tft_license_admin`)                                            |
| Đóng gói exe                 | `.\build_admin.bat` → `dist\admin\TFT_License_Admin.exe` (chạy test trước, test đỏ thì không build) |
| Cấp Key nhanh bằng dòng lệnh | `python tft_license_admin\keygen.py issue <MÃ MÁY> --customer "Huy" --days 30`                    |

> Trong **PowerShell** phải gõ `.\` trước tên file `.bat` (PowerShell không chạy file ở thư mục hiện tại nếu thiếu `.\`). Trong cmd hoặc bấm đúp trong Explorer thì không cần.

Dữ liệu **không nằm trong repo hay trong exe**: `%APPDATA%\TFT_License_Admin\` (đổi bằng `--data <thư mục>` hoặc biến `TFT_ADMIN_DATA`).

| File          | Nội dung                                                                                                   |
| ------------- | ---------------------------------------------------------------------------------------------------------- |
| `private.key` | Khóa riêng Ed25519. **Mất = không cấp được Key nữa; lộ = ai cũng tự cấp được Key.** Sao lưu ở nơi an toàn. |
| `admin.db`    | Khách hàng, thiết bị, Key đã cấp, lịch sử (SQLite)                                                         |
| `backups\`    | Tự sao lưu mỗi ngày khi mở công cụ, giữ 10 bản gần nhất                                                    |

Lần đầu mở, công cụ tìm `private.key` cũ (cạnh mã nguồn, cạnh exe, hoặc `Desktop\tft_license_admin`) và **sao chép** vào thư mục dữ liệu (file gốc giữ nguyên); nếu cạnh nó có `issued.csv` thì hỏi có nhập sổ cũ không.

## Các trang

| Trang          | Việc làm được                                                                                                                   |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Tổng quan      | Số khách, máy đang dùng, sắp hết hạn (≤ 7 ngày), Key chờ kích hoạt / quá hạn nhập, doanh thu tháng, tiền chưa thu               |
| Khách hàng     | Hồ sơ (tên, liên hệ, nhãn, ghi chú), danh sách máy, Key và lịch sử của từng khách; lưu trữ / khôi phục                          |
| Key & Thiết bị | Mọi máy và mọi Key của mọi khách, lọc theo trạng thái; Gia hạn, Cấp lại, Đổi máy, Thu hồi; sao chép Key hoặc tin nhắn gửi khách |
| Lịch sử        | Nhật ký cấp Key, giao Key, ghi nhận kích hoạt, đổi máy, thu hồi; xuất sổ Key ra CSV                                             |
| Cài đặt        | Khóa công khai (có khớp app TFT Auto Buy không), hạn nhập mặc định, sao lưu, nhập sổ cũ                                         |

`Ctrl+N` = Cấp Key mới, `Ctrl+F` = tìm.

## Quy trình

1. Khách mở TFT Auto Buy → hộp thoại hiện **Mã máy** → gửi cho bạn.
2. **＋ Cấp Key mới**: chọn khách (hoặc thêm khách), dán Mã máy, chọn gói **30 / 60 / 90 / 180 ngày / 1 năm** (hoặc số ngày tùy ý), hạn nhập Key, giá. Bấm **Sao chép tin nhắn gửi khách** rồi gửi.
3. Khách dán Key → bấm Kích hoạt. **Số ngày dùng bắt đầu đếm từ lúc đó**, không phải lúc bạn cấp Key.
4. Khi khách báo đã kích hoạt: **Ghi nhận trạng thái → Khách báo đã kích hoạt** (nhập thời điểm). Từ đó công cụ ước tính được ngày hết hạn.

### Gia hạn, cấp lại, đổi máy, thu hồi

| Tình huống                      | Làm gì                               | Kết quả                                                                                                                                       |
| ------------------------------- | ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| Khách mua thêm ngày             | Máy → **Gia hạn**                    | Key mới; khi khách dán, số ngày được **cộng dồn** vào hạn đang có (đã hết hạn thì tính từ lúc dán). Dán Key tại _Nâng cao → Nhập Key gia hạn_ |
| Khách mất Key / quá hạn nhập    | Máy → **Cấp lại Key**                | Key mới cùng gói, không tính thêm tiền; Key cũ đánh dấu "đã thay thế"                                                                         |
| Khách đổi máy / cài lại Windows | Máy cũ → **Đổi máy**, dán Mã máy mới | Key mới cho máy mới với số ngày còn lại; máy cũ bị ngưng; tùy chọn kèm **Key thu hồi** cho máy cũ                                             |
| Muốn dừng một máy               | Máy → **Thu hồi**                    | Key thu hồi: khách dán vào thì giấy phép trên máy đó mất hiệu lực                                                                             |

**Giới hạn 1 thiết bị**: mỗi Key chỉ chạy trên đúng Mã máy ghi trong Key, và mỗi Mã máy chỉ thuộc một khách. Khách nhiều máy thì cấp nhiều Key (mỗi máy một Key).

## Những điều phải biết (vì app chạy hoàn toàn offline)

- **Admin không tự biết khách đã kích hoạt chưa.** "Đã giao" / "Đã kích hoạt" và ngày kích hoạt do bạn ghi tay; ngày hết hạn hiển thị là **ước tính** theo ngày bạn ghi, cùng công thức app khách dùng (`hạn mới = max(hạn đang có, lúc kích hoạt) + số ngày`).
- **Không hủy được Key đã gửi.** "Cấp lại" chỉ đánh dấu Key cũ trong sổ; Key cũ vẫn nhập được tới hạn nhập của nó. Muốn chắc chắn, dùng Key thu hồi (chỉ có tác dụng khi khách dán được).
- **Giờ máy là nguồn thời gian duy nhất.** App ghi nhận lần chạy gần nhất và chặn khi giờ bị chỉnh lùi; bị chặn nhầm thì cấp Key gia hạn để đặt lại. Các giới hạn khác của giấy phép offline (file giấy phép không ký riêng nên người rành kỹ thuật sửa được...) ghi ở `LUONG_CHAY.md`, mục "Giới hạn đã chấp nhận của giấy phép".
- Khóa ký đã được **đổi** so với bản cũ: Key và giấy phép v1 (ký bằng khóa cũ) không còn hợp lệ với bản TFT Auto Buy mới. Mọi khách cũ phải được **cấp lại Key v2** (mã máy mới lấy từ bản mới); sổ cũ nhập vào chỉ để tra cứu.
- Đổi khóa riêng = build lại app khách với khóa công khai mới và cấp lại Key cho mọi khách. Trang Cài đặt cảnh báo nếu khóa đang dùng không khớp `PUBLIC_KEY_B64` trong `core/license.py`.
