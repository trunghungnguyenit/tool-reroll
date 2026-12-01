"""Giao diện công cụ Admin (Qt offscreen): cửa sổ chính, các trang, hộp thoại cấp Key / gia hạn / đổi máy / ghi nhận, thiết lập khóa lần đầu."""

import base64
import time

import pytest
from nacl.signing import SigningKey
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from core import license as lic
from tft_license_admin import dialogs, keystore, paths, style
from tft_license_admin import main_window as mw
from tft_license_admin.service import DAY, LicenseService
from tft_license_admin.store import Store

NOW = int(time.time())
MACHINE_A = lic.format_machine_code(bytes(range(16)))
MACHINE_B = lic.format_machine_code(bytes(range(16, 32)))


@pytest.fixture
def clock():
    return {"t": NOW}


@pytest.fixture
def svc(clock):
    key = SigningKey.generate()
    store = Store(":memory:")
    yield LicenseService(store, key, clock=lambda: clock["t"])
    store.close()


@pytest.fixture
def win(qtbot, svc, tmp_path, monkeypatch):
    monkeypatch.setattr(lic, "PUBLIC_KEY_B64", base64.b64encode(bytes(svc.key.verify_key)).decode())  # khóa khớp app: không có biểu ngữ cảnh báo
    window = mw.MainWindow(svc, tmp_path)
    qtbot.addWidget(window)
    window.show()
    yield window
    window.close()
    window.deleteLater()  # không để cửa sổ cũ sống tiếp: mỗi lần đặt stylesheet toàn app phải vẽ lại mọi widget còn sống
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class TestMainWindow:
    def test_five_pages_and_nav_switching(self, win):
        assert list(win.nav) == ["dashboard", "customers", "keys", "history", "settings"]
        for key, button in win.nav.items():
            button.click()
            assert win.current_key() == key and button.isChecked()
            assert win.page_title.text() == dict((k, t) for k, t, _ in mw.PAGES)[key]

    def test_issue_button_is_visible_on_every_page(self, win):
        for key in win.nav:
            win.show_page(key)
            assert win.issue_btn.isVisible()

    def test_title_and_minimum_size(self, win):
        assert win.windowTitle() == "TFT License Admin" and win.minimumWidth() >= 900

    def test_warning_banner_only_when_key_does_not_match_app(self, win, monkeypatch):
        assert win.warning.isHidden()
        monkeypatch.setattr(lic, "PUBLIC_KEY_B64", base64.b64encode(bytes(SigningKey.generate().verify_key)).decode())
        win.refresh()
        assert not win.warning.isHidden() and "KHÔNG khớp" in win.warning.text()

    def test_issue_without_customers_offers_to_add_one(self, win, monkeypatch):
        asked = []
        monkeypatch.setattr(mw.QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.No)
        win.issue_key()
        assert asked and "thêm khách" in asked[0].lower()

    def test_theme_stylesheet_applies_and_has_tables_and_nav(self, win):
        css = QApplication.instance().styleSheet()
        assert "QPushButton[nav=" in css and "QTableWidget" in css and "QFrame#sidebar" in css


