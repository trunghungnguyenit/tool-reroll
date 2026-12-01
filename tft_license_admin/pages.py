"""Các trang của công cụ Admin: Tổng quan, Khách hàng, Key & Thiết bị, Lịch sử, Cài đặt. `ctx` là cửa sổ chính: có service, palette_, và các thao tác
chung (cấp Key, gia hạn/cấp lại/đổi máy/thu hồi, ghi nhận trạng thái, sao chép, làm mới)."""

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from . import keystore, paths, style
from .dialogs import MODE_EXTEND, MODE_MOVE, MODE_REISSUE, MODE_REVOKE, EntryPicker
from .service import (
    ACTIVATION_EVENTS, DEFAULT_ENTRY_HOURS, KIND_REVOKE, REASON_LABELS, AdminError, fmt_date, fmt_money, fmt_short, fmt_ts, plan_label, short_code,
)


# ------------------------------------------------------------------ bảng dùng chung
class DeviceTable(QWidget):
    """Danh sách thiết bị (mỗi Mã máy một dòng) + nút Gia hạn / Cấp lại / Đổi máy / Thu hồi / Đổi tên."""

    def __init__(self, ctx, show_customer: bool = False, compact: bool = False, show_count: bool = True, full_code: bool = True, parent=None):
        super().__init__(parent)
        self.ctx, self.show_customer, self.compact, self.show_count = ctx, show_customer, compact, show_count and not compact
        self.full_code = full_code  # False: bảng hẹp chỉ hiện đầu-cuối Mã máy (đủ nhận ra), đủ mã nằm ở chú thích khi rê chuột
        headers = (["Khách hàng"] if show_customer else []) + ["Tên máy"] + ([] if compact else ["Mã máy", "Hết hạn"]) + ["Trạng thái"] \
            + (["Số Key"] if self.show_count else [])
        self.table = style.make_table(headers, stretch=headers.index("Trạng thái"))
        self.table.itemSelectionChanged.connect(self._sync)
        self.buttons: dict[str, object] = {}
        row = QHBoxLayout()
        for key, text, tip in ((MODE_EXTEND, "Gia hạn", "Cấp Key cộng thêm ngày dùng"), (MODE_REISSUE, "Cấp lại Key", "Khách mất Key / quá hạn nhập"),
                               (MODE_MOVE, "Đổi máy", "Khách đổi máy hoặc cài lại Windows"), (MODE_REVOKE, "Thu hồi", "Tạo Key thu hồi và ngưng máy"),
                               ("rename", "Đổi tên máy", "")):
            b = style.button(text, small=True, tip=tip)
            b.clicked.connect(lambda _=False, k=key: self._act(k))
            self.buttons[key] = b
            row.addWidget(b)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)
        self.table.cellDoubleClicked.connect(lambda *_: self._act(MODE_EXTEND))
        self._sync()

    def set_devices(self, devices: list[dict]):
        rows, ids = [], []
        for d in devices:
            dev = d["device"]
            cells = [(dev["label"] or short_code(dev["machine_code"])) if self.compact else (dev["label"] or "—")]
            if not self.compact:
                code = dev["machine_code"] if self.full_code else (short_code(dev["machine_code"]), "", dev["machine_code"])
                cells += [code, "Vĩnh viễn" if d["perpetual"] and not d["expiry"] else fmt_date(d["expiry"])]
            cells.append((d["text"] if self.compact else d["short"], d["tone"]))
            if self.show_count:
                cells.append(str(d["licenses"]))
            if self.show_customer:
                cells.insert(0, d.get("customer", ""))
            rows.append(cells)
            ids.append(dev["id"])
        # id đặt ở ô đầu tiên của hàng
        style.fill_table(self.table, rows, ids, self.ctx.palette_)
        self._sync()

    def selected(self) -> int | None:
        return style.selected_id(self.table)

    def _sync(self):
        has = self.selected() is not None
        for b in self.buttons.values():
            b.setEnabled(has)

    def _act(self, key: str):
        device_id = self.selected()
        if device_id is None:
            return
        if key == "rename":
            self.ctx.rename_device(device_id)
        else:
            self.ctx.device_action(device_id, key)


