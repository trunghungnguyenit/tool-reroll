"""Luật nghiệp vụ của công cụ Admin: khách hàng, thiết bị (1 Key = 1 máy), cấp Key, gia hạn, cấp lại, đổi máy, thu hồi, ghi nhận kích hoạt,
lịch sử, thống kê. Không phụ thuộc Qt: giao diện chỉ gọi lớp này, test chạy thẳng trên SQLite trong bộ nhớ.

Vì app khách chạy offline, admin KHÔNG tự biết khách đã kích hoạt hay chưa. Trạng thái "đã giao" / "đã kích hoạt" và ngày kích hoạt do admin
ghi tay (khi khách báo lại); hạn dùng hiển thị ở đây là ƯỚC TÍNH theo ngày đã ghi, cùng công thức app khách dùng:
hạn mới = max(hạn đang có, lúc kích hoạt) + số ngày của Key."""

import csv
import math
import time
from pathlib import Path

from nacl.signing import SigningKey

from core import license as lic

from .store import Store

DAY = 86400
PLANS = ((30, "30 ngày"), (60, "60 ngày"), (90, "90 ngày"), (180, "180 ngày"), (365, "1 năm"))
ENTRY_CHOICES = ((24, "24 giờ"), (72, "3 ngày"), (168, "7 ngày"))
DEFAULT_ENTRY_HOURS = 24
REVOKE_ENTRY_HOURS = 168
TAGS = ("Thường", "VIP", "Đại lý", "Dùng thử")
EXPIRING_DAYS = 7
SKEW_S = lic.CLOCK_SKEW_S
BACKUP_KEEP = 10

STATE_ISSUED, STATE_DELIVERED, STATE_ACTIVATED, STATE_VOID = "issued", "delivered", "activated", "void"
STATES = (STATE_ISSUED, STATE_DELIVERED, STATE_ACTIVATED, STATE_VOID)
KIND_ACTIVATE, KIND_REVOKE = "activate", "revoke"

REASON_LABELS = {"issue": "Cấp mới", "extend": "Gia hạn", "reissue": "Cấp lại", "move": "Đổi máy", "revoke": "Thu hồi", "legacy": "Bản cũ"}
EVENT_LABELS = {
    "customer_added": "Thêm khách", "customer_edited": "Sửa khách", "customer_archived": "Lưu trữ khách", "customer_restored": "Khôi phục khách",
    "device_added": "Thêm máy", "device_retired": "Ngưng máy", "device_revived": "Mở lại máy", "device_edited": "Sửa máy",
    "key_issued": "Cấp Key", "key_extended": "Gia hạn", "key_reissued": "Cấp lại Key", "key_moved": "Đổi máy", "key_revoked": "Cấp Key thu hồi",
    "state_delivered": "Đã giao Key", "state_activated": "Ghi nhận kích hoạt", "state_void": "Hủy Key", "state_issued": "Đặt lại trạng thái",
    "legacy_import": "Nhập sổ cũ", "backup": "Sao lưu", "export": "Xuất CSV",
}
ACTIVATION_EVENTS = ("key_issued", "key_extended", "key_reissued", "key_moved", "key_revoked",
                     "state_delivered", "state_activated", "state_void", "state_issued")


class AdminError(Exception):
    """Lỗi nghiệp vụ; nội dung là câu tiếng Việt hiển thị thẳng cho người dùng."""


# ------------------------------------------------------------------ định dạng hiển thị
def fmt_ts(ts: float | None) -> str:
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(ts)) if ts else "—"


def fmt_short(ts: float | None) -> str:
    return time.strftime("%d/%m/%y %H:%M", time.localtime(ts)) if ts else "—"


def fmt_date(ts: float | None) -> str:
    return time.strftime("%d/%m/%Y", time.localtime(ts)) if ts else "—"


def fmt_money(value: int) -> str:
    return f"{int(value):,}".replace(",", ".") + " đ"


def short_code(code: str) -> str:
    parts = code.split("-")
    return f"{parts[0]}-…-{parts[-1]}" if len(parts) > 2 else code


def plan_label(days: int | None) -> str:
    if days is None:
        return "Vĩnh viễn (bản cũ)"
    return dict(PLANS).get(days, f"{days} ngày")


def entry_label(hours: int | None) -> str:
    if hours is None:
        return "—"
    return dict(ENTRY_CHOICES).get(hours, f"{hours} giờ")


def _days_left(expiry: int, now: int) -> int:
    return max(0, math.ceil((expiry - now) / DAY))


