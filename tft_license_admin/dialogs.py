"""Hộp thoại của công cụ Admin: khách hàng, cấp Key, gia hạn / cấp lại / đổi máy / thu hồi, kết quả (Key để sao chép), ghi nhận trạng thái, nhập khóa."""

from pathlib import Path

from PySide6.QtCore import QDateTime, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPlainTextEdit, QRadioButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from core import license as lic

from . import keystore, paths, style
from .service import (
    DEFAULT_ENTRY_HOURS, ENTRY_CHOICES, KIND_REVOKE, PLANS, REVOKE_ENTRY_HOURS, STATE_ACTIVATED, STATE_DELIVERED, STATE_ISSUED, STATE_VOID, TAGS,
    AdminError, LicenseService, fmt_money, fmt_ts, plan_label, short_code,
)

MAX_PRICE = 2_000_000_000


# ------------------------------------------------------------------ ô nhập dùng lại
class PlanPicker(QWidget):
    """Chọn gói 30/60/90/180 ngày, 1 năm hoặc nhập số ngày tùy ý."""

    changed = Signal()

    def __init__(self, default: int = 30, parent=None):
        super().__init__(parent)
        self.combo = QComboBox()
        for days, text in PLANS:
            self.combo.addItem(text, days)
        self.combo.addItem("Tùy chọn (nhập số ngày)…", 0)
        self.spin = QSpinBox()
        self.spin.setRange(1, lic.MAX_PLAN_DAYS)
        self.spin.setSuffix(" ngày")
        self.spin.setValue(default)
        self.spin.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.combo, 1)
        lay.addWidget(self.spin)
        self.combo.currentIndexChanged.connect(self._sync)
        self.spin.valueChanged.connect(lambda _: self.changed.emit())
        self.set_days(default)

    def _sync(self):
        self.spin.setVisible(self.combo.currentData() == 0)
        self.changed.emit()

    def days(self) -> int:
        data = self.combo.currentData()
        return self.spin.value() if data == 0 else int(data)

    def set_days(self, days: int):
        idx = self.combo.findData(days)
        if idx >= 0:
            self.combo.setCurrentIndex(idx)
        else:
            self.spin.setValue(max(1, min(days, lic.MAX_PLAN_DAYS)))
            self.combo.setCurrentIndex(self.combo.count() - 1)
        self._sync()


class EntryPicker(QComboBox):
    """Hạn NHẬP Key (khách phải dán Key trong khoảng này kể từ lúc cấp)."""

    def __init__(self, hours: int = DEFAULT_ENTRY_HOURS, parent=None):
        super().__init__(parent)
        for h, text in ENTRY_CHOICES:
            self.addItem(text, h)
        self.set_hours(hours)

    def hours(self) -> int:
        return int(self.currentData())

    def set_hours(self, hours: int):
        idx = self.findData(hours)
        if idx < 0:
            self.addItem(f"{hours} giờ", hours)
            idx = self.count() - 1
        self.setCurrentIndex(idx)


def money_spin() -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(0, MAX_PRICE)
    spin.setSingleStep(10_000)
    spin.setSuffix(" đ")
    spin.setGroupSeparatorShown(True)
    return spin


class BaseDialog(QDialog):
    def __init__(self, title: str, parent=None, width: int = 540):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(width)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.error = QLabel("")
        self.error.setObjectName("dialog_error")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        self.ok_btn = style.button("OK", primary=True)
        self.ok_btn.setDefault(True)
        self.cancel_btn = style.button("Hủy")
        self.ok_btn.clicked.connect(self._on_ok)
        self.cancel_btn.clicked.connect(self.reject)
        self.root = QVBoxLayout(self)
        self.root.setSpacing(10)

    def finish_layout(self):
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.ok_btn)
        self.root.addWidget(self.error)
        self.root.addLayout(buttons)

    def show_error(self, text: str):
        self.error.setText(text)
        self.error.setStyleSheet("color: #dc2626; font-weight: 600;")
        self.error.setVisible(True)

    def _on_ok(self):
        try:
            self.submit()
        except (AdminError, lic.LicenseError) as e:
            self.show_error(str(e))
            return
        self.accept()

    def submit(self):
        raise NotImplementedError