class KeyTable(QWidget):
    """Danh sách Key đã cấp + sao chép Key / tin nhắn gửi khách / ghi nhận trạng thái."""

    def __init__(self, ctx, show_customer: bool = False, compact: bool = False, parent=None):
        super().__init__(parent)
        self.ctx, self.show_customer, self.compact = ctx, show_customer, compact
        headers = (["#"] + (["Khách hàng"] if show_customer else []) + ["Máy", "Loại / gói"] + ([] if compact else ["Cấp lúc"]) + ["Trạng thái"]
                   + ([] if compact else ["Dùng tới", "Giá"]))
        self.table = style.make_table(headers, stretch=headers.index("Trạng thái"))
        self.table.itemSelectionChanged.connect(self._sync)
        self.table.cellDoubleClicked.connect(lambda *_: self._mark())
        self.copy_btn = style.button("Sao chép Key", small=True)
        self.msg_btn = style.button("Sao chép tin nhắn gửi khách", small=True)
        self.mark_btn = style.button("Ghi nhận trạng thái…", small=True, tip="Đã giao / khách báo đã kích hoạt / hủy Key; ghi chú và thanh toán")
        self.copy_btn.clicked.connect(lambda: self._copy(False))
        self.msg_btn.clicked.connect(lambda: self._copy(True))
        self.mark_btn.clicked.connect(self._mark)
        row = QHBoxLayout()
        for b in (self.copy_btn, self.msg_btn, self.mark_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)
        self._sync()

    def set_licenses(self, licenses: list[dict]):
        rows, ids = [], []
        for r in licenses:
            kind = "Thu hồi" if r["kind"] == KIND_REVOKE else REASON_LABELS.get(r["reason"], r["reason"])
            cells = [f"#{r['id']}"]
            if self.show_customer:
                cells.append(r["customer_name"])
            price = "—" if not r["price"] else f"{fmt_money(r['price'])}{'' if r['paid'] else ' (chưa thu)'}"
            what = kind if r["kind"] == KIND_REVOKE else f"{kind} · {plan_label(r['days'])}"
            cells += [r["device_label"] or short_code(r["machine_code"]), what]
            if not self.compact:
                cells.append(fmt_short(r["issued_at"]))
            cells.append((r["status_text"], r["tone"]))
            if not self.compact:
                cells += [fmt_date(r["use_until"]) if r["use_until"] else "—", price]
            rows.append(cells)
            ids.append(r["id"])
        style.fill_table(self.table, rows, ids, self.ctx.palette_)
        self._sync()

    def selected(self) -> int | None:
        return style.selected_id(self.table)

    def _sync(self):
        has = self.selected() is not None
        for b in (self.copy_btn, self.msg_btn, self.mark_btn):
            b.setEnabled(has)

    def _copy(self, message: bool):
        lid = self.selected()
        if lid is not None:
            self.ctx.copy_license(lid, message)

    def _mark(self):
        lid = self.selected()
        if lid is not None:
            self.ctx.mark_license(lid)


class EventTable(QWidget):
    def __init__(self, ctx, show_customer: bool = True, parent=None):
        super().__init__(parent)
        self.ctx, self.show_customer = ctx, show_customer
        self.table = style.make_table(["Thời gian", *(["Khách hàng"] if show_customer else []), "Sự kiện", "Chi tiết"])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.table)

    def set_events(self, events: list[dict]):
        rows = [[fmt_ts(e["ts"]), *([e["customer_name"] or "—"] if self.show_customer else []), e["label"], e["detail"]] for e in events]
        style.fill_table(self.table, rows, [e["id"] for e in events], self.ctx.palette_)