class LicenseService:
    def __init__(self, store: Store, signing_key: SigningKey, clock=time.time):
        self.store = store
        self.key = signing_key
        self.clock = clock
        self.public = bytes(signing_key.verify_key)

    # ------------------------------------------------------------------ tiện ích
    def now(self) -> int:
        return int(self.clock())

    def _event(self, type_: str, customer_id=None, device_id=None, license_id=None, detail: str = "") -> None:
        self.store.insert("events", ts=self.now(), type=type_, customer_id=customer_id, device_id=device_id, license_id=license_id, detail=detail)

    @staticmethod
    def normalize_code(code: str) -> str:
        if not str(code).strip():
            raise AdminError("Hãy nhập Mã máy của khách (dạng XXXX-XXXX-…).")
        try:
            return lic.format_machine_code(lic.parse_machine_code(code))
        except lic.LicenseError:
            raise AdminError("Mã máy không đúng (chép thiếu hoặc sai ký tự). Hãy nhờ khách gửi lại nguyên văn từ hộp thoại Cần Key xác thực.") from None

    @staticmethod
    def _entry_hours(hours) -> int:
        if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= lic.MAX_ENTRY_TTL_S // 3600:
            raise AdminError(f"Hạn nhập Key phải từ 1 đến {lic.MAX_ENTRY_TTL_S // 3600} giờ.")
        return hours

    @staticmethod
    def _days(days) -> int:
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= lic.MAX_PLAN_DAYS:
            raise AdminError(f"Số ngày dùng phải từ 1 đến {lic.MAX_PLAN_DAYS}.")
        return days

    @staticmethod
    def _price(price) -> int:
        if isinstance(price, bool) or not isinstance(price, int) or price < 0:
            raise AdminError("Giá bán phải là số không âm.")
        return price

    # ------------------------------------------------------------------ khách hàng
    def add_customer(self, name: str, contact: str = "", tag: str = "", notes: str = "") -> int:
        name = " ".join(str(name).split())
        if not name:
            raise AdminError("Hãy nhập tên khách hàng.")
        if self._customer_by_name(name):
            raise AdminError(f"Đã có khách tên '{name}'. Thêm chú thích để phân biệt (vd 'Huy (Hà Nội)').")
        with self.store.tx():
            cid = self.store.insert("customers", name=name, contact=contact.strip(), tag=tag.strip(), notes=notes.strip(), created_at=self.now())
            self._event("customer_added", customer_id=cid, detail=name)
        return cid

    def update_customer(self, customer_id: int, name: str | None = None, contact: str | None = None, tag: str | None = None,
                        notes: str | None = None) -> None:
        current = self._customer(customer_id)
        values = {}
        if name is not None:
            name = " ".join(name.split())
            if not name:
                raise AdminError("Hãy nhập tên khách hàng.")
            other = self._customer_by_name(name)
            if other and other["id"] != customer_id:
                raise AdminError(f"Đã có khách tên '{name}'.")
            values["name"] = name
        for field, value in (("contact", contact), ("tag", tag), ("notes", notes)):
            if value is not None:
                values[field] = value.strip()
        changed = {k: v for k, v in values.items() if current[k] != v}
        if changed:
            with self.store.tx():
                self.store.update("customers", customer_id, **changed)
                self._event("customer_edited", customer_id=customer_id, detail=", ".join(sorted(changed)))

    def set_archived(self, customer_id: int, archived: bool) -> None:
        self._customer(customer_id)
        with self.store.tx():
            self.store.update("customers", customer_id, archived=int(archived))
            self._event("customer_archived" if archived else "customer_restored", customer_id=customer_id)

    def _customer(self, customer_id: int) -> dict:
        row = self.store.get("customers", customer_id)
        if row is None:
            raise AdminError("Không tìm thấy khách hàng.")
        return row

    def _customer_by_name(self, name: str) -> dict | None:
        rows = self.store.query("SELECT * FROM customers WHERE lower(name) = lower(?)", (name,))
        return rows[0] if rows else None

    def customer(self, customer_id: int) -> dict:
        """Hồ sơ khách kèm tổng hợp: số máy, hạn gần nhất, tổng tiền."""
        return self._customer_summary(self._customer(customer_id), self.now())

    def customers(self, search: str = "", tag: str = "", archived: bool = False) -> list[dict]:
        now = self.now()
        needle = search.strip().lower()
        out = []
        for row in self.store.query("SELECT * FROM customers WHERE archived = ? ORDER BY lower(name)", (int(archived),)):
            if tag and row["tag"] != tag:
                continue
            summary = self._customer_summary(row, now)
            if needle:
                haystack = " ".join([row["name"], row["contact"], row["notes"], row["tag"], *(d["machine_code"] + " " + d["label"] for d in summary["devices"])])
                if needle not in haystack.lower():
                    continue
            out.append(summary)
        return out

    def tags_in_use(self) -> list[str]:
        used = {r["tag"] for r in self.store.query("SELECT DISTINCT tag FROM customers WHERE tag != ''")}
        return [t for t in TAGS if t in used] + sorted(used - set(TAGS))

    def _customer_summary(self, row: dict, now: int) -> dict:
        devices = self.devices(row["id"], include_retired=True, now=now)
        live = [d for d in devices if d["device"]["status"] == "active"]
        expiries = [d["expiry"] for d in live if d["expiry"] and d["code"] == "active"]
        money = self.store.query("SELECT COALESCE(SUM(price),0) AS total, COALESCE(SUM(CASE WHEN paid=1 THEN price ELSE 0 END),0) AS paid "
                                 "FROM licenses WHERE customer_id = ? AND state != 'void' AND kind = 'activate'", (row["id"],))[0]
        return {**row, "devices": [{**d["device"], **d} for d in devices], "device_count": len(live),
                "next_expiry": min(expiries) if expiries else None, "total": money["total"], "paid_total": money["paid"],
                "owed": money["total"] - money["paid"]}

    # ------------------------------------------------------------------ thiết bị
    def _device(self, device_id: int) -> dict:
        row = self.store.get("devices", device_id)
        if row is None:
            raise AdminError("Không tìm thấy thiết bị.")
        return row

    def rename_device(self, device_id: int, label: str) -> None:
        device = self._device(device_id)
        with self.store.tx():
            self.store.update("devices", device_id, label=label.strip())
            self._event("device_edited", device["customer_id"], device_id, detail=label.strip())

    def devices(self, customer_id: int | None = None, include_retired: bool = True, now: int | None = None) -> list[dict]:
        now = self.now() if now is None else now
        sql, params = "SELECT * FROM devices", ()
        if customer_id is not None:
            sql, params = sql + " WHERE customer_id = ?", (customer_id,)
        out = []
        for row in self.store.query(sql + " ORDER BY id", params):
            if row["status"] != "active" and not include_retired:
                continue
            out.append(self.device_info(row["id"], now))
        return out

    def _chain(self, device_id: int) -> tuple[int | None, bool, dict[int, int]]:
        """Hạn dùng ước tính theo các Key đã được ghi nhận 'đã kích hoạt' (đúng công thức của app khách). Trả (hạn, vĩnh viễn?, hạn sau từng Key)."""
        rows = self.store.query("SELECT * FROM licenses WHERE device_id = ? AND kind IN ('activate', 'revoke') AND state = 'activated' "
                                "ORDER BY activated_at, id", (device_id,))
        expiry, perpetual, per = None, False, {}
        for r in rows:
            if r["kind"] == KIND_REVOKE:  # Key thu hồi đã nhập: giấy phép trên máy mất hiệu lực, Key sau đó tính lại từ lúc kích hoạt
                expiry, perpetual = None, False
                continue
            if r["legacy"] or r["days"] is None:
                perpetual, expiry = True, None
                continue
            base = expiry if expiry is not None else r["activated_at"]
            expiry = max(base, r["activated_at"]) + r["days"] * DAY
            perpetual = False
            per[r["id"]] = expiry
        return expiry, perpetual, per

    def device_info(self, device_id: int, now: int | None = None) -> dict:
        now = self.now() if now is None else now
        device = self._device(device_id)
        expiry, perpetual, _ = self._chain(device_id)
        pending = self.store.query("SELECT * FROM licenses WHERE device_id = ? AND kind = 'activate' AND state IN ('issued','delivered') "
                                   "ORDER BY id", (device_id,))
        usable = [p for p in pending if not p["legacy"] and p["entry_expires_at"] >= now]
        pending_days = sum(p["days"] or 0 for p in usable)
        legacy_unknown = any(p["legacy"] for p in pending)
        info = {"device": device, "expiry": expiry, "perpetual": perpetual, "pending_days": pending_days, "pending_count": len(usable),
                "days_left": None, "licenses": self.store.query("SELECT COUNT(*) AS n FROM licenses WHERE device_id = ?", (device_id,))[0]["n"]}
        if device["status"] != "active":
            info.update(code="retired", text=f"Đã ngưng · {device['retired_reason'] or 'không còn dùng'}", tone="muted")
        elif expiry is not None and expiry >= now:
            left = _days_left(expiry, now)
            extra = " · có Key gia hạn chờ nhập" if usable else ""
            info.update(code="active", days_left=left, text=f"Đang dùng · còn {left} ngày (tới {fmt_date(expiry)}){extra}",
                        short=f"Đang dùng · còn {left} ngày{extra}", tone="warn" if left <= EXPIRING_DAYS else "ok")
        elif perpetual:
            info.update(code="perpetual", text="Bản cũ (khóa cũ) · cần cấp Key mới", tone="warn")
        elif expiry is not None:
            info.update(code="expired", text=f"Đã hết hạn ngày {fmt_date(expiry)}" + (" · có Key gia hạn chờ nhập" if usable else ""), tone="fail")
        elif usable:
            soonest = min(p["entry_expires_at"] for p in usable)
            info.update(code="pending", text=f"Chờ kích hoạt · nhập Key trước {fmt_ts(soonest)}", tone="warn")
        elif legacy_unknown:
            info.update(code="legacy_unknown", text="Bản cũ · chưa rõ đã kích hoạt chưa", tone="muted")
        elif pending:
            info.update(code="lapsed", text="Key quá hạn nhập, chưa ghi nhận kích hoạt", tone="fail")
        else:
            info.update(code="none", text="Chưa có Key", tone="muted")
        info.setdefault("short", info["text"])  # bản ngắn cho bảng có cột 'Hết hạn' riêng
        return info

    # ------------------------------------------------------------------ Key
    def _last_issue_time(self, device_id: int) -> int:
        row = self.store.query("SELECT COALESCE(MAX(issued_at), 0) AS t FROM licenses WHERE device_id = ?", (device_id,))[0]
        return row["t"]

    def _get_or_create_device(self, customer: dict, code: str, label: str = "") -> dict:
        if customer["archived"]:
            raise AdminError("Khách này đã được lưu trữ. Hãy khôi phục trước khi cấp Key.")
        rows = self.store.query("SELECT * FROM devices WHERE machine_code = ?", (code,))
        if rows:
            device = rows[0]
            if device["customer_id"] != customer["id"]:
                owner = self._customer(device["customer_id"])["name"]
                raise AdminError(f"Mã máy này đã thuộc khách '{owner}'. Mỗi máy chỉ thuộc một khách hàng.")
            if device["status"] != "active":
                self.store.update("devices", device["id"], status="active", retired_at=None, retired_reason="")
                self._event("device_revived", customer["id"], device["id"], detail=short_code(code))
                device = self._device(device["id"])
            return device
        did = self.store.insert("devices", customer_id=customer["id"], machine_code=code, label=label.strip(), created_at=self.now())
        self._event("device_added", customer["id"], did, detail=short_code(code))
        return self._device(did)

    def _make_license(self, customer: dict, device: dict, kind: str, days: int | None, entry_hours: int, price: int = 0, paid: bool = False,
                      note: str = "", reason: str = "issue", replaces_id: int | None = None) -> dict:
        now = max(self.now(), self._last_issue_time(device["id"]) + 1)  # đơn điệu theo máy: Key mới luôn sau Key thu hồi trước đó
        code = device["machine_code"]
        ttl = entry_hours * 3600
        if kind == KIND_ACTIVATE:
            text = lic.issue_key(self.key, code, days, now=now, ttl_s=ttl)
        else:
            text = lic.issue_revoke_key(self.key, code, now=now, ttl_s=ttl)
        info = lic.verify_key(text, lic.parse_machine_code(code), self.public)  # tự kiểm tra: Key vừa ký phải đọc lại đúng
        lid = self.store.insert("licenses", customer_id=customer["id"], device_id=device["id"], kind=kind, reason=reason, days=days,
                                entry_hours=entry_hours, issued_at=info.issued_at, entry_expires_at=info.expires_at, key_id=info.key_id, key_text=text,
                                price=price, paid=int(bool(paid)), note=note.strip(), replaces_id=replaces_id)
        return self.store.get("licenses", lid)

    def issue(self, customer_id: int, machine_code: str, days: int, entry_hours: int = DEFAULT_ENTRY_HOURS, price: int = 0, paid: bool = False,
              note: str = "", label: str = "") -> dict:
        """Cấp Key mới cho một máy của khách (máy mới thì tự thêm vào hồ sơ). Một Key chỉ dùng được cho đúng Mã máy đó."""
        customer = self._customer(customer_id)
        code = self.normalize_code(machine_code)
        days, entry_hours, price = self._days(days), self._entry_hours(entry_hours), self._price(price)
        with self.store.tx():
            device = self._get_or_create_device(customer, code, label)
            row = self._make_license(customer, device, KIND_ACTIVATE, days, entry_hours, price, paid, note)
            self._event("key_issued", customer_id, device["id"], row["id"], f"{plan_label(days)} · máy {short_code(code)}")
        return row

    def extend(self, device_id: int, days: int, entry_hours: int = DEFAULT_ENTRY_HOURS, price: int = 0, paid: bool = False, note: str = "") -> dict:
        """Key gia hạn: số ngày được CỘNG vào hạn đang có của máy đó khi khách dán Key."""
        device = self._device(device_id)
        customer = self._customer(device["customer_id"])
        days, entry_hours, price = self._days(days), self._entry_hours(entry_hours), self._price(price)
        with self.store.tx():
            device = self._get_or_create_device(customer, device["machine_code"])
            row = self._make_license(customer, device, KIND_ACTIVATE, days, entry_hours, price, paid, note, reason="extend")
            self._event("key_extended", customer["id"], device_id, row["id"], f"+{plan_label(days)} · máy {short_code(device['machine_code'])}")
        return row

    def reissue(self, device_id: int, days: int | None = None, entry_hours: int = DEFAULT_ENTRY_HOURS, note: str = "") -> dict:
        """Cấp lại Key khách làm mất hoặc quá hạn nhập (cùng máy, cùng gói, không tính thêm tiền). Key cũ được đánh dấu đã thay thế."""
        device = self._device(device_id)
        customer = self._customer(device["customer_id"])
        pending = self.store.query("SELECT * FROM licenses WHERE device_id = ? AND kind = 'activate' AND state IN ('issued','delivered') ORDER BY id DESC",
                                   (device_id,))
        if not pending:
            raise AdminError("Máy này không có Key nào đang chờ kích hoạt để cấp lại. Muốn thêm ngày dùng, hãy chọn 'Gia hạn'.")
        last = pending[0]
        days = self._days(days if days is not None else (last["days"] or 0) or None)
        entry_hours = self._entry_hours(entry_hours)
        with self.store.tx():
            device = self._get_or_create_device(customer, device["machine_code"])
            row = self._make_license(customer, device, KIND_ACTIVATE, days, entry_hours, 0, False, note, reason="reissue", replaces_id=last["id"])
            for old in pending:
                self.store.update("licenses", old["id"], state=STATE_VOID, activated_at=None)
            self._event("key_reissued", customer["id"], device_id, row["id"], f"{plan_label(days)} · thay Key #{last['id']}")
        return row

    def remaining_days(self, device_id: int, now: int | None = None) -> int:
        """Số ngày còn lại để chuyển sang máy mới: ngày dùng ước tính còn lại + ngày của các Key còn nhập được nhưng chưa dùng."""
        info = self.device_info(device_id, now)
        return (info["days_left"] or 0) + info["pending_days"]

    def move_device(self, device_id: int, new_machine_code: str, days: int | None = None, entry_hours: int = DEFAULT_ENTRY_HOURS,
                    revoke_old: bool = True, revoke_entry_hours: int = REVOKE_ENTRY_HOURS, label: str = "", note: str = "") -> list[dict]:
        """Khách đổi máy / cài lại Windows: Key mới cho Mã máy mới (giữ số ngày còn lại), máy cũ bị ngưng, tùy chọn kèm Key thu hồi cho máy cũ.
        Trả [Key mới] hoặc [Key mới, Key thu hồi]."""
        old = self._device(device_id)
        customer = self._customer(old["customer_id"])
        code = self.normalize_code(new_machine_code)
        if code == old["machine_code"]:
            raise AdminError("Mã máy mới trùng với máy cũ. Nếu khách chỉ mất Key, hãy chọn 'Cấp lại Key'.")
        entry_hours = self._entry_hours(entry_hours)
        if days is None:
            info = self.device_info(device_id)
            days = self.remaining_days(device_id)
            if days <= 0:
                why = "đang dùng bản cũ (khóa cũ, không còn chạy với bản mới)" if info["perpetual"] else "đã hết hạn và không còn ngày dư"
                raise AdminError(f"Máy cũ {why}; hãy nhập số ngày cho máy mới.")
        days = self._days(days)
        if revoke_old:
            revoke_entry_hours = self._entry_hours(revoke_entry_hours)
        last = self.store.query("SELECT id FROM licenses WHERE device_id = ? ORDER BY id DESC LIMIT 1", (device_id,))
        with self.store.tx():
            new_device = self._get_or_create_device(customer, code, label or old["label"])
            result = [self._make_license(customer, new_device, KIND_ACTIVATE, days, entry_hours, 0, False, note, reason="move",
                                         replaces_id=last[0]["id"] if last else None)]
            self._void_pending(device_id)
            if revoke_old:
                result.append(self._make_license(customer, old, KIND_REVOKE, None, revoke_entry_hours, 0, False, note, reason="revoke"))
            self._retire(old, f"Đổi sang máy {short_code(code)}")
            self._event("key_moved", customer["id"], new_device["id"], result[0]["id"],
                        f"{short_code(old['machine_code'])} → {short_code(code)} · {plan_label(days)}" + (" · kèm Key thu hồi" if revoke_old else ""))
        return result

    def revoke_device(self, device_id: int, entry_hours: int = REVOKE_ENTRY_HOURS, note: str = "") -> dict:
        """Tạo Key thu hồi cho máy này (khách dán vào thì giấy phép mất hiệu lực) và ngưng máy trong hồ sơ."""
        device = self._device(device_id)
        customer = self._customer(device["customer_id"])
        entry_hours = self._entry_hours(entry_hours)
        with self.store.tx():
            row = self._make_license(customer, device, KIND_REVOKE, None, entry_hours, 0, False, note, reason="revoke")
            self._void_pending(device_id)
            self._retire(device, "Đã thu hồi")
            self._event("key_revoked", customer["id"], device_id, row["id"], f"máy {short_code(device['machine_code'])}")
        return row

    def _void_pending(self, device_id: int) -> None:
        for old in self.store.query("SELECT id FROM licenses WHERE device_id = ? AND kind = 'activate' AND state IN ('issued','delivered')", (device_id,)):
            self.store.update("licenses", old["id"], state=STATE_VOID, activated_at=None)

    def _retire(self, device: dict, reason: str) -> None:
        self.store.update("devices", device["id"], status="retired", retired_at=self.now(), retired_reason=reason)
        self._event("device_retired", device["customer_id"], device["id"], detail=f"{short_code(device['machine_code'])} · {reason}")

    # ------------------------------------------------------------------ trạng thái Key (admin ghi tay)
    def mark(self, license_id: int, state: str, at: int | None = None) -> dict:
        """Ghi nhận trạng thái do khách báo: đã giao / đã kích hoạt (kèm thời điểm) / hủy / đặt lại. Ngày kích hoạt phải nằm trong hạn nhập của Key."""
        row = self.store.get("licenses", license_id)
        if row is None:
            raise AdminError("Không tìm thấy Key.")
        if state not in STATES:
            raise AdminError("Trạng thái không hợp lệ.")
        if row["state"] == state and not (state == STATE_ACTIVATED and at is not None and at != row["activated_at"]):
            return row
        activated_at = None
        if state == STATE_ACTIVATED:
            activated_at = int(self.now() if at is None else at)
            if activated_at < row["issued_at"] - SKEW_S:
                raise AdminError("Thời điểm kích hoạt không thể trước lúc cấp Key.")
            if not row["legacy"] and activated_at > row["entry_expires_at"] + SKEW_S:
                raise AdminError(f"Key này chỉ nhập được tới {fmt_ts(row['entry_expires_at'])}; sau đó khách không kích hoạt được. "
                                 "Hãy chọn 'Cấp lại Key' nếu khách chưa dùng.")
        with self.store.tx():
            self.store.update("licenses", license_id, state=state, activated_at=activated_at)
            detail = f"Key #{license_id} · máy {short_code(self.store.get('devices', row['device_id'])['machine_code'])}"
            if activated_at:
                detail += f" · {fmt_ts(activated_at)}"
            self._event(f"state_{state}", row["customer_id"], row["device_id"], license_id, detail)
        return self.store.get("licenses", license_id)

    def update_license_note(self, license_id: int, note: str = "", paid: bool | None = None, price: int | None = None) -> None:
        if self.store.get("licenses", license_id) is None:
            raise AdminError("Không tìm thấy Key.")
        values: dict = {"note": note.strip()}
        if paid is not None:
            values["paid"] = int(bool(paid))
        if price is not None:
            values["price"] = self._price(price)
        with self.store.tx():
            self.store.update("licenses", license_id, **values)

    # ------------------------------------------------------------------ truy vấn hiển thị
    def license_status(self, row: dict, now: int | None = None, expiry_after: dict[int, int] | None = None, latest: int | None = None) -> tuple[str, str]:
        now = self.now() if now is None else now
        state, entry_end = row["state"], row["entry_expires_at"]
        if state == STATE_VOID:
            return "Đã thay thế / hủy", "muted"
        if row["kind"] == KIND_REVOKE:
            if state == STATE_ACTIVATED:
                return "Đã thu hồi (khách xác nhận)", "muted"
            if now > entry_end:
                return "Mã thu hồi quá hạn nhập", "warn"
            return f"Mã thu hồi · chờ khách dán (tới {fmt_ts(entry_end)})", "warn"
        if row["legacy"]:
            return ("Bản cũ (khóa cũ) · cần cấp Key mới", "warn") if state == STATE_ACTIVATED else ("Bản cũ · chưa rõ đã kích hoạt", "muted")
        if state == STATE_ACTIVATED:
            end = (expiry_after or {}).get(row["id"])
            if end is None:
                return "Đã kích hoạt", "ok"
            if latest is not None and end < latest:
                return "Đã dùng (đã được gia hạn tiếp)", "muted"
            if now > end:
                return f"Đã hết hạn ngày {fmt_date(end)}", "fail"
            left = _days_left(end, now)
            return f"Đang dùng · còn {left} ngày", "warn" if left <= EXPIRING_DAYS else "ok"
        label = "Đã giao" if state == STATE_DELIVERED else "Mới cấp"
        if now > entry_end:
            return f"{label} · quá hạn nhập", "fail"
        hours = max(1, math.ceil((entry_end - now) / 3600))
        left = f"{hours} giờ" if hours < 48 else f"{math.ceil(hours / 24)} ngày"
        return f"{label} · chờ kích hoạt (còn {left} để nhập)", "warn"

    def licenses(self, customer_id: int | None = None, device_id: int | None = None, search: str = "", status: str = "") -> list[dict]:
        """Danh sách Key (mới nhất trước), kèm tên khách, Mã máy, trạng thái hiển thị và 'dùng tới' ước tính. status: '', 'pending', 'active', 'expired', 'void', 'revoke'."""
        now = self.now()
        where, params = [], []
        if customer_id is not None:
            where.append("l.customer_id = ?")
            params.append(customer_id)
        if device_id is not None:
            where.append("l.device_id = ?")
            params.append(device_id)
        sql = ("SELECT l.*, c.name AS customer_name, d.machine_code AS machine_code, d.label AS device_label FROM licenses l "
               "JOIN customers c ON c.id = l.customer_id JOIN devices d ON d.id = l.device_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY l.id DESC"
        chains: dict[int, tuple[dict, int | None]] = {}
        needle = search.strip().lower()
        out = []
        for row in self.store.query(sql, tuple(params)):
            if row["device_id"] not in chains:
                _, _, per = self._chain(row["device_id"])
                chains[row["device_id"]] = (per, max(per.values()) if per else None)
            per, latest = chains[row["device_id"]]
            text, tone = self.license_status(row, now, per, latest)
            category = self._category(row, text, tone)
            if status and category != status:
                continue
            if needle and needle not in " ".join([row["customer_name"], row["machine_code"], row["device_label"], row["note"], row["key_id"]]).lower():
                continue
            out.append({**row, "status_text": text, "tone": tone, "category": category, "use_until": per.get(row["id"])})
        return out

    @staticmethod
    def _category(row: dict, text: str, tone: str) -> str:
        if row["state"] == STATE_VOID:
            return "void"
        if row["kind"] == KIND_REVOKE:
            return "revoke"
        if row["legacy"]:
            return "active" if row["state"] == STATE_ACTIVATED else "legacy"
        if row["state"] == STATE_ACTIVATED:
            return "expired" if tone == "fail" else "active"
        return "pending" if "quá hạn nhập" not in text else "lapsed"

    def events(self, customer_id: int | None = None, types: tuple[str, ...] | None = None, search: str = "", limit: int = 2000) -> list[dict]:
        where, params = [], []
        if customer_id is not None:
            where.append("e.customer_id = ?")
            params.append(customer_id)
        if types:
            where.append(f"e.type IN ({','.join('?' for _ in types)})")
            params.extend(types)
        sql = "SELECT e.*, c.name AS customer_name FROM events e LEFT JOIN customers c ON c.id = e.customer_id"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY e.id DESC LIMIT ?"
        needle = search.strip().lower()
        out = []
        for row in self.store.query(sql, (*params, limit)):
            row["label"] = EVENT_LABELS.get(row["type"], row["type"])
            if needle and needle not in f"{row['customer_name'] or ''} {row['label']} {row['detail']}".lower():
                continue
            out.append(row)
        return out

    # ------------------------------------------------------------------ tổng quan
    def dashboard(self) -> dict:
        now = self.now()
        lt = time.localtime(now)
        month_start = int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
        customers = {c["id"]: c for c in self.store.query("SELECT * FROM customers WHERE archived = 0")}
        devices = [{**self.device_info(d["id"], now), "customer": customers[d["customer_id"]]["name"]}
                   for d in self.store.query("SELECT id, customer_id FROM devices WHERE status = 'active'") if d["customer_id"] in customers]
        live = [d for d in devices if d["code"] in ("active", "perpetual")]
        expiring = sorted((d for d in devices if d["code"] == "active" and d["days_left"] <= EXPIRING_DAYS), key=lambda d: d["expiry"])
        expired = sorted((d for d in devices if d["code"] == "expired"), key=lambda d: -d["expiry"])
        waiting = [r for r in self.licenses(status="pending") if r["customer_id"] in customers]
        lapsed = [r for r in self.licenses(status="lapsed") if r["customer_id"] in customers and not any(
            d["device"]["id"] == r["device_id"] and d["code"] in ("active", "perpetual") for d in devices)]
        money = self.store.query("SELECT COALESCE(SUM(price),0) AS total, COALESCE(SUM(CASE WHEN paid=1 THEN price ELSE 0 END),0) AS paid FROM licenses "
                                 "WHERE kind = 'activate' AND state != 'void' AND issued_at >= ?", (month_start,))[0]
        owed = self.store.query("SELECT COALESCE(SUM(price),0) AS n FROM licenses WHERE kind = 'activate' AND state != 'void' AND paid = 0")[0]["n"]
        return {"customers": len(customers), "devices_live": len(live), "expiring": expiring, "expired": expired, "waiting": waiting, "lapsed": lapsed,
                "revenue_month": money["total"], "paid_month": money["paid"], "owed": owed}

    # ------------------------------------------------------------------ tin nhắn gửi khách
    def customer_message(self, license_id: int) -> str:
        row = self.store.get("licenses", license_id)
        if row is None:
            raise AdminError("Không tìm thấy Key.")
        customer = self._customer(row["customer_id"])
        device = self._device(row["device_id"])
        entry = fmt_ts(row["entry_expires_at"])
        if not row["key_text"]:
            raise AdminError("Key này nhập từ sổ cũ nên không còn nội dung Key để gửi.")
        if row["kind"] == KIND_REVOKE:
            return (f"Chào {customer['name']}, đây là Key THU HỒI giấy phép TFT Auto Buy trên máy {short_code(device['machine_code'])}:\n\n"
                    f"{row['key_text']}\n\n"
                    f"- Mở TFT Auto Buy trên máy đó → Nâng cao → Nhập Key gia hạn → dán Key này (nếu máy đó còn dùng được).\n"
                    f"- Hạn nhập Key: {entry}. Mỗi Key chỉ dùng một lần.")
        action = "gia hạn" if row["reason"] == "extend" else "kích hoạt"
        how = ("Mở TFT Auto Buy → Nâng cao → Nhập Key gia hạn → dán Key → Kích hoạt. Số ngày được cộng thêm vào hạn đang có."
               if row["reason"] == "extend" else "Mở TFT Auto Buy → dán Key vào ô → bấm Kích hoạt.")
        return (f"Chào {customer['name']}, đây là Key {action} TFT Auto Buy cho máy {short_code(device['machine_code'])}:\n\n"
                f"{row['key_text']}\n\n"
                f"- Gói: {plan_label(row['days'])} (tính từ lúc bạn kích hoạt).\n"
                f"- Hạn nhập Key: {entry} (quá giờ này Key không dùng được, báo mình cấp lại).\n"
                f"- Key chỉ dùng được một lần và chỉ cho đúng máy này.\n"
                f"- {how}")

    # ------------------------------------------------------------------ nhập sổ cũ, xuất, sao lưu
    def import_legacy_ledger(self, csv_path: Path) -> tuple[int, int]:
        """Nhập issued.csv của công cụ cấp Key cũ (Key v1: dùng vĩnh viễn sau khi kích hoạt). Chạy lại nhiều lần không tạo trùng. Trả (đã nhập, bỏ qua)."""
        imported = skipped = 0
        with Path(csv_path).open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        with self.store.tx():
            for r in rows:
                try:
                    code = self.normalize_code(r.get("mã máy", ""))
                    issued = int(time.mktime(time.strptime(r["cấp lúc"], "%Y-%m-%d %H:%M:%S")))
                    entry_end = int(time.mktime(time.strptime(r["hết hạn nhập"], "%Y-%m-%d %H:%M:%S")))
                    key_id = (r.get("key_id") or "").strip()
                    if not key_id or self.store.query("SELECT 1 FROM licenses WHERE key_id = ?", (key_id,)):
                        raise ValueError("trùng hoặc thiếu key_id")
                except (AdminError, KeyError, ValueError, TypeError):
                    skipped += 1
                    continue
                existing = self.store.query("SELECT * FROM devices WHERE machine_code = ?", (code,))
                if existing:  # máy đã có chủ: dòng này thuộc khách đó, không tạo khách mới theo ghi chú
                    device = existing[0]
                    customer = self._customer(device["customer_id"])
                else:
                    name = " ".join((r.get("ghi chú") or "").split()) or "(Chưa đặt tên)"
                    customer = self._customer_by_name(name)
                    if customer is None:
                        cid = self.store.insert("customers", name=name, tag="Bản cũ", notes="Nhập từ sổ cũ issued.csv", created_at=self.now())
                        customer = self._customer(cid)
                    device = self._device(self.store.insert("devices", customer_id=customer["id"], machine_code=code, created_at=issued))
                self.store.insert("licenses", customer_id=customer["id"], device_id=device["id"], kind=KIND_ACTIVATE, reason="legacy", days=None,
                                  entry_hours=max(1, round((entry_end - issued) / 3600)), issued_at=issued, entry_expires_at=entry_end, key_id=key_id,
                                  key_text="", state=STATE_DELIVERED, legacy=1, note="Nhập từ sổ cũ")
                imported += 1
            self._event("legacy_import", detail=f"{imported} Key nhập, {skipped} dòng bỏ qua")
        return imported, skipped

    def export_licenses_csv(self, path: Path) -> int:
        rows = self.licenses()
        with Path(path).open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["Khách hàng", "Mã máy", "Tên máy", "Loại", "Gói", "Cấp lúc", "Hạn nhập", "Trạng thái", "Kích hoạt (ghi nhận)", "Dùng tới (ước tính)",
                        "Giá", "Đã thanh toán", "Ghi chú", "Key ID"])
            for r in rows:
                w.writerow([r["customer_name"], r["machine_code"], r["device_label"], "Thu hồi" if r["kind"] == KIND_REVOKE else REASON_LABELS.get(r["reason"], r["reason"]),
                            plan_label(r["days"]) if r["kind"] == KIND_ACTIVATE else "", fmt_ts(r["issued_at"]), fmt_ts(r["entry_expires_at"]),
                            r["status_text"], fmt_ts(r["activated_at"]), fmt_ts(r["use_until"]), r["price"], "Có" if r["paid"] else "Chưa", r["note"], r["key_id"]])
        with self.store.tx():
            self._event("export", detail=f"{len(rows)} dòng → {Path(path).name}")
        return len(rows)

    def backup(self, directory: Path) -> Path:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.now()))
        dest = Path(directory) / f"admin-{stamp}.db"
        self.store.backup_to(dest)
        for old in sorted(Path(directory).glob("admin-*.db"))[:-BACKUP_KEEP]:
            old.unlink(missing_ok=True)
        with self.store.tx():
            self._event("backup", detail=dest.name)
        return dest

    def auto_backup(self, directory: Path) -> Path | None:
        """Mỗi ngày sao lưu một lần khi mở công cụ; giữ BACKUP_KEEP bản gần nhất."""
        today = time.strftime("%Y%m%d", time.localtime(self.now()))
        if any(Path(directory).glob(f"admin-{today}-*.db")):
            return None
        return self.backup(directory)