class TestIssueDialog:
    def test_full_flow_creates_key_for_new_machine(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        dlg = dialogs.IssueDialog(svc, cid)
        qtbot.addWidget(dlg)
        dlg.machine_edit.setText(MACHINE_A)
        dlg.plan.combo.setCurrentIndex(2)  # 90 ngày
        dlg.price.setValue(250_000)
        dlg.paid.setChecked(True)
        dlg.note_edit.setText("Zalo")
        dlg.label_edit.setText("Máy chính")
        dlg.ok_btn.click()
        assert dlg.result() == QDialog.DialogCode.Accepted
        row = dlg.license
        assert row["days"] == 90 and row["price"] == 250_000 and row["paid"] == 1 and row["note"] == "Zalo"
        assert svc.devices(cid)[0]["device"]["label"] == "Máy chính"

    def test_invalid_machine_code_shows_error_and_stays_open(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        dlg = dialogs.IssueDialog(svc, cid)
        qtbot.addWidget(dlg)
        dlg.machine_edit.setText("sai")
        dlg.ok_btn.click()
        assert not dlg.error.isHidden() and "Mã máy" in dlg.error.text()
        assert dlg.result() != QDialog.DialogCode.Accepted and svc.licenses() == []

    def test_custom_days_picker(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        dlg = dialogs.IssueDialog(svc, cid)
        qtbot.addWidget(dlg)
        dlg.show()
        assert dlg.plan.spin.isHidden()
        dlg.plan.combo.setCurrentIndex(dlg.plan.combo.count() - 1)
        assert not dlg.plan.spin.isHidden()
        dlg.plan.spin.setValue(45)
        assert dlg.plan.days() == 45

    def test_existing_device_is_listed_and_locks_machine_field(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30)
        dlg = dialogs.IssueDialog(svc, cid, device_id=row["device_id"])
        qtbot.addWidget(dlg)
        assert dlg.device_box.currentData() == row["device_id"]
        assert dlg.machine_edit.text() == MACHINE_A and dlg.machine_edit.isReadOnly() and not dlg.label_edit.isEnabled()
        dlg.device_box.setCurrentIndex(0)
        assert dlg.machine_edit.text() == "" and not dlg.machine_edit.isReadOnly()

    def test_preview_explains_days_start_at_activation(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        dlg = dialogs.IssueDialog(svc, cid)
        qtbot.addWidget(dlg)
        assert "khi khách kích hoạt" in dlg.preview.text()

    def test_default_entry_window_comes_from_settings(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        svc.store.set_setting("default_entry_hours", "72")
        dlg = dialogs.IssueDialog(svc, cid)
        qtbot.addWidget(dlg)
        assert dlg.entry.hours() == 72

    def test_customer_chosen_from_other_customers_machine_is_blocked(self, qtbot, svc):
        a, b = svc.add_customer("Huy"), svc.add_customer("Tu")
        svc.issue(a, MACHINE_A, 30)
        dlg = dialogs.IssueDialog(svc, b)
        qtbot.addWidget(dlg)
        dlg.machine_edit.setText(MACHINE_A)
        dlg.ok_btn.click()
        assert "đã thuộc khách 'Huy'" in dlg.error.text()


class TestReissueDialog:
    def test_extend_mode_creates_extension(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30)
        svc.mark(row["id"], "activated", NOW + 60)
        dlg = dialogs.ReissueDialog(svc, row["device_id"], dialogs.MODE_EXTEND)
        qtbot.addWidget(dlg)
        assert dlg.mode() == dialogs.MODE_EXTEND and not dlg.radios[dialogs.MODE_REISSUE].isEnabled()  # không có Key chờ để cấp lại
        dlg.ext_plan.combo.setCurrentIndex(1)  # 60 ngày
        dlg.ok_btn.click()
        assert dlg.licenses[0]["days"] == 60 and dlg.licenses[0]["reason"] == "extend"

    def test_reissue_mode_enabled_when_key_pending(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 90)
        dlg = dialogs.ReissueDialog(svc, row["device_id"], dialogs.MODE_REISSUE)
        qtbot.addWidget(dlg)
        assert dlg.mode() == dialogs.MODE_REISSUE and dlg.re_days.days() == 90
        dlg.ok_btn.click()
        assert dlg.licenses[0]["reason"] == "reissue" and svc.store.get("licenses", row["id"])["state"] == "void"

    def test_move_mode_requires_new_code_and_creates_both_keys(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 60)
        dlg = dialogs.ReissueDialog(svc, row["device_id"], dialogs.MODE_MOVE)
        qtbot.addWidget(dlg)
        dlg.ok_btn.click()
        assert "Mã máy mới" in dlg.error.text() and dlg.licenses == []
        dlg.mv_code.setText(MACHINE_B)
        assert dlg.mv_revoke.isChecked() and dlg.mv_days.days() == 60  # số ngày còn lại được điền sẵn
        dlg.ok_btn.click()
        assert [r["kind"] for r in dlg.licenses] == ["activate", "revoke"]

    def test_move_without_revoke(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 60)
        dlg = dialogs.ReissueDialog(svc, row["device_id"], dialogs.MODE_MOVE)
        qtbot.addWidget(dlg)
        dlg.mv_code.setText(MACHINE_B)
        dlg.mv_revoke.setChecked(False)
        dlg.ok_btn.click()
        assert len(dlg.licenses) == 1

    def test_revoke_mode_asks_for_confirmation(self, qtbot, svc, monkeypatch):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 60)
        dlg = dialogs.ReissueDialog(svc, row["device_id"], dialogs.MODE_REVOKE)
        qtbot.addWidget(dlg)
        monkeypatch.setattr(dialogs.QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
        dlg.ok_btn.click()
        assert dlg.licenses == [] and svc.store.get("devices", row["device_id"])["status"] == "active"
        monkeypatch.setattr(dialogs.QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dlg.ok_btn.click()
        assert dlg.licenses[0]["kind"] == "revoke" and svc.store.get("devices", row["device_id"])["status"] == "retired"

    def test_mode_switch_changes_panel_and_button(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 60)
        dlg = dialogs.ReissueDialog(svc, row["device_id"])
        qtbot.addWidget(dlg)
        dlg.radios[dialogs.MODE_REVOKE].setChecked(True)
        assert dlg.stack.currentIndex() == 3 and dlg.ok_btn.text() == "Tạo Key thu hồi"
        dlg.radios[dialogs.MODE_EXTEND].setChecked(True)
        assert dlg.stack.currentIndex() == 0 and dlg.ok_btn.text() == "Tạo Key"


class TestResultDialog:
    def test_shows_key_and_copies_key_and_message(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30)
        dlg = dialogs.ResultDialog(svc, [row])
        qtbot.addWidget(dlg)
        assert dlg.key_boxes[0].toPlainText() == row["key_text"] and dlg.key_boxes[0].isReadOnly()
        dlg.copy_buttons[0].click()
        assert QApplication.clipboard().text() == row["key_text"] and dlg.copy_buttons[0].text() == "Đã chép ✓"
        dlg.message_buttons[0].click()
        assert row["key_text"] in QApplication.clipboard().text() and "Huy" in QApplication.clipboard().text()

    def test_two_keys_for_move(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30)
        keys = svc.move_device(row["device_id"], MACHINE_B)
        dlg = dialogs.ResultDialog(svc, keys, "ghi chú cuối")
        qtbot.addWidget(dlg)
        assert len(dlg.key_boxes) == 2 and dlg.cancel_btn.isHidden() and dlg.ok_btn.text() == "Đóng"
        assert "THU HỒI" in dialogs.describe_license(svc, keys[1])


class TestMarkDialog:
    def test_mark_activated_with_time_and_payment(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30, price=100_000)
        dlg = dialogs.MarkDialog(svc, row["id"])
        qtbot.addWidget(dlg)
        assert dlg.radios["issued"].isChecked() and not dlg.when.isEnabled()
        dlg.radios["activated"].setChecked(True)
        assert dlg.when.isEnabled()
        dlg.paid.setChecked(True)
        dlg.note_edit.setText("đã chuyển khoản")
        dlg.ok_btn.click()
        got = svc.store.get("licenses", row["id"])
        assert got["state"] == "activated" and got["paid"] == 1 and got["note"] == "đã chuyển khoản"
        assert svc.device_info(row["device_id"])["code"] == "active"

    def test_time_past_entry_window_is_refused(self, qtbot, svc, clock):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30)
        clock["t"] = NOW + 5 * DAY
        dlg = dialogs.MarkDialog(svc, row["id"])
        qtbot.addWidget(dlg)
        dlg.radios["activated"].setChecked(True)
        dlg.when.setDateTime(dlg.when.dateTime().addDays(10))
        dlg.ok_btn.click()
        assert "chỉ nhập được tới" in dlg.error.text() and svc.store.get("licenses", row["id"])["state"] == "issued"

    def test_void(self, qtbot, svc):
        cid = svc.add_customer("Huy")
        row = svc.issue(cid, MACHINE_A, 30)
        dlg = dialogs.MarkDialog(svc, row["id"])
        qtbot.addWidget(dlg)
        dlg.radios["void"].setChecked(True)
        dlg.ok_btn.click()
        assert svc.store.get("licenses", row["id"])["state"] == "void"


class TestCustomerDialog:
    def test_add_and_edit(self, qtbot, svc):
        dlg = dialogs.CustomerDialog(svc)
        qtbot.addWidget(dlg)
        dlg.name_edit.setText("Huy")
        dlg.contact_edit.setText("zalo 0900")
        dlg.tag_box.setCurrentText("VIP")
        dlg.notes_edit.setPlainText("khách quen")
        dlg.ok_btn.click()
        c = svc.customer(dlg.customer_id)
        assert (c["name"], c["contact"], c["tag"], c["notes"]) == ("Huy", "zalo 0900", "VIP", "khách quen")
        edit = dialogs.CustomerDialog(svc, dlg.customer_id)
        qtbot.addWidget(edit)
        assert edit.name_edit.text() == "Huy"
        edit.contact_edit.setText("fb")
        edit.ok_btn.click()
        assert svc.customer(dlg.customer_id)["contact"] == "fb"

    def test_blank_name_is_refused(self, qtbot, svc):
        dlg = dialogs.CustomerDialog(svc)
        qtbot.addWidget(dlg)
        dlg.ok_btn.click()
        assert "nhập tên" in dlg.error.text() and dlg.result() != QDialog.DialogCode.Accepted


class TestPages:
    def populate(self, svc):
        huy = svc.add_customer("Huy", tag="VIP")
        tu = svc.add_customer("Tu")
        a = svc.issue(huy, MACHINE_A, 30, price=100_000)
        svc.mark(a["id"], "activated", NOW + 60)
        svc.issue(tu, MACHINE_B, 60)
        return huy, tu, a

    def test_dashboard_tiles_and_lists(self, win, svc):
        self.populate(svc)
        win.show_page("dashboard")
        tiles = {k: v[0].text() for k, v in win.pages["dashboard"].tiles.items()}
        assert tiles["customers"] == "2" and tiles["live"] == "1" and tiles["waiting"] == "1"
        assert win.pages["dashboard"].waiting.table.rowCount() == 1

    def test_customers_list_search_and_detail(self, win, svc):
        huy, tu, a = self.populate(svc)
        page = win.pages["customers"]
        win.show_page("customers")
        assert page.table.rowCount() == 2
        page.search.setText("tu")
        assert page.table.rowCount() == 1
        page.search.clear()
        style.select_id(page.table, huy)
        assert page.current == huy and page.name_label.text() == "Huy"
        assert page.devices.table.rowCount() == 1 and page.keys.table.rowCount() == 1 and page.events.table.rowCount() >= 1
        assert "VIP" in [page.tag_chip_row.itemAt(i).widget().text() for i in range(page.tag_chip_row.count())]

    def test_open_customer_selects_it(self, win, svc):
        huy, tu, _ = self.populate(svc)
        win.open_customer(tu)
        assert win.current_key() == "customers" and win.pages["customers"].current == tu

    def test_tag_filter(self, win, svc):
        self.populate(svc)
        page = win.pages["customers"]
        win.show_page("customers")
        page.tag_filter.setCurrentIndex(page.tag_filter.findData("VIP"))
        assert page.table.rowCount() == 1

    def test_archive_and_restore_from_detail(self, win, svc, monkeypatch):
        huy, _, _ = self.populate(svc)
        page = win.pages["customers"]
        win.open_customer(huy)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        page.archive_btn.click()
        assert svc.customer(huy)["archived"] == 1 and page.table.rowCount() == 1
        page.show_archived.setChecked(True)
        page.select_customer(huy)
        assert page.archive_btn.text() == "Khôi phục" and not page.issue_btn.isEnabled()
        page.archive_btn.click()
        assert svc.customer(huy)["archived"] == 0

    def test_keys_page_devices_and_keys_with_filters(self, win, svc):
        self.populate(svc)
        page = win.pages["keys"]
        win.show_page("keys")
        assert page.devices.table.rowCount() == 2 and page.keys.table.rowCount() == 2
        page.status.setCurrentIndex(page.status.findData("pending"))
        assert page.keys.table.rowCount() == 1 and page.devices.table.rowCount() == 1
        page.status.setCurrentIndex(0)
        page.search.setText("huy")
        assert page.keys.table.rowCount() == 1

    def test_device_buttons_follow_selection(self, win, svc):
        self.populate(svc)
        page = win.pages["keys"]
        win.show_page("keys")
        assert not any(b.isEnabled() for b in page.devices.buttons.values())
        page.devices.table.selectRow(0)
        assert all(b.isEnabled() for b in page.devices.buttons.values())

    def test_key_buttons_copy(self, win, svc):
        _, _, a = self.populate(svc)
        page = win.pages["keys"]
        win.show_page("keys")
        assert not page.keys.copy_btn.isEnabled()
        style.select_id(page.keys.table, a["id"])
        page.keys.copy_btn.click()
        assert QApplication.clipboard().text() == a["key_text"]
        page.keys.msg_btn.click()
        assert a["key_text"] in QApplication.clipboard().text() and "Huy" in QApplication.clipboard().text()

    def test_history_groups_and_search(self, win, svc):
        self.populate(svc)
        page = win.pages["history"]
        win.show_page("history")
        page.group.setCurrentIndex(page.group.findData("all"))
        all_rows = page.events.table.rowCount()
        page.group.setCurrentIndex(page.group.findData("activation"))
        activation_rows = page.events.table.rowCount()
        assert 0 < activation_rows < all_rows
        page.search.setText("Kích hoạt")
        assert page.events.table.rowCount() >= 1
        page.search.setText("không-có")
        assert page.events.table.rowCount() == 0

    def test_settings_page_reports_key_match_and_saves_default_entry(self, win, svc):
        page = win.pages["settings"]
        win.show_page("settings")
        assert page.key_state.text().startswith("✓")
        page.entry.setCurrentIndex(page.entry.findData(168))
        assert svc.store.setting("default_entry_hours") == "168"
        assert page.pub.text() == keystore.public_b64(svc.key)

    def test_settings_page_flags_mismatching_key(self, win, monkeypatch):
        monkeypatch.setattr(lic, "PUBLIC_KEY_B64", base64.b64encode(bytes(SigningKey.generate().verify_key)).decode())
        win.show_page("settings")
        assert win.pages["settings"].key_state.text().startswith("✗")

    def test_export_and_backup_actions(self, win, svc, tmp_path, monkeypatch):
        self.populate(svc)
        out = tmp_path / "so.csv"
        monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
        win.export_csv()
        assert out.exists() and "Huy" in out.read_text(encoding="utf-8-sig")
        win.backup_now()
        assert list(paths.backup_dir(tmp_path).glob("admin-*.db"))

    def test_import_ledger_action(self, win, svc, tmp_path, monkeypatch):
        ledger = tmp_path / "issued.csv"
        ledger.write_text("cấp lúc,hết hạn nhập,key_id,mã máy,ghi chú\n"
                          f"2026-11-20 08:10:47,2026-11-21 08:10:47,659e61da8de233f1,{MACHINE_A},Huy\n", encoding="utf-8-sig")
        monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", lambda *a, **k: (str(ledger), ""))
        shown = []
        monkeypatch.setattr(mw.QMessageBox, "information", lambda *a: shown.append(a[2]))
        win.import_ledger()
        assert "Đã nhập 1 Key" in shown[0] and len(svc.licenses()) == 1

    def test_issue_flow_from_window_shows_result(self, win, svc, qtbot, monkeypatch):
        cid = svc.add_customer("Huy")
        opened = []

        class FakeIssue:
            license = None

            def __init__(self, service, customer_id=None, device_id=None, parent=None):
                FakeIssue.license = service.issue(cid, MACHINE_A, 30)

            def exec(self):
                return QDialog.DialogCode.Accepted

        class FakeResult:
            def __init__(self, service, licenses, footer="", parent=None):
                opened.append(licenses)

            def exec(self):
                return 0

        monkeypatch.setattr(mw, "IssueDialog", FakeIssue)
        monkeypatch.setattr(mw, "ResultDialog", FakeResult)
        win.issue_key()
        assert opened and opened[0][0]["key_text"] == FakeIssue.license["key_text"]


class TestKeySetup:
    def test_create_new_key_in_data_dir_and_never_overwrites(self, qtbot, tmp_path, monkeypatch):
        monkeypatch.setattr(dialogs.QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dlg = dialogs.KeySetupDialog(tmp_path, [])
        qtbot.addWidget(dlg)
        assert not dlg.use_btn.isEnabled()
        dlg.new_btn.click()
        assert dlg.key is not None and paths.key_path(tmp_path).is_file() and dlg.result() == QDialog.DialogCode.Accepted
        again = dialogs.KeySetupDialog(tmp_path, [])
        qtbot.addWidget(again)
        again.new_btn.click()
        assert again.key is None and "Không ghi đè" in again.status.text()

    def test_candidate_key_is_copied_not_moved(self, qtbot, tmp_path):
        old = tmp_path / "old" / "private.key"
        old.parent.mkdir()
        original = keystore.generate(old)
        dlg = dialogs.KeySetupDialog(tmp_path / "data", [old])
        qtbot.addWidget(dlg)
        assert dlg.use_btn.isEnabled() and dlg.list.count() == 1
        dlg.use_btn.click()
        assert bytes(dlg.key) == bytes(original) and old.exists() and dlg.source == old
        assert paths.key_path(tmp_path / "data").read_text() == old.read_text()

    def test_invalid_candidate_is_reported(self, qtbot, tmp_path):
        bad = tmp_path / "bad.key"
        bad.write_text("khong-phai-khoa!!", encoding="ascii")
        dlg = dialogs.KeySetupDialog(tmp_path / "data", [bad])
        qtbot.addWidget(dlg)
        dlg.use_btn.click()
        assert dlg.key is None and "không phải khóa riêng hợp lệ" in dlg.status.text() and not paths.key_path(tmp_path / "data").exists()


class TestSelftest:
    def test_selftest_passes_and_writes_report(self, tmp_path):
        from tft_license_admin import app as admin_app

        out = tmp_path / "report.txt"
        assert admin_app.selftest(out) == 0
        text = out.read_text(encoding="utf-8")
        assert "TẤT CẢ ĐẠT" in text and text.count("OK ") == 3 and "LỖI" not in text

    def test_selftest_lists_every_module_of_the_package(self):
        from pathlib import Path

        from tft_license_admin import app as admin_app

        pkg = Path(admin_app.__file__).parent
        modules = {p.stem for p in pkg.glob("*.py") if p.stem not in ("__init__", "__main__", "run_admin", "keygen")}
        assert set(admin_app.MODULES) == modules

    def test_selftest_reports_failure_with_exit_code_1(self, tmp_path, monkeypatch):
        from tft_license_admin import app as admin_app
        from tft_license_admin import service

        monkeypatch.setattr(service.LicenseService, "issue", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("hỏng")))
        out = tmp_path / "report.txt"
        assert admin_app.selftest(out) == 1
        text = out.read_text(encoding="utf-8")
        assert "LỖI   giấy phép" in text and "CÓ LỖI" in text

    def test_run_app_dispatches_selftest(self, monkeypatch):
        from tft_license_admin import app as admin_app

        monkeypatch.setattr(admin_app, "selftest", lambda: 0)
        assert admin_app.run_app(["--selftest"]) == 0