# ------------------------------------------------------------------ Tổng quan
class DashboardPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.tiles: dict[str, tuple[QLabel, QLabel]] = {}
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, (key, title) in enumerate((("customers", "Khách hàng"), ("live", "Máy đang dùng"), ("expiring", "Sắp hết hạn (≤ 7 ngày)"),
                                          ("waiting", "Key chờ kích hoạt"), ("revenue", "Doanh thu tháng này"), ("paid", "Đã thu tháng này"),
                                          ("owed", "Chưa thu (tất cả)"), ("lapsed", "Key quá hạn nhập"))):
            box = style.card()
            lay = QVBoxLayout(box)
            value = QLabel("0")
            value.setProperty("stat", "value")
            caption = style.muted(title)
            lay.addWidget(value)
            lay.addWidget(caption)
            self.tiles[key] = (value, caption)
            grid.addWidget(box, i // 4, i % 4)
        self.expiring = DeviceTable(ctx, show_customer=True, compact=True)
        self.expiring.table.setMinimumHeight(150)
        self.waiting = KeyTable(ctx, show_customer=True, compact=True)
        self.waiting.table.setMinimumHeight(150)
        left, right = QVBoxLayout(), QVBoxLayout()
        left.addWidget(style.heading("Cần chú ý: sắp hết hạn hoặc đã hết hạn"))
        left.addWidget(self.expiring, 1)
        right.addWidget(style.heading("Key đã cấp nhưng chưa ghi nhận kích hoạt"))
        right.addWidget(self.waiting, 1)
        lists = QHBoxLayout()
        lists.addLayout(left, 1)
        lists.addLayout(right, 1)
        root = QVBoxLayout(self)
        root.addLayout(grid)
        root.addLayout(lists, 1)

    def refresh(self):
        d = self.ctx.service.dashboard()
        values = {"customers": (str(d["customers"]), ""), "live": (str(d["devices_live"]), "ok" if d["devices_live"] else ""),
                  "expiring": (str(len(d["expiring"])), "warn" if d["expiring"] else ""), "waiting": (str(len(d["waiting"])), "warn" if d["waiting"] else ""),
                  "revenue": (fmt_money(d["revenue_month"]), ""), "paid": (fmt_money(d["paid_month"]), "ok" if d["paid_month"] else ""),
                  "owed": (fmt_money(d["owed"]), "fail" if d["owed"] else ""), "lapsed": (str(len(d["lapsed"])), "fail" if d["lapsed"] else "")}
        for key, (text, tone) in values.items():
            label, _ = self.tiles[key]
            label.setText(text)
            label.setProperty("tone", tone)
            label.style().unpolish(label)
            label.style().polish(label)
        self.expiring.set_devices([*d["expiring"], *d["expired"]])
        self.waiting.set_licenses([*d["waiting"], *d["lapsed"]])


# ------------------------------------------------------------------ Khách hàng
class CustomersPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.current: int | None = None
        # --- cột trái: danh sách
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm theo tên, liên hệ, ghi chú, Mã máy…")
        self.tag_filter = QComboBox()
        self.tag_filter.setObjectName("tag_filter")
        self.show_archived = QCheckBox("Hiện khách đã lưu trữ")
        self.new_btn = style.button("＋ Khách mới", primary=True)
        self.table = style.make_table(["Khách hàng", "Nhãn", "Máy", "Hạn gần nhất"], stretch=0)
        self.search.textChanged.connect(lambda _: self.refresh())
        self.tag_filter.currentIndexChanged.connect(lambda _: self.refresh())
        self.show_archived.toggled.connect(lambda _: self.refresh())
        self.new_btn.clicked.connect(ctx.new_customer)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.new_btn)
        ll.addLayout(top)
        opts = QHBoxLayout()
        opts.addWidget(self.tag_filter)
        opts.addWidget(self.show_archived)
        opts.addStretch(1)
        ll.addLayout(opts)
        ll.addWidget(self.table, 1)
        # --- cột phải: chi tiết
        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(8, 0, 0, 0)
        self.empty = style.muted("Chọn một khách hàng ở bên trái, hoặc bấm '＋ Khách mới'.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.header = style.card()
        hl = QVBoxLayout(self.header)
        self.name_label = QLabel("")
        self.name_label.setObjectName("title")
        self.tag_chip_row = QHBoxLayout()
        self.contact_label = QLabel("")
        self.contact_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notes_label = style.muted()
        self.money_label = style.muted()
        self.edit_btn = style.button("Sửa", small=True)
        self.archive_btn = style.button("Lưu trữ", small=True)
        self.issue_btn = style.button("＋ Cấp Key mới", primary=True)
        self.edit_btn.clicked.connect(lambda: self.current and ctx.edit_customer(self.current))
        self.archive_btn.clicked.connect(self._toggle_archive)
        self.issue_btn.clicked.connect(lambda: self.current and ctx.issue_key(customer_id=self.current))
        title_row = QHBoxLayout()
        title_row.addWidget(self.name_label)
        title_row.addLayout(self.tag_chip_row)
        title_row.addStretch(1)
        title_row.addWidget(self.edit_btn)
        title_row.addWidget(self.archive_btn)
        title_row.addWidget(self.issue_btn)
        hl.addLayout(title_row)
        hl.addWidget(self.contact_label)
        hl.addWidget(self.notes_label)
        hl.addWidget(self.money_label)
        self.devices = DeviceTable(ctx, show_count=False, full_code=False)  # bảng hẹp: bỏ cột Số Key, rút gọn Mã máy để cột Trạng thái đủ chỗ
        self.keys = KeyTable(ctx)
        self.events = EventTable(ctx, show_customer=False)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.devices, "Thiết bị")
        self.tabs.addTab(self.keys, "Key")
        self.tabs.addTab(self.events, "Lịch sử")
        dl.addWidget(self.header)
        dl.addWidget(self.tabs, 1)
        self.stack_empty = QWidget()
        el = QVBoxLayout(self.stack_empty)
        el.addWidget(self.empty)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.detail)
        rl.addWidget(self.stack_empty)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([380, 680])
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(splitter)
        self._show_detail(False)

    def _show_detail(self, on: bool):
        self.detail.setVisible(on)
        self.stack_empty.setVisible(not on)

    def refresh(self):
        svc = self.ctx.service
        tags = svc.tags_in_use()
        keep_tag = self.tag_filter.currentData()
        self.tag_filter.blockSignals(True)
        self.tag_filter.clear()
        self.tag_filter.addItem("Tất cả nhãn", "")
        for t in tags:
            self.tag_filter.addItem(t, t)
        idx = self.tag_filter.findData(keep_tag or "")
        self.tag_filter.setCurrentIndex(max(0, idx))
        self.tag_filter.blockSignals(False)
        customers = svc.customers(self.search.text(), self.tag_filter.currentData() or "", archived=self.show_archived.isChecked())
        rows = []
        for c in customers:
            soon = "—"
            if c["next_expiry"]:
                left_days = max(0, -(-(c["next_expiry"] - svc.now()) // 86400))
                soon = (f"còn {left_days} ngày", "warn" if left_days <= 7 else "ok")
            rows.append([c["name"], c["tag"] or "—", str(c["device_count"]), soon])
        style.fill_table(self.table, rows, [c["id"] for c in customers], self.ctx.palette_)
        if self.current is not None and not style.select_id(self.table, self.current):
            self.current = None
        self._render_detail()

    def select_customer(self, customer_id: int):
        self.show_archived.setChecked(bool(self.ctx.service.customer(customer_id)["archived"]))
        self.search.clear()
        self.current = customer_id
        self.refresh()
        style.select_id(self.table, customer_id)

    def _selection_changed(self):
        cid = style.selected_id(self.table)
        if cid is not None and cid != self.current:
            self.current = cid
            self._render_detail()

    def _render_detail(self):
        if self.current is None:
            self._show_detail(False)
            return
        svc = self.ctx.service
        c = svc.customer(self.current)
        self._show_detail(True)
        self.name_label.setText(c["name"])
        while self.tag_chip_row.count():
            item = self.tag_chip_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if c["tag"]:
            self.tag_chip_row.addWidget(style.chip(c["tag"]))
        if c["archived"]:
            self.tag_chip_row.addWidget(style.chip("Đã lưu trữ", "warn"))
        self.contact_label.setText(("Liên hệ: " + c["contact"]) if c["contact"] else "Liên hệ: chưa có")
        self.notes_label.setText(c["notes"] or "")
        self.notes_label.setVisible(bool(c["notes"]))
        owed = f" · chưa thu {fmt_money(c['owed'])}" if c["owed"] else ""
        self.money_label.setText(f"{c['device_count']} máy đang dùng · tổng đã bán {fmt_money(c['total'])}{owed}")
        self.archive_btn.setText("Khôi phục" if c["archived"] else "Lưu trữ")
        self.issue_btn.setEnabled(not c["archived"])
        self.devices.set_devices([{**d, "customer": c["name"]} for d in c["devices"]])
        self.keys.set_licenses(svc.licenses(customer_id=self.current))
        self.events.set_events(svc.events(customer_id=self.current))

    def _toggle_archive(self):
        if self.current is None:
            return
        c = self.ctx.service.customer(self.current)
        if not c["archived"] and QMessageBox.question(self, "Lưu trữ khách", f"Lưu trữ '{c['name']}'? Dữ liệu và lịch sử vẫn được giữ; khách sẽ ẩn khỏi danh sách.") \
                != QMessageBox.StandardButton.Yes:
            return
        self.ctx.service.set_archived(self.current, not c["archived"])
        self.current = None if not c["archived"] and not self.show_archived.isChecked() else self.current
        self.ctx.refresh()


# ------------------------------------------------------------------ Key & Thiết bị
STATUS_FILTERS = (("", "Mọi trạng thái"), ("pending", "Chờ kích hoạt"), ("active", "Đang dùng"), ("expired", "Đã hết hạn"), ("lapsed", "Quá hạn nhập"),
                  ("revoke", "Key thu hồi"), ("void", "Đã thay thế / hủy"), ("legacy", "Bản cũ chưa rõ"))


class KeysPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm theo khách, Mã máy, ghi chú, Key ID…")
        self.status = QComboBox()
        self.status.setObjectName("status_filter")
        for value, text in STATUS_FILTERS:
            self.status.addItem(text, value)
        self.show_retired = QCheckBox("Hiện máy đã ngưng")
        self.devices = DeviceTable(ctx, show_customer=True)
        self.keys = KeyTable(ctx, show_customer=True)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.devices, "Thiết bị")
        self.tabs.addTab(self.keys, "Key")
        self.search.textChanged.connect(lambda _: self.refresh())
        self.status.currentIndexChanged.connect(lambda _: self.refresh())
        self.show_retired.toggled.connect(lambda _: self.refresh())
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.status)
        top.addWidget(self.show_retired)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(top)
        root.addWidget(self.tabs, 1)

    def refresh(self):
        svc = self.ctx.service
        needle = self.search.text().strip().lower()
        status = self.status.currentData()
        devices = []
        for c in svc.customers(archived=False):
            for d in c["devices"]:
                info = {**d, "customer": c["name"]}
                if d["device"]["status"] != "active" and not self.show_retired.isChecked():
                    continue
                if needle and needle not in f"{c['name']} {d['device']['machine_code']} {d['device']['label']}".lower():
                    continue
                if status and {"pending": "pending", "active": "active", "expired": "expired", "lapsed": "lapsed"}.get(status) not in (None, d["code"]):
                    continue
                devices.append(info)
        self.devices.set_devices(devices)
        self.keys.set_licenses(svc.licenses(search=self.search.text(), status=status))