# ------------------------------------------------------------------ khách hàng
class CustomerDialog(BaseDialog):
    def __init__(self, service: LicenseService, customer_id: int | None = None, parent=None):
        super().__init__("Sửa khách hàng" if customer_id else "Khách hàng mới", parent)
        self.service, self.customer_id = service, customer_id
        current = service.customer(customer_id) if customer_id else {"name": "", "contact": "", "tag": "", "notes": ""}
        self.name_edit = QLineEdit(current["name"])
        self.name_edit.setPlaceholderText("Tên khách (bắt buộc)")
        self.contact_edit = QLineEdit(current["contact"])
        self.contact_edit.setPlaceholderText("Zalo / Facebook / SĐT / email")
        self.tag_box = QComboBox()
        self.tag_box.setEditable(True)
        for tag in dict.fromkeys([*TAGS, *service.tags_in_use()]):
            self.tag_box.addItem(tag)
        self.tag_box.setCurrentText(current["tag"] or TAGS[0])
        self.notes_edit = QPlainTextEdit(current["notes"])
        self.notes_edit.setPlaceholderText("Ghi chú tự do: lý do đổi máy, thỏa thuận riêng…")
        self.notes_edit.setFixedHeight(90)
        form = QFormLayout()
        form.addRow("Tên *", self.name_edit)
        form.addRow("Liên hệ", self.contact_edit)
        form.addRow("Nhãn", self.tag_box)
        form.addRow("Ghi chú", self.notes_edit)
        self.root.addLayout(form)
        self.ok_btn.setText("Lưu")
        self.finish_layout()
        self.name_edit.setFocus()

    def submit(self):
        name, contact, tag, notes = self.name_edit.text(), self.contact_edit.text(), self.tag_box.currentText(), self.notes_edit.toPlainText()
        if self.customer_id:
            self.service.update_customer(self.customer_id, name=name, contact=contact, tag=tag, notes=notes)
        else:
            self.customer_id = self.service.add_customer(name, contact, tag, notes)


