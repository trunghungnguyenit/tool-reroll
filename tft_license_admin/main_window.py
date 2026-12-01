"""Cửa sổ chính của công cụ Admin: thanh bên trái (5 trang) + thanh trên có nút 'Cấp Key mới' luôn hiện + vùng nội dung."""

import os
from pathlib import Path

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMessageBox, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ui import theme

from . import APP_NAME, keystore, style
from .dialogs import MODE_MOVE, MODE_REISSUE, MODE_REVOKE, CustomerDialog, IssueDialog, MarkDialog, ReissueDialog, ResultDialog
from .pages import CustomersPage, DashboardPage, HistoryPage, KeysPage, SettingsPage
from .service import AdminError, LicenseService

PAGES = (("dashboard", "Tổng quan", "Số liệu nhanh và việc cần chú ý"), ("customers", "Khách hàng", "Hồ sơ khách, máy và Key của từng người"),
         ("keys", "Key & Thiết bị", "Mọi máy và mọi Key đã cấp"), ("history", "Lịch sử", "Nhật ký cấp Key, kích hoạt và thay đổi"),
         ("settings", "Cài đặt", "Khóa, dữ liệu, sao lưu"))

REISSUE_WARNING = ("Offline không hủy được Key đã gửi: Key cũ vẫn nhập được tới hạn nhập của nó. Hãy báo khách chỉ dùng Key mới; "
                   "nếu khách dán cả hai thì ngày dùng bị cộng đôi.")
MOVE_WARNING = ("Khách dán Key mới trên MÁY MỚI. Máy cũ đã bị ngưng trong hồ sơ; Key thu hồi (nếu có) chỉ có tác dụng khi khách dán được vào máy cũ.")