# ------------------------------------------------------------------ Lịch sử
class HistoryPage(QWidget):
    GROUPS = (("activation", "Cấp Key & kích hoạt", ACTIVATION_EVENTS),
              ("customer", "Khách hàng & thiết bị", ("customer_added", "customer_edited", "customer_archived", "customer_restored", "device_added",
                                                      "device_retired", "device_revived", "device_edited")),
              ("system", "Hệ thống", ("legacy_import", "backup", "export")),
              ("all", "Tất cả", None))

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.group = QComboBox()
        self.group.setObjectName("history_group")
        for key, text, _ in self.GROUPS:
            self.group.addItem(text, key)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm theo khách hoặc nội dung…")
        self.export_btn = style.button("Xuất sổ Key (CSV)…")
        self.export_btn.clicked.connect(ctx.export_csv)
        self.events = EventTable(ctx)
        self.group.currentIndexChanged.connect(lambda _: self.refresh())
        self.search.textChanged.connect(lambda _: self.refresh())
        top = QHBoxLayout()
        top.addWidget(self.group)
        top.addWidget(self.search, 1)
        top.addWidget(self.export_btn)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(top)
        root.addWidget(self.events, 1)

    def refresh(self):
        types = next(t for k, _, t in self.GROUPS if k == self.group.currentData())
        self.events.set_events(self.ctx.service.events(types=types, search=self.search.text()))