# ------------------------------------------------------------------ cấp Key mới
class IssueDialog(BaseDialog):
    NEW_DEVICE = None

    def __init__(self, service: LicenseService, customer_id: int | None = None, device_id: int | None = None, parent=None):
        super().__init__("Cấp Key mới", parent, width=580)
        self.service, self.license = service, None
        self.customer_box = QComboBox()
        self.new_customer_btn = style.button("Khách mới…", small=True)
        self.new_customer_btn.clicked.connect(self._new_customer)
        self.device_box = QComboBox()
        self.machine_edit = QLineEdit()
        self.machine_edit.setPlaceholderText("Dán Mã máy khách gửi (dạng XXXX-XXXX-…)")
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("Tên gọi cho máy (tùy chọn, vd 'Máy văn phòng')")
        self.plan = PlanPicker(30)
        self.entry = EntryPicker(int(service.store.setting("default_entry_hours", str(DEFAULT_ENTRY_HOURS))))
        self.price = money_spin()
        self.paid = QCheckBox("Đã thanh toán")
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("Ghi chú cho Key này (tùy chọn)")
        self.preview = style.muted()
        crow = QHBoxLayout()
        crow.addWidget(self.customer_box, 1)
        crow.addWidget(self.new_customer_btn)
        prow = QHBoxLayout()
        prow.addWidget(self.price, 1)
        prow.addWidget(self.paid)
        form = QFormLayout()
        form.addRow("Khách hàng *", crow)
        form.addRow("Thiết bị *", self.device_box)
        form.addRow("Mã máy *", self.machine_edit)
        form.addRow("Tên máy", self.label_edit)
        form.addRow("Gói *", self.plan)
        form.addRow("Hạn nhập Key", self.entry)
        form.addRow("Giá bán", prow)
        form.addRow("Ghi chú", self.note_edit)
        self.root.addLayout(form)
        self.root.addWidget(self.preview)
        self.ok_btn.setText("Cấp Key")
        self.finish_layout()
        self._fill_customers(customer_id or (service.device_info(device_id)["device"]["customer_id"] if device_id else None))
        self.customer_box.currentIndexChanged.connect(lambda _: self._fill_devices())
        self.device_box.currentIndexChanged.connect(lambda _: self._device_changed())
        self.plan.changed.connect(self._update_preview)
        self.entry.currentIndexChanged.connect(lambda _: self._update_preview())
        self._fill_devices(select=device_id)

    def _fill_customers(self, select: int | None = None):
        self.customer_box.blockSignals(True)
        self.customer_box.clear()
        for c in self.service.customers():
            self.customer_box.addItem(c["name"] + (f" · {c['tag']}" if c["tag"] else ""), c["id"])
        if select is not None:
            idx = self.customer_box.findData(select)
            if idx >= 0:
                self.customer_box.setCurrentIndex(idx)
        self.customer_box.blockSignals(False)

    def _fill_devices(self, select: int | None = None):
        self.device_box.blockSignals(True)
        self.device_box.clear()
        self.device_box.addItem("＋ Máy mới (nhập Mã máy bên dưới)", self.NEW_DEVICE)
        cid = self.customer_box.currentData()
        if cid is not None:
            for d in self.service.devices(cid, include_retired=False):
                name = d["device"]["label"] or short_code(d["device"]["machine_code"])
                self.device_box.addItem(f"{name} · {d['text']}", d["device"]["id"])
        if select is not None:
            idx = self.device_box.findData(select)
            if idx >= 0:
                self.device_box.setCurrentIndex(idx)
        self.device_box.blockSignals(False)
        self._device_changed()

    def _device_changed(self):
        device_id = self.device_box.currentData()
        is_new = device_id is self.NEW_DEVICE
        self.machine_edit.setReadOnly(not is_new)
        self.label_edit.setEnabled(is_new)
        if is_new:
            self.machine_edit.clear()
        else:
            self.machine_edit.setText(self.service.device_info(device_id)["device"]["machine_code"])
        self._update_preview()

    def _update_preview(self):
        end = self.service.now() + self.entry.hours() * 3600
        self.preview.setText(f"Gói {plan_label(self.plan.days())}: số ngày chỉ bắt đầu đếm khi khách kích hoạt. "
                             f"Khách phải dán Key trước {fmt_ts(end)}; Key chỉ dùng một lần và chỉ cho đúng Mã máy ở trên.")

    def _new_customer(self):
        dlg = CustomerDialog(self.service, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._fill_customers(dlg.customer_id)
            self._fill_devices()

    def submit(self):
        cid = self.customer_box.currentData()
        if cid is None:
            raise AdminError("Hãy chọn khách hàng (hoặc thêm khách mới).")
        self.license = self.service.issue(cid, self.machine_edit.text(), self.plan.days(), self.entry.hours(), self.price.value(),
                                          self.paid.isChecked(), self.note_edit.text(), self.label_edit.text())


# ------------------------------------------------------------------ gia hạn / cấp lại / đổi máy / thu hồi
MODE_EXTEND, MODE_REISSUE, MODE_MOVE, MODE_REVOKE = "extend", "reissue", "move", "revoke"


class ReissueDialog(BaseDialog):
    """Một hộp thoại cho 4 việc trên MỘT thiết bị: gia hạn (cộng dồn ngày), cấp lại Key (mất/quá hạn nhập), đổi sang máy khác, thu hồi."""

    def __init__(self, service: LicenseService, device_id: int, mode: str = MODE_EXTEND, parent=None):
        super().__init__("Gia hạn / Cấp lại Key", parent, width=600)
        self.service, self.device_id, self.licenses = service, device_id, []
        info = service.device_info(device_id)
        device = info["device"]
        self.info = info
        customer = service.customer(device["customer_id"])
        head = QLabel(f"<b>{customer['name']}</b> · máy {device['label'] or short_code(device['machine_code'])}<br>"
                      f"<span style='font-size:9pt'>{device['machine_code']}</span>")
        head.setTextFormat(Qt.TextFormat.RichText)
        head.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        state = style.muted("Hiện tại: " + info["text"])
        self.root.addWidget(head)
        self.root.addWidget(state)

        self.radios: dict[str, QRadioButton] = {}
        self.group = QButtonGroup(self)
        self.stack = QStackedWidget()
        entry_default = int(service.store.setting("default_entry_hours", str(DEFAULT_ENTRY_HOURS)))
        pending = service.store.query("SELECT * FROM licenses WHERE device_id = ? AND kind = 'activate' AND state IN ('issued','delivered') "
                                      "ORDER BY id DESC", (device_id,))
        self.pending = pending

        # --- gia hạn
        self.ext_plan = PlanPicker(30)
        self.ext_entry = EntryPicker(entry_default)
        self.ext_price = money_spin()
        self.ext_paid = QCheckBox("Đã thanh toán")
        row = QHBoxLayout()
        row.addWidget(self.ext_price, 1)
        row.addWidget(self.ext_paid)
        self.ext_note = style.muted("Số ngày của Key được CỘNG vào hạn đang có khi khách dán Key (nếu đã hết hạn thì tính từ lúc dán).")
        self._add_mode(MODE_EXTEND, "Gia hạn thêm (cộng dồn ngày)", [("Gói thêm", self.ext_plan), ("Hạn nhập Key", self.ext_entry), ("Giá bán", row)],
                       self.ext_note)

        # --- cấp lại
        self.re_days = PlanPicker(pending[0]["days"] if pending and pending[0]["days"] else 30)
        self.re_entry = EntryPicker(entry_default)
        text = ("Dùng khi khách MẤT Key hoặc để quá hạn nhập: cùng máy, cùng gói, không tính thêm tiền. "
                "Offline không hủy được Key đã gửi — Key cũ vẫn nhập được tới hạn nhập của nó; nếu khách tìm lại và dán cả hai thì bị cộng đôi ngày.")
        self._add_mode(MODE_REISSUE, "Cấp lại Key (mất Key / quá hạn nhập)", [("Gói", self.re_days), ("Hạn nhập Key", self.re_entry)], style.muted(text))
        if not pending:
            self.radios[MODE_REISSUE].setEnabled(False)
            self.radios[MODE_REISSUE].setToolTip("Máy này không có Key nào đang chờ kích hoạt")

        # --- đổi máy
        self.mv_code = QLineEdit()
        self.mv_code.setPlaceholderText("Dán Mã máy MỚI của khách")
        self.mv_label = QLineEdit(device["label"])
        remaining = service.remaining_days(device_id)
        self.mv_days = PlanPicker(max(1, min(remaining, lic.MAX_PLAN_DAYS)) if remaining else 30)
        self.mv_entry = EntryPicker(entry_default)
        self.mv_revoke = QCheckBox("Tạo kèm Key thu hồi cho máy cũ")
        self.mv_revoke.setChecked(True)
        move_hint = (f"Còn lại ước tính: {remaining} ngày (đã chuyển sang ô Gói; sửa nếu cần)." if remaining
                     else "Không tính được số ngày còn lại (máy chưa ghi nhận kích hoạt / bản cũ): hãy chọn số ngày cho máy mới.")
        self._add_mode(MODE_MOVE, "Đổi sang máy khác (cài lại Windows / máy mới)",
                       [("Mã máy mới", self.mv_code), ("Tên máy", self.mv_label), ("Gói cho máy mới", self.mv_days), ("Hạn nhập Key", self.mv_entry),
                        ("", self.mv_revoke)],
                       style.muted(move_hint + " Máy cũ sẽ bị ngưng trong hồ sơ. Key thu hồi chỉ có tác dụng nếu khách còn dán được vào máy cũ."))

        # --- thu hồi
        self.rv_entry = EntryPicker(REVOKE_ENTRY_HOURS)
        self._add_mode(MODE_REVOKE, "Thu hồi máy này", [("Hạn nhập Key thu hồi", self.rv_entry)],
                       style.muted("Tạo Key thu hồi: khách dán vào thì giấy phép trên máy đó mất hiệu lực, mọi Key cấp trước đó cũng không nhập được nữa. "
                                   "Máy bị ngưng trong hồ sơ. Không dán được thì không thu hồi được (app chạy offline)."))

        self.root.addWidget(self.stack)
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("Ghi chú (tùy chọn)")
        self.root.addWidget(self.note_edit)
        self.ok_btn.setText("Tạo Key")
        self.finish_layout()
        self.group.idToggled.connect(self._mode_changed)
        self.set_mode(mode if self.radios[mode].isEnabled() else MODE_EXTEND)

    def _add_mode(self, key: str, title: str, rows: list, hint: QLabel):
        radio = QRadioButton(title)
        radio.setObjectName(f"mode_{key}")
        self.radios[key] = radio
        self.group.addButton(radio, len(self.radios) - 1)
        self.root.addWidget(radio)
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(24, 0, 0, 0)
        form = QFormLayout()
        for label, widget in rows:
            form.addRow(label, widget)
        lay.addLayout(form)
        lay.addWidget(hint)
        self.stack.addWidget(panel)

    def _mode_changed(self, idx: int, checked: bool):
        if checked:
            self.stack.setCurrentIndex(idx)
            self.ok_btn.setText("Tạo Key thu hồi" if self.mode() == MODE_REVOKE else "Tạo Key")
            self.error.setVisible(False)

    def mode(self) -> str:
        return next(k for k, r in self.radios.items() if r.isChecked())

    def set_mode(self, mode: str):
        self.radios[mode].setChecked(True)
        self.stack.setCurrentIndex(list(self.radios).index(mode))

    def submit(self):
        svc, note, mode = self.service, self.note_edit.text(), self.mode()
        if mode == MODE_EXTEND:
            self.licenses = [svc.extend(self.device_id, self.ext_plan.days(), self.ext_entry.hours(), self.ext_price.value(), self.ext_paid.isChecked(), note)]
        elif mode == MODE_REISSUE:
            self.licenses = [svc.reissue(self.device_id, self.re_days.days(), self.re_entry.hours(), note)]
        elif mode == MODE_MOVE:
            if not self.mv_code.text().strip():
                raise AdminError("Hãy dán Mã máy mới của khách.")
            self.licenses = svc.move_device(self.device_id, self.mv_code.text(), self.mv_days.days(), self.mv_entry.hours(), self.mv_revoke.isChecked(),
                                            label=self.mv_label.text(), note=note)
        else:
            if QMessageBox.question(self, "Thu hồi máy", "Thu hồi máy này? Máy sẽ bị ngưng trong hồ sơ và các Key đang chờ sẽ bị hủy.") != QMessageBox.StandardButton.Yes:
                raise AdminError("Đã hủy thu hồi.")
            self.licenses = [svc.revoke_device(self.device_id, self.rv_entry.hours(), note)]


# ------------------------------------------------------------------ kết quả: Key để sao chép
def describe_license(service: LicenseService, row: dict) -> str:
    device = service.store.get("devices", row["device_id"])
    where = f"máy {short_code(device['machine_code'])}"
    if row["kind"] == KIND_REVOKE:
        return f"Key THU HỒI · {where}"
    if row["reason"] == "extend":
        return f"Key gia hạn +{plan_label(row['days'])} · {where}"
    return f"Key kích hoạt {plan_label(row['days'])} · {where}"


class ResultDialog(BaseDialog):
    def __init__(self, service: LicenseService, licenses: list[dict], footer: str = "", parent=None):
        super().__init__("Key đã tạo", parent, width=640)
        self.service = service
        self.copy_buttons: list = []
        self.message_buttons: list = []
        self.key_boxes: list[QPlainTextEdit] = []
        for row in licenses:
            box = style.card()
            lay = QVBoxLayout(box)
            lay.addWidget(style.heading(describe_license(service, row)))
            keybox = QPlainTextEdit(row["key_text"])
            keybox.setObjectName("keybox")
            keybox.setReadOnly(True)
            keybox.setFixedHeight(92)
            self.key_boxes.append(keybox)
            lay.addWidget(keybox)
            lay.addWidget(style.muted(f"Hạn nhập: trước {fmt_ts(row['entry_expires_at'])} · Key ID {row['key_id']}"))
            buttons = QHBoxLayout()
            copy_key = style.button("Sao chép Key", primary=True)
            copy_msg = style.button("Sao chép tin nhắn gửi khách")
            copy_key.clicked.connect(lambda _=False, r=row, b=copy_key: self._copy(r["key_text"], b, "Sao chép Key"))
            copy_msg.clicked.connect(lambda _=False, r=row, b=copy_msg: self._copy(service.customer_message(r["id"]), b, "Sao chép tin nhắn gửi khách"))
            self.copy_buttons.append(copy_key)
            self.message_buttons.append(copy_msg)
            buttons.addWidget(copy_key)
            buttons.addWidget(copy_msg)
            buttons.addStretch(1)
            lay.addLayout(buttons)
            self.root.addWidget(box)
        if footer:
            self.root.addWidget(style.muted(footer))
        self.cancel_btn.setVisible(False)
        self.ok_btn.setText("Đóng")
        self.finish_layout()

    @staticmethod
    def _copy(text: str, btn, original: str):
        QApplication.clipboard().setText(text)
        btn.setText("Đã chép ✓")

    def submit(self):
        pass


# ------------------------------------------------------------------ ghi nhận trạng thái Key
class MarkDialog(BaseDialog):
    def __init__(self, service: LicenseService, license_id: int, parent=None):
        super().__init__("Ghi nhận trạng thái Key", parent, width=560)
        self.service, self.license_id = service, license_id
        row = next(r for r in service.licenses() if r["id"] == license_id)
        self.row = row
        self.root.addWidget(style.heading(f"{row['customer_name']} · máy {short_code(row['machine_code'])}"))
        self.root.addWidget(style.muted(f"Hiện tại: {row['status_text']}. App chạy offline nên bạn tự ghi nhận khi khách báo lại; "
                                        "hạn dùng hiển thị là ước tính theo ngày bạn ghi."))
        self.group = QButtonGroup(self)
        self.radios: dict[str, QRadioButton] = {}
        for state, text in ((STATE_DELIVERED, "Đã giao Key cho khách"), (STATE_ACTIVATED, "Khách báo đã kích hoạt (nhập thời điểm)"),
                            (STATE_VOID, "Hủy Key (đã thay thế / không dùng nữa)"), (STATE_ISSUED, "Đặt lại về 'Mới cấp'")):
            radio = QRadioButton(text)
            radio.setObjectName(f"state_{state}")
            self.radios[state] = radio
            self.group.addButton(radio)
            self.root.addWidget(radio)
        default = QDateTime.currentDateTime()
        limit = QDateTime.fromSecsSinceEpoch(row["entry_expires_at"])
        self.when = QDateTimeEdit(min(default, limit) if not row["legacy"] else default)
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.root.addWidget(self.when)
        self.note_edit = QLineEdit(row["note"])
        self.note_edit.setPlaceholderText("Ghi chú")
        self.price = money_spin()
        self.price.setValue(row["price"])
        self.paid = QCheckBox("Đã thanh toán")
        self.paid.setChecked(bool(row["paid"]))
        form = QFormLayout()
        form.addRow("Ghi chú", self.note_edit)
        prow = QHBoxLayout()
        prow.addWidget(self.price, 1)
        prow.addWidget(self.paid)
        form.addRow("Giá bán", prow)
        self.root.addLayout(form)
        self.radios[row["state"] if row["state"] in self.radios else STATE_ISSUED].setChecked(True)
        self.group.buttonToggled.connect(lambda *_: self._toggle_when())
        self._toggle_when()
        self.ok_btn.setText("Lưu")
        self.finish_layout()

    def _toggle_when(self):
        self.when.setEnabled(self.radios[STATE_ACTIVATED].isChecked())

    def submit(self):
        state = next(s for s, r in self.radios.items() if r.isChecked())
        at = self.when.dateTime().toSecsSinceEpoch() if state == STATE_ACTIVATED else None
        self.service.mark(self.license_id, state, at)
        self.service.update_license_note(self.license_id, self.note_edit.text(), self.paid.isChecked(), self.price.value())


# ------------------------------------------------------------------ nhập / tạo khóa riêng lần đầu
class KeySetupDialog(QDialog):
    """Chưa có khóa riêng trong thư mục dữ liệu: dùng khóa cũ tìm thấy, chọn file private.key, hoặc tạo khóa mới. Khóa cũ chỉ được SAO CHÉP."""

    def __init__(self, base: Path, candidates: list[Path], parent=None):
        super().__init__(parent)
        self.base, self.key, self.source = base, None, None
        self.setWindowTitle("Thiết lập khóa riêng")
        self.setMinimumWidth(600)
        lay = QVBoxLayout(self)
        lay.addWidget(style.heading("Chưa có khóa riêng trong thư mục dữ liệu"))
        lay.addWidget(style.muted(f"Dữ liệu của công cụ nằm ở:\n{base}\n\nKhóa riêng quyết định Key nào app khách chấp nhận. Nếu đã bán app trước đây, "
                                  "hãy dùng lại ĐÚNG khóa cũ; tạo khóa mới thì mọi app đã bán không nhận Key mới (phải build lại app và cấp lại Key)."))
        self.list = QListWidget()
        self.list.setObjectName("candidates")
        for c in candidates:
            self.list.addItem(str(c))
        if candidates:
            self.list.setCurrentRow(0)
            lay.addWidget(QLabel("Khóa cũ tìm thấy (sẽ được SAO CHÉP, file gốc giữ nguyên):"))
            lay.addWidget(self.list)
        self.use_btn = style.button("Dùng khóa đã chọn ở trên", primary=True)
        self.use_btn.setEnabled(bool(candidates))
        self.use_btn.clicked.connect(self._use_selected)
        self.pick_btn = style.button("Chọn file private.key…")
        self.pick_btn.clicked.connect(self._pick)
        self.new_btn = style.button("Tạo khóa mới…")
        self.new_btn.clicked.connect(self._create)
        self.quit_btn = style.button("Thoát")
        self.quit_btn.clicked.connect(self.reject)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setVisible(False)
        row = QHBoxLayout()
        for b in (self.use_btn, self.pick_btn, self.new_btn):
            row.addWidget(b)
        lay.addLayout(row)
        lay.addWidget(self.status)
        quit_row = QHBoxLayout()
        quit_row.addStretch(1)
        quit_row.addWidget(self.quit_btn)
        lay.addLayout(quit_row)

    def _fail(self, text: str):
        self.status.setText(text)
        self.status.setStyleSheet("color: #dc2626; font-weight: 600;")
        self.status.setVisible(True)

    def _adopt(self, source: Path):
        try:
            self.key = keystore.import_key(source, paths.key_path(self.base))
        except keystore.KeyStoreError as e:
            self._fail(str(e))
            return
        self.source = source
        self.accept()

    def _use_selected(self):
        item = self.list.currentItem()
        if item:
            self._adopt(Path(item.text()))

    def _pick(self):
        name, _ = QFileDialog.getOpenFileName(self, "Chọn private.key", str(Path.home()), "Khóa (*.key);;Mọi file (*)")
        if name:
            self._adopt(Path(name))

    def _create(self):
        warn = ("Tạo khóa MỚI? App TFT Auto Buy đã bán chỉ nhận Key của khóa cũ. Với khóa mới bạn phải dán khóa công khai mới vào "
                "core/license.py, build lại app và cấp lại Key cho mọi khách.")
        if QMessageBox.question(self, "Tạo khóa mới", warn) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.key = keystore.generate(paths.key_path(self.base))
        except keystore.KeyStoreError as e:
            self._fail(str(e))
            return
        self.accept()


def describe_price(price: int, paid: bool) -> str:
    if not price:
        return "—"
    return f"{fmt_money(price)} · {'đã thu' if paid else 'chưa thu'}"
