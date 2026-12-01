"""Dòng lệnh tiện dụng (không có trong exe): cấp Key nhanh không cần mở giao diện. Dùng CHUNG dữ liệu với công cụ Admin
(khóa riêng + sổ khách ở %APPDATA%\\TFT_License_Admin, đổi bằng --data hoặc biến TFT_ADMIN_DATA), nên mọi Key cấp ở đây hiện luôn trong giao diện.

  python tft_license_admin/keygen.py issue <MÃ MÁY> --customer "Huy" --days 30            cấp Key 30 ngày (hạn nhập mặc định 24 giờ)
  python tft_license_admin/keygen.py issue <MÃ MÁY> --customer "Huy" --days 365 --hours 72 --price 500000 --paid
  python tft_license_admin/keygen.py list                                                  các Key đã cấp
Chưa có khóa riêng thì mở công cụ Admin một lần để thiết lập (nhập khóa cũ hoặc tạo mới)."""

import argparse
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # chạy trực tiếp: thêm thư mục gốc repo để import core/tft_license_admin

from tft_license_admin import keystore, paths  # noqa: E402
from tft_license_admin.service import AdminError, LicenseService, fmt_ts, plan_label  # noqa: E402
from tft_license_admin.store import Store  # noqa: E402


def open_service(data: str | None) -> tuple[LicenseService, Store]:
    base = paths.data_dir(data)
    try:
        key = keystore.load(paths.key_path(base))
    except keystore.KeyStoreError as e:
        sys.exit(f"{e}\nMở công cụ Admin (.\\run_admin.bat trong PowerShell) một lần để thiết lập khóa.")
    if not keystore.matches_app(key):
        sys.exit("Khóa riêng này KHÔNG khớp khóa công khai trong app (core/license.py): Key cấp ra sẽ bị app báo 'sai chữ ký'.\n"
                 "Mở công cụ Admin (.\\run_admin.bat trong PowerShell) để chọn đúng khóa.")
    store = Store(paths.db_path(base))
    return LicenseService(store, key), store


def cmd_issue(service: LicenseService, args) -> int:
    customer = next((c for c in service.customers() if c["name"].lower() == " ".join(args.customer.split()).lower()), None)
    cid = customer["id"] if customer else service.add_customer(args.customer)
    row = service.issue(cid, args.machine_code, args.days, args.hours, args.price, args.paid, args.note)
    print(f"Key {plan_label(row['days'])} cho {args.customer} (nhập trước {fmt_ts(row['entry_expires_at'])}):\n")
    print(row["key_text"])
    return 0


def cmd_list(service: LicenseService, _args) -> int:
    for r in service.licenses():
        print(f"#{r['id']:<4} {r['customer_name']:<20} {r['machine_code']}  {plan_label(r['days']) if r['kind'] == 'activate' else 'thu hồi':<12} {r['status_text']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", help="thư mục dữ liệu của công cụ Admin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("issue", help="cấp Key mới")
    p.add_argument("machine_code")
    p.add_argument("--customer", required=True, help="tên khách (chưa có thì tự tạo)")
    p.add_argument("--days", type=int, default=30, help="số ngày dùng, tính từ lúc khách kích hoạt (mặc định 30)")
    p.add_argument("--hours", type=int, default=24, help="hạn NHẬP Key, tính bằng giờ (mặc định 24)")
    p.add_argument("--price", type=int, default=0)
    p.add_argument("--paid", action="store_true")
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_issue)
    sub.add_parser("list", help="liệt kê Key đã cấp").set_defaults(fn=cmd_list)
    args = ap.parse_args(argv)
    service, store = open_service(args.data)
    try:
        return args.fn(service, args)
    except AdminError as e:
        print(f"Lỗi: {e}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