# ------------------------------------------------------------------ Cài đặt
class SettingsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        svc = ctx.service
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        keybox = style.card()
        kl = QVBoxLayout(keybox)
        kl.addWidget(style.heading("Khóa riêng & khóa công khai"))
        self.key_state = QLabel("")
        self.key_state.setWordWrap(True)
        self.key_state.setObjectName("key_state")
        self.pub = QLineEdit(keystore.public_b64(svc.key))
        self.pub.setReadOnly(True)
        self.copy_pub = style.button("Sao chép khóa công khai", small=True)
        self.copy_pub.clicked.connect(lambda: ctx.copy_text(self.pub.text(), "Đã chép khóa công khai"))
        kl.addWidget(self.key_state)
        kl.addWidget(self.pub)
        kl.addWidget(self.copy_pub, 0, Qt.AlignmentFlag.AlignLeft)
        kl.addWidget(style.muted(f"File khóa riêng: {paths.key_path(ctx.base)}\nSao lưu file này ở nơi an toàn: mất nó là không cấp được Key nữa, lộ nó là ai cũng tự cấp được Key."))

        datab = style.card()
        dl = QVBoxLayout(datab)
        dl.addWidget(style.heading("Dữ liệu"))
        dl.addWidget(style.muted(f"Thư mục dữ liệu: {ctx.base}"))
        self.open_btn = style.button("Mở thư mục dữ liệu", small=True)
        self.backup_btn = style.button("Sao lưu ngay", small=True)
        self.import_btn = style.button("Nhập sổ cũ (issued.csv)…", small=True, tip="Nhập sổ của công cụ cấp Key cũ; chạy lại không tạo trùng")
        self.open_btn.clicked.connect(lambda: os.startfile(str(ctx.base)))
        self.backup_btn.clicked.connect(ctx.backup_now)
        self.import_btn.clicked.connect(ctx.import_ledger)
        row = QHBoxLayout()
        for b in (self.open_btn, self.backup_btn, self.import_btn):
            row.addWidget(b)
        row.addStretch(1)
        dl.addLayout(row)
        dl.addWidget(style.muted("Tự sao lưu mỗi ngày khi mở công cụ (giữ 10 bản gần nhất trong thư mục backups)."))

        prefs = style.card()
        pl = QVBoxLayout(prefs)
        pl.addWidget(style.heading("Mặc định khi cấp Key"))
        self.entry = EntryPicker(int(svc.store.setting("default_entry_hours", str(DEFAULT_ENTRY_HOURS))))
        self.entry.currentIndexChanged.connect(lambda _: svc.store.set_setting("default_entry_hours", str(self.entry.hours())))
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Hạn nhập Key:"))
        prow.addWidget(self.entry)
        prow.addStretch(1)
        pl.addLayout(prow)
        pl.addWidget(style.muted("Hạn nhập là khoảng khách được phép dán Key kể từ lúc cấp; số ngày dùng (30/60/90…) chỉ bắt đầu đếm khi khách kích hoạt."))
        for box in (keybox, datab, prefs):
            root.addWidget(box)
        root.addStretch(1)

    def refresh(self):
        if keystore.matches_app(self.ctx.service.key):
            self.key_state.setText("✓ Khóa này khớp khóa công khai trong app TFT Auto Buy (core/license.py): Key cấp ra dùng được.")
            tone = "ok"
        else:
            self.key_state.setText("✗ Khóa này KHÔNG khớp khóa công khai trong core/license.py: Key cấp ra sẽ bị app từ chối. "
                                   "Dán khóa công khai bên dưới vào PUBLIC_KEY_B64 rồi build lại app, hoặc dùng đúng khóa cũ.")
            tone = "fail"
        self.key_state.setStyleSheet(f"color: {style.tone_color(self.ctx.palette_, tone)}; font-weight: 600;")


def export_dialog(parent, default_name: str) -> Path | None:
    name, _ = QFileDialog.getSaveFileName(parent, "Xuất sổ Key", str(Path.home() / default_name), "CSV (*.csv)")
    return Path(name) if name else None


__all__ = ["AdminError", "CustomersPage", "DashboardPage", "DeviceTable", "EventTable", "HistoryPage", "KeyTable", "KeysPage", "SettingsPage",
           "export_dialog"]