class MainWindow(QMainWindow):
    def __init__(self, service: LicenseService, base: Path):
        super().__init__()
        self.service, self.base = service, base
        self.palette_ = theme.pick("auto")
        self.setWindowTitle(APP_NAME)
        self.resize(1240, 780)
        self.setMinimumSize(980, 620)

        root = QWidget()
        root.setObjectName("root")
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_sidebar())
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self._build_topbar())
        self.warning = QLabel("")
        self.warning.setObjectName("key_warning")
        self.warning.setWordWrap(True)
        self.warning.setVisible(False)
        cl.addWidget(self.warning)
        self.stack = QStackedWidget()
        self.pages = {"dashboard": DashboardPage(self), "customers": CustomersPage(self), "keys": KeysPage(self), "history": HistoryPage(self),
                      "settings": SettingsPage(self)}
        for key, _, _ in PAGES:
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(16, 12, 16, 12)
            hl.addWidget(self.pages[key])
            self.stack.addWidget(holder)
        cl.addWidget(self.stack, 1)
        outer.addWidget(content, 1)
        self.setCentralWidget(root)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: self.issue_key())
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QApplication.styleHints().colorSchemeChanged.connect(self._scheme_changed)  # hàm của cửa sổ: tự ngắt khi cửa sổ bị hủy
        self.apply_theme()
        self.show_page("dashboard")

    # ------------------------------------------------------------------ dựng khung
    def _build_sidebar(self) -> QFrame:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(210)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(4)
        brand = QLabel("TFT License\nAdmin")
        brand.setObjectName("brand")
        lay.addWidget(brand)
        lay.addSpacing(12)
        self.nav_group = QButtonGroup(self)
        self.nav: dict[str, QPushButton] = {}
        for i, (key, title, tip) in enumerate(PAGES):
            b = QPushButton(title.replace("&", "&&"))  # "&" đơn lẻ là phím tắt của Qt và sẽ biến mất khỏi chữ
            b.setProperty("nav", True)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setObjectName(f"nav_{key}")
            b.clicked.connect(lambda _=False, k=key: self.show_page(k))
            self.nav_group.addButton(b, i)
            self.nav[key] = b
            lay.addWidget(b)
        lay.addStretch(1)
        lay.addWidget(style.muted("Chỉ người bán dùng. Khóa riêng nằm ngoài repo và không đóng vào app khách."))
        return side

    def _build_topbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topbar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(20, 12, 16, 12)
        self.page_title = QLabel("")
        self.page_title.setObjectName("pagetitle")
        self.page_hint = style.muted("")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_hint)
        self.issue_btn = style.button("＋ Cấp Key mới", primary=True, tip="Ctrl+N")
        self.issue_btn.setObjectName("issue_key")
        self.issue_btn.clicked.connect(lambda: self.issue_key())
        lay.addLayout(titles, 1)
        lay.addWidget(self.issue_btn)
        return bar

    # ------------------------------------------------------------------ điều hướng và làm mới
    def show_page(self, key: str):
        idx = [k for k, _, _ in PAGES].index(key)
        self.nav[key].setChecked(True)
        self.stack.setCurrentIndex(idx)
        self.page_title.setText(PAGES[idx][1])
        self.page_hint.setText(PAGES[idx][2])
        self.pages[key].refresh()

    def current_key(self) -> str:
        return PAGES[self.stack.currentIndex()][0]

    def refresh(self):
        self.pages[self.current_key()].refresh()
        self._update_warning()

    def _update_warning(self):
        ok = keystore.matches_app(self.service.key)
        self.warning.setVisible(not ok)
        if not ok:
            self.warning.setText("⚠ Khóa riêng đang dùng KHÔNG khớp khóa công khai trong core/license.py: Key cấp ra sẽ bị app TFT Auto Buy từ chối. "
                                 "Xem trang Cài đặt.")
            self.warning.setStyleSheet(f"background: {self.palette_.fail}; color: #ffffff; padding: 8px 20px; font-weight: 600;")

    def _scheme_changed(self, *_):
        self.apply_theme()

    def apply_theme(self):
        self.palette_ = theme.pick("auto")
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(style.stylesheet(self.palette_))
        self._update_warning()
        if hasattr(self, "stack"):
            self.pages[self.current_key()].refresh()

    def _focus_search(self):
        page = self.pages[self.current_key()]
        search = getattr(page, "search", None)
        if search is not None:
            search.setFocus()
            search.selectAll()

    def toast(self, text: str):
        self.statusBar().showMessage(text, 6000)

    # ------------------------------------------------------------------ thao tác dùng chung (các trang gọi)
    def open_customer(self, customer_id: int):
        self.show_page("customers")
        self.pages["customers"].select_customer(customer_id)

    def new_customer(self):
        dlg = CustomerDialog(self.service, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.show_page("customers")
            self.pages["customers"].select_customer(dlg.customer_id)

    def edit_customer(self, customer_id: int):
        if CustomerDialog(self.service, customer_id, parent=self).exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def issue_key(self, customer_id: int | None = None, device_id: int | None = None):
        if customer_id is None and device_id is None:
            customer_id = self.pages["customers"].current if self.current_key() == "customers" else None
        if not self.service.customers():
            if QMessageBox.question(self, "Chưa có khách hàng", "Hãy thêm khách hàng trước. Thêm ngay bây giờ?") == QMessageBox.StandardButton.Yes:
                self.new_customer()
            return
        dlg = IssueDialog(self.service, customer_id, device_id, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            ResultDialog(self.service, [dlg.license], parent=self).exec()
            self.refresh()

    def device_action(self, device_id: int, mode: str):
        dlg = ReissueDialog(self.service, device_id, mode, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        footer = {MODE_REISSUE: REISSUE_WARNING, MODE_MOVE: MOVE_WARNING, MODE_REVOKE: "Gửi Key thu hồi cho khách để dán vào máy đó."}.get(dlg.mode(), "")
        self.refresh()
        ResultDialog(self.service, dlg.licenses, footer, parent=self).exec()
        self.refresh()

    def rename_device(self, device_id: int):
        current = self.service.device_info(device_id)["device"]["label"]
        text, ok = QInputDialog.getText(self, "Đổi tên máy", "Tên gọi cho máy này:", text=current)
        if ok:
            self.service.rename_device(device_id, text)
            self.refresh()

    def mark_license(self, license_id: int):
        if MarkDialog(self.service, license_id, parent=self).exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def copy_text(self, text: str, message: str = "Đã sao chép"):
        QApplication.clipboard().setText(text)
        self.toast(message)

    def copy_license(self, license_id: int, message: bool = False):
        try:
            text = self.service.customer_message(license_id) if message else self.service.store.get("licenses", license_id)["key_text"]
            if not text:
                raise AdminError("Key này nhập từ sổ cũ nên không còn nội dung Key để sao chép.")
        except AdminError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        self.copy_text(text, "Đã sao chép tin nhắn gửi khách" if message else "Đã sao chép Key")

    # ------------------------------------------------------------------ dữ liệu
    def export_csv(self):
        name, _ = QFileDialog.getSaveFileName(self, "Xuất sổ Key", str(Path.home() / "so-key.csv"), "CSV (*.csv)")
        if name:
            try:
                n = self.service.export_licenses_csv(Path(name))
            except OSError as e:
                QMessageBox.warning(self, APP_NAME, f"Không ghi được file (đang mở bằng chương trình khác?): {e}")
                return
            self.toast(f"Đã xuất {n} dòng")
            self.refresh()

    def backup_now(self):
        from . import paths

        try:
            dest = self.service.backup(paths.backup_dir(self.base))
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Không sao lưu được: {e}")
            return
        self.toast(f"Đã sao lưu: {dest.name}")
        self.refresh()

    def import_ledger(self):
        name, _ = QFileDialog.getOpenFileName(self, "Chọn issued.csv", str(Path.home()), "CSV (*.csv)")
        if not name:
            return
        try:
            imported, skipped = self.service.import_legacy_ledger(Path(name))
        except (OSError, UnicodeError) as e:
            QMessageBox.warning(self, APP_NAME, f"Không đọc được file: {e}")
            return
        QMessageBox.information(self, APP_NAME, f"Đã nhập {imported} Key từ sổ cũ ({skipped} dòng bỏ qua do trùng hoặc lỗi).")
        self.refresh()

    def open_data_folder(self):
        os.startfile(str(self.base))
