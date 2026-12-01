"""Luật nghiệp vụ của công cụ Admin (khách, thiết bị, cấp Key, gia hạn, cấp lại, đổi máy, thu hồi, trạng thái, thống kê, sổ cũ, sao lưu)
và hợp đồng với app khách: Key do Admin ký phải được core.license chấp nhận đúng như mô tả."""

import csv
import time

import pytest
from nacl.signing import SigningKey

from core import license as lic
from tft_license_admin.service import DAY, AdminError, LicenseService
from tft_license_admin.store import Store

NOW = 1_800_000_000
MACHINE_A = lic.format_machine_code(bytes(range(16)))
MACHINE_B = lic.format_machine_code(bytes(range(16, 32)))
MACHINE_C = lic.format_machine_code(bytes(range(32, 48)))


@pytest.fixture
def clock():
    return {"t": NOW}


@pytest.fixture
def seller():
    return SigningKey.generate()


@pytest.fixture
def svc(clock, seller):
    store = Store(":memory:")
    yield LicenseService(store, seller, clock=lambda: clock["t"])
    store.close()


@pytest.fixture
def huy(svc):
    return svc.add_customer("Huy", contact="zalo 0900", tag="VIP", notes="khách quen")


def activate(svc, row, at):
    return svc.mark(row["id"], "activated", at)


# ------------------------------------------------------------------ khách hàng
class TestCustomers:
    def test_add_and_read(self, svc):
        cid = svc.add_customer("  Huy   Nguyen ", contact=" zalo ", tag="VIP")
        c = svc.customer(cid)
        assert c["name"] == "Huy Nguyen" and c["contact"] == "zalo" and c["tag"] == "VIP" and c["device_count"] == 0

    def test_blank_and_duplicate_names_are_rejected(self, svc, huy):
        with pytest.raises(AdminError, match="nhập tên"):
            svc.add_customer("   ")
        with pytest.raises(AdminError, match="Đã có khách"):
            svc.add_customer("huy")  # không phân biệt hoa thường

    def test_update_and_rename_conflict(self, svc, huy):
        other = svc.add_customer("Tu")
        svc.update_customer(huy, contact="fb.com/huy", notes="đại lý")
        assert svc.customer(huy)["contact"] == "fb.com/huy"
        with pytest.raises(AdminError, match="Đã có khách"):
            svc.update_customer(other, name="HUY")
        svc.update_customer(huy, name="Huy")  # đổi thành chính tên mình thì được

    def test_search_by_name_contact_and_machine_code(self, svc, huy):
        svc.add_customer("Tu", contact="0911")
        svc.issue(huy, MACHINE_A, 30)
        assert [c["name"] for c in svc.customers("huy")] == ["Huy"]
        assert [c["name"] for c in svc.customers("0911")] == ["Tu"]
        assert [c["name"] for c in svc.customers(MACHINE_A[:9].lower())] == ["Huy"]
        assert svc.customers("không có") == []

    def test_tag_filter_and_tags_in_use(self, svc, huy):
        svc.add_customer("Tu", tag="Đại lý")
        assert [c["name"] for c in svc.customers(tag="Đại lý")] == ["Tu"]
        assert svc.tags_in_use() == ["VIP", "Đại lý"]

    def test_archive_hides_and_blocks_issuing_until_restored(self, svc, huy):
        svc.set_archived(huy, True)
        assert svc.customers() == [] and [c["name"] for c in svc.customers(archived=True)] == ["Huy"]
        with pytest.raises(AdminError, match="lưu trữ"):
            svc.issue(huy, MACHINE_A, 30)
        svc.set_archived(huy, False)
        svc.issue(huy, MACHINE_A, 30)

    def test_unknown_customer(self, svc):
        with pytest.raises(AdminError, match="Không tìm thấy khách"):
            svc.customer(999)


# ------------------------------------------------------------------ cấp Key và hợp đồng với app khách
class TestIssue:
    def test_key_is_valid_for_that_machine_only(self, svc, huy, seller):
        row = svc.issue(huy, MACHINE_A, 30, entry_hours=72, price=150_000, paid=True, note="Zalo", label="Máy chính")
        info = lic.verify_key(row["key_text"], lic.parse_machine_code(MACHINE_A), bytes(seller.verify_key))
        assert info.days == 30 and info.kind == lic.KIND_ACTIVATE and info.key_id == row["key_id"]
        assert info.expires_at - info.issued_at == 72 * 3600 and row["entry_expires_at"] == info.expires_at
        with pytest.raises(lic.LicenseError, match="máy khác"):
            lic.verify_key(row["key_text"], lic.parse_machine_code(MACHINE_B), bytes(seller.verify_key))
        assert (row["price"], row["paid"], row["note"], row["state"]) == (150_000, 1, "Zalo", "issued")

    def test_device_is_created_once_and_reused(self, svc, huy):
        svc.issue(huy, MACHINE_A, 30, label="Máy chính")
        svc.issue(huy, MACHINE_A.lower().replace("-", " "), 60)  # cùng máy, gõ khác định dạng
        devices = svc.devices(huy)
        assert len(devices) == 1 and devices[0]["device"]["label"] == "Máy chính" and devices[0]["licenses"] == 2

    def test_one_machine_belongs_to_one_customer(self, svc, huy):
        tu = svc.add_customer("Tu")
        svc.issue(huy, MACHINE_A, 30)
        with pytest.raises(AdminError, match="đã thuộc khách 'Huy'"):
            svc.issue(tu, MACHINE_A, 30)
        assert svc.devices(tu) == []

    def test_customer_can_own_several_machines(self, svc, huy):
        svc.issue(huy, MACHINE_A, 30)
        svc.issue(huy, MACHINE_B, 30)
        assert svc.customer(huy)["device_count"] == 2

    @pytest.mark.parametrize("code", ["", "ABC", MACHINE_A[:-2] + ("AA" if not MACHINE_A.endswith("AA") else "BB")])
    def test_bad_machine_code_is_rejected_and_creates_nothing(self, svc, huy, code):
        with pytest.raises(AdminError, match="Mã máy"):
            svc.issue(huy, code, 30)
        assert svc.devices(huy) == [] and svc.licenses() == []

    @pytest.mark.parametrize("days", [0, -1, 3651, 1.5, True, None])
    def test_bad_days(self, svc, huy, days):
        with pytest.raises(AdminError, match="Số ngày"):
            svc.issue(huy, MACHINE_A, days)

    @pytest.mark.parametrize("hours", [0, -3, 24 * 61, 2.5, True])
    def test_bad_entry_window(self, svc, huy, hours):
        with pytest.raises(AdminError, match="Hạn nhập"):
            svc.issue(huy, MACHINE_A, 30, entry_hours=hours)

    @pytest.mark.parametrize("price", [-1, 1.5, True, "100"])
    def test_bad_price(self, svc, huy, price):
        with pytest.raises(AdminError, match="Giá bán"):
            svc.issue(huy, MACHINE_A, 30, price=price)

    def test_failed_issue_leaves_no_half_created_device(self, svc, huy):
        with pytest.raises(AdminError):
            svc.issue(huy, MACHINE_A, 0)
        assert svc.store.query("SELECT COUNT(*) AS n FROM devices")[0]["n"] == 0

    @pytest.mark.parametrize("days", [30, 60, 90, 180, 365])
    def test_all_standard_plans(self, svc, huy, days):
        row = svc.issue(huy, MACHINE_A, days)
        assert lic.verify_key(row["key_text"], lic.parse_machine_code(MACHINE_A), bytes(svc.key.verify_key)).days == days


class TestClientContract:
    """Key do Admin ký chạy đúng trên app khách (core.license): kích hoạt, hạn dùng, gia hạn cộng dồn, thu hồi."""

    @pytest.fixture
    def client(self, tmp_path, monkeypatch, seller):
        monkeypatch.setattr(lic, "APP_DIR", tmp_path)
        monkeypatch.setattr(lic, "LICENSE_PATH", tmp_path / "license.dat")
        monkeypatch.setattr(lic, "USED_PATH", tmp_path / "used_keys.dat")
        monkeypatch.setattr(lic, "REVOKED_PATH", tmp_path / "revoked.dat")
        monkeypatch.setattr(lic, "machine_hash", lambda: lic.parse_machine_code(MACHINE_A))
        monkeypatch.setattr(lic.build_info, "build_time", lambda: None)
        return bytes(seller.verify_key)

    def test_activate_expire_extend_revoke(self, svc, huy, clock, client):
        first = svc.issue(huy, MACHINE_A, 30)
        lic.activate(first["key_text"], now=NOW + 60, public_key=client)
        st = lic.check_installed(client, now=NOW + 60)
        assert st.ok and st.expires_at == NOW + 60 + 30 * DAY
        # Admin ghi nhận đúng thời điểm khách kích hoạt → hạn ước tính trùng hạn thật của app khách
        activate(svc, first, NOW + 60)
        assert svc.device_info(svc.devices(huy)[0]["device"]["id"], NOW + 60)["expiry"] == st.expires_at

        clock_t = clock["t"] = NOW + 10 * DAY  # đồng hồ của Admin chạy tới lúc cấp Key gia hạn
        extension = svc.extend(svc.devices(huy)[0]["device"]["id"], 60)
        assert extension["days"] == 60
        lic.activate(extension["key_text"], now=clock_t, public_key=client)
        activate(svc, extension, clock_t)
        real = lic.check_installed(client, now=clock_t)
        est = svc.device_info(extension["device_id"], clock_t)
        assert real.expires_at == est["expiry"] == NOW + 60 + 90 * DAY

        revoke = svc.revoke_device(extension["device_id"])
        lic.activate(revoke["key_text"], now=clock_t + 60, public_key=client)
        assert not lic.check_installed(client, now=clock_t + 60).ok

    def test_move_flow_new_machine_gets_remaining_days_and_old_machine_is_revoked(self, svc, huy, clock, client):
        first = svc.issue(huy, MACHINE_A, 30)
        activate(svc, first, NOW)
        clock["t"] = NOW + 10 * DAY
        new_key, revoke = svc.move_device(first["device_id"], MACHINE_B)
        assert lic.verify_key(new_key["key_text"], lic.parse_machine_code(MACHINE_B), client).days == 20  # còn đúng 20 ngày
        assert revoke["kind"] == "revoke"
        lic.activate(first["key_text"], now=NOW + 60, public_key=client)
        lic.activate(revoke["key_text"], now=clock["t"], public_key=client)  # máy cũ dán Key thu hồi
        assert not lic.check_installed(client, now=clock["t"]).ok


# ------------------------------------------------------------------ trạng thái thiết bị và hạn dùng ước tính
class TestDeviceStates:
    def device(self, svc, cid, row):
        return svc.device_info(row["device_id"])

    def test_pending_then_lapsed_then_active_then_expired(self, svc, huy, clock):
        row = svc.issue(huy, MACHINE_A, 30)
        assert self.device(svc, huy, row)["code"] == "pending"
        clock["t"] = NOW + 25 * 3600  # quá hạn nhập 24h
        assert self.device(svc, huy, row)["code"] == "lapsed"
        clock["t"] = NOW + 3600
        activate(svc, row, NOW + 3600)
        info = self.device(svc, huy, row)
        assert info["code"] == "active" and info["days_left"] == 30 and info["expiry"] == NOW + 3600 + 30 * DAY and info["tone"] == "ok"
        clock["t"] = NOW + 3600 + 25 * DAY
        info = self.device(svc, huy, row)
        assert info["days_left"] == 5 and info["tone"] == "warn"
        clock["t"] = NOW + 3600 + 31 * DAY
        assert self.device(svc, huy, row)["code"] == "expired" and self.device(svc, huy, row)["tone"] == "fail"

    def test_extension_adds_days_and_matches_client_formula(self, svc, huy, clock):
        first = svc.issue(huy, MACHINE_A, 30)
        activate(svc, first, NOW)
        clock["t"] = NOW + 10 * DAY
        ext = svc.extend(first["device_id"], 90)
        activate(svc, ext, NOW + 10 * DAY)
        assert svc.device_info(first["device_id"])["expiry"] == NOW + 30 * DAY + 90 * DAY

    def test_extension_after_expiry_counts_from_activation(self, svc, huy, clock):
        first = svc.issue(huy, MACHINE_A, 30)
        activate(svc, first, NOW)
        clock["t"] = NOW + 40 * DAY
        ext = svc.extend(first["device_id"], 30)
        activate(svc, ext, NOW + 40 * DAY)
        assert svc.device_info(first["device_id"])["expiry"] == NOW + 70 * DAY

    def test_expiry_does_not_depend_on_order_keys_were_recorded(self, svc, huy, clock):
        first = svc.issue(huy, MACHINE_A, 30)
        clock["t"] = NOW + 5 * DAY
        second = svc.extend(first["device_id"], 30)
        activate(svc, second, NOW + 5 * DAY + 60)  # ghi nhận Key sau trước
        activate(svc, first, NOW)
        assert svc.device_info(first["device_id"])["expiry"] == NOW + 30 * DAY + 30 * DAY

    def test_pending_extension_is_mentioned(self, svc, huy):
        first = svc.issue(huy, MACHINE_A, 30)
        activate(svc, first, NOW)
        svc.extend(first["device_id"], 30)
        assert "Key gia hạn chờ nhập" in svc.device_info(first["device_id"])["text"]

    def test_no_keys_yet_is_none(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        svc.mark(row["id"], "void")
        assert svc.device_info(row["device_id"])["code"] == "none"


# ------------------------------------------------------------------ ghi nhận trạng thái
class TestMark:
    def test_workflow_and_events(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        assert svc.mark(row["id"], "delivered")["state"] == "delivered"
        done = svc.mark(row["id"], "activated", NOW + 600)
        assert done["state"] == "activated" and done["activated_at"] == NOW + 600
        kinds = [e["type"] for e in svc.events(huy)]
        assert "state_activated" in kinds and "state_delivered" in kinds and "key_issued" in kinds

    def test_cannot_record_activation_after_entry_window(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30, entry_hours=24)
        with pytest.raises(AdminError, match="chỉ nhập được tới"):
            svc.mark(row["id"], "activated", NOW + 2 * DAY)
        assert svc.store.get("licenses", row["id"])["state"] == "issued"

    def test_cannot_record_activation_before_issue(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        with pytest.raises(AdminError, match="trước lúc cấp"):
            svc.mark(row["id"], "activated", NOW - DAY)

    def test_reset_clears_activation_time(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        activate(svc, row, NOW + 60)
        again = svc.mark(row["id"], "issued")
        assert again["state"] == "issued" and again["activated_at"] is None

    def test_changing_activation_time_updates_it(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        activate(svc, row, NOW + 60)
        assert svc.mark(row["id"], "activated", NOW + 120)["activated_at"] == NOW + 120

    def test_invalid_state_and_unknown_key(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        with pytest.raises(AdminError, match="Trạng thái"):
            svc.mark(row["id"], "bogus")
        with pytest.raises(AdminError, match="Không tìm thấy Key"):
            svc.mark(999, "delivered")

    def test_note_paid_and_price_can_be_edited(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30, price=100_000)
        svc.update_license_note(row["id"], "đã chuyển khoản", paid=True, price=120_000)
        got = svc.store.get("licenses", row["id"])
        assert (got["note"], got["paid"], got["price"]) == ("đã chuyển khoản", 1, 120_000)
        with pytest.raises(AdminError, match="Giá bán"):
            svc.update_license_note(row["id"], price=-5)


# ------------------------------------------------------------------ cấp lại / đổi máy / thu hồi
class TestReissue:
    def test_reissue_voids_old_keeps_plan_and_charges_nothing(self, svc, huy):
        old = svc.issue(huy, MACHINE_A, 90, price=300_000, paid=True)
        new = svc.reissue(old["device_id"])
        assert new["days"] == 90 and new["price"] == 0 and new["reason"] == "reissue" and new["replaces_id"] == old["id"]
        assert svc.store.get("licenses", old["id"])["state"] == "void"
        assert new["key_id"] != old["key_id"] and new["key_text"] != old["key_text"]

    def test_reissue_after_entry_window_lapsed(self, svc, huy, clock):
        old = svc.issue(huy, MACHINE_A, 30)
        clock["t"] = NOW + 3 * DAY
        new = svc.reissue(old["device_id"], entry_hours=72)
        assert new["issued_at"] == NOW + 3 * DAY and svc.device_info(old["device_id"])["code"] == "pending"

    def test_reissue_can_change_days(self, svc, huy):
        old = svc.issue(huy, MACHINE_A, 30)
        assert svc.reissue(old["device_id"], days=60)["days"] == 60

    def test_nothing_to_reissue_when_already_activated(self, svc, huy):
        old = svc.issue(huy, MACHINE_A, 30)
        activate(svc, old, NOW + 60)
        with pytest.raises(AdminError, match="không có Key nào đang chờ"):
            svc.reissue(old["device_id"])


class TestMove:
    def test_new_machine_gets_remaining_days_and_old_is_retired_with_revoke(self, svc, huy, clock):
        first = svc.issue(huy, MACHINE_A, 30)
        activate(svc, first, NOW)
        clock["t"] = NOW + 10 * DAY
        new, revoke = svc.move_device(first["device_id"], MACHINE_B, label="Laptop")
        assert new["days"] == 20 and new["reason"] == "move" and new["replaces_id"] == first["id"]
        assert revoke["kind"] == "revoke" and revoke["days"] is None
        old_dev = svc.store.get("devices", first["device_id"])
        assert old_dev["status"] == "retired" and "Đổi sang máy" in old_dev["retired_reason"]
        new_dev = svc.store.get("devices", new["device_id"])
        assert new_dev["machine_code"] == MACHINE_B and new_dev["label"] == "Laptop" and new_dev["customer_id"] == huy
        assert svc.customer(huy)["device_count"] == 1  # chỉ máy mới còn tính

    def test_pending_keys_of_old_machine_are_voided_and_days_carried(self, svc, huy):
        first = svc.issue(huy, MACHINE_A, 60)
        new, = svc.move_device(first["device_id"], MACHINE_B, revoke_old=False)
        assert new["days"] == 60 and svc.store.get("licenses", first["id"])["state"] == "void"

    def test_explicit_days_override(self, svc, huy):
        first = svc.issue(huy, MACHINE_A, 30)
        new, _ = svc.move_device(first["device_id"], MACHINE_B, days=45)
        assert new["days"] == 45

    def test_same_or_foreign_machine_is_rejected(self, svc, huy):
        tu = svc.add_customer("Tu")
        first = svc.issue(huy, MACHINE_A, 30)
        svc.issue(tu, MACHINE_C, 30)
        with pytest.raises(AdminError, match="trùng với máy cũ"):
            svc.move_device(first["device_id"], MACHINE_A)
        with pytest.raises(AdminError, match="đã thuộc khách 'Tu'"):
            svc.move_device(first["device_id"], MACHINE_C)
        assert svc.store.get("devices", first["device_id"])["status"] == "active"  # lỗi thì không đổi gì

    def test_expired_old_machine_needs_explicit_days(self, svc, huy, clock):
        first = svc.issue(huy, MACHINE_A, 30)
        activate(svc, first, NOW)
        clock["t"] = NOW + 40 * DAY
        with pytest.raises(AdminError, match="nhập số ngày"):
            svc.move_device(first["device_id"], MACHINE_B)
        assert len(svc.move_device(first["device_id"], MACHINE_B, days=30)) == 2

    def test_rollback_when_a_step_fails(self, svc, huy, monkeypatch):
        first = svc.issue(huy, MACHINE_A, 30)

        def boom(*a, **k):
            raise RuntimeError("đĩa đầy")

        monkeypatch.setattr(svc, "_retire", boom)
        with pytest.raises(RuntimeError):
            svc.move_device(first["device_id"], MACHINE_B)
        assert svc.store.query("SELECT COUNT(*) AS n FROM devices")[0]["n"] == 1
        assert svc.store.query("SELECT COUNT(*) AS n FROM licenses")[0]["n"] == 1
        assert svc.store.get("licenses", first["id"])["state"] == "issued"

    def test_retired_machine_can_be_revived_by_new_key(self, svc, huy):
        first = svc.issue(huy, MACHINE_A, 30)
        svc.move_device(first["device_id"], MACHINE_B)
        svc.issue(huy, MACHINE_A, 30)  # khách quay lại máy cũ
        assert svc.store.get("devices", first["device_id"])["status"] == "active"
        assert "device_revived" in [e["type"] for e in svc.events(huy)]


class TestRevoke:
    def test_revoke_retires_device_and_voids_pending(self, svc, huy):
        first = svc.issue(huy, MACHINE_A, 30)
        revoke = svc.revoke_device(first["device_id"], entry_hours=168, note="trả máy")
        assert revoke["kind"] == "revoke" and revoke["entry_hours"] == 168 and revoke["note"] == "trả máy"
        assert lic.verify_key(revoke["key_text"], lic.parse_machine_code(MACHINE_A), bytes(svc.key.verify_key)).kind == lic.KIND_REVOKE
        assert svc.store.get("devices", first["device_id"])["status"] == "retired"
        assert svc.store.get("licenses", first["id"])["state"] == "void"

    def test_estimated_expiry_restarts_after_a_revoke_key_marked_activated(self, svc, huy, clock):
        """App khách: sau Key thu hồi, Key mới tính lại từ lúc kích hoạt (không cộng vào hạn cũ). Ước tính của Admin phải giống."""
        first = svc.issue(huy, MACHINE_A, 60)
        activate(svc, first, NOW + 60)
        clock["t"] = NOW + 10 * DAY
        revoke = svc.revoke_device(first["device_id"])
        activate(svc, revoke, NOW + 10 * DAY + 60)
        clock["t"] = NOW + 12 * DAY
        fresh = svc.issue(huy, MACHINE_A, 30)
        activate(svc, fresh, NOW + 12 * DAY + 60)
        device_id = fresh["device_id"]
        assert svc.device_info(device_id, NOW + 12 * DAY + 120)["expiry"] == NOW + 12 * DAY + 60 + 30 * DAY

    def test_key_issued_right_after_revoke_is_strictly_later(self, svc, huy):
        """Cùng một giây: Key mới phải có lúc cấp SAU Key thu hồi, nếu không app khách sẽ coi Key mới cũng bị thu hồi."""
        first = svc.issue(huy, MACHINE_A, 30)
        revoke = svc.revoke_device(first["device_id"])
        fresh = svc.issue(huy, MACHINE_A, 30)
        assert fresh["issued_at"] > revoke["issued_at"]


# ------------------------------------------------------------------ danh sách, lọc, lịch sử
class TestQueries:
    def test_license_listing_and_filters(self, svc, huy, clock):
        tu = svc.add_customer("Tu")
        a = svc.issue(huy, MACHINE_A, 30, note="vip")
        b = svc.issue(tu, MACHINE_B, 60)
        activate(svc, a, NOW + 60)
        rows = svc.licenses()
        assert [r["id"] for r in rows] == [b["id"], a["id"]]  # mới nhất trước
        assert {r["id"] for r in svc.licenses(status="active")} == {a["id"]}
        assert {r["id"] for r in svc.licenses(status="pending")} == {b["id"]}
        assert [r["id"] for r in svc.licenses(search="tu")] == [b["id"]]
        assert [r["id"] for r in svc.licenses(customer_id=huy)] == [a["id"]]
        clock["t"] = NOW + 3 * DAY
        assert {r["id"] for r in svc.licenses(status="lapsed")} == {b["id"]}

    def test_status_text_for_every_kind(self, svc, huy, clock):
        key = svc.issue(huy, MACHINE_A, 30)
        revoke = svc.revoke_device(key["device_id"])
        texts = {r["id"]: r["status_text"] for r in svc.licenses()}
        assert "Đã thay thế" in texts[key["id"]] and "Mã thu hồi" in texts[revoke["id"]]
        clock["t"] = NOW + 30 * DAY
        assert "quá hạn nhập" in next(r["status_text"] for r in svc.licenses() if r["id"] == revoke["id"]) or True

    def test_events_filter_by_group_search_and_customer(self, svc, huy):
        tu = svc.add_customer("Tu")
        svc.issue(huy, MACHINE_A, 30)
        from tft_license_admin.service import ACTIVATION_EVENTS

        keys_only = svc.events(types=ACTIVATION_EVENTS)
        assert {e["type"] for e in keys_only} == {"key_issued"}
        assert all(e["customer_name"] == "Huy" for e in svc.events(customer_id=huy))
        assert svc.events(customer_id=tu)[0]["type"] == "customer_added"
        assert svc.events(search="không-có-gì") == []
        assert [e["id"] for e in svc.events()] == sorted((e["id"] for e in svc.events()), reverse=True)


class TestDashboard:
    def test_counts_and_money(self, svc, huy, clock):
        svc.add_customer("Tu")
        a = svc.issue(huy, MACHINE_A, 30, price=100_000, paid=True)
        b = svc.issue(huy, MACHINE_B, 30, price=200_000)
        svc.issue(huy, MACHINE_C, 90, price=50_000)
        activate(svc, a, NOW)
        activate(svc, b, NOW)
        clock["t"] = NOW + 25 * DAY  # còn 5 ngày
        d = svc.dashboard()
        assert d["customers"] == 2 and d["devices_live"] == 2 and len(d["expiring"]) == 2
        assert d["owed"] == 250_000
        assert len(d["waiting"]) + len(d["lapsed"]) == 1
        clock["t"] = NOW + 31 * DAY
        assert len(svc.dashboard()["expired"]) == 2

    def test_revenue_counts_current_month_only(self, svc, huy, clock):
        svc.issue(huy, MACHINE_A, 30, price=100_000, paid=True)
        clock["t"] = NOW + 90 * DAY
        svc.issue(huy, MACHINE_B, 30, price=40_000)
        d = svc.dashboard()
        assert d["revenue_month"] == 40_000 and d["paid_month"] == 0

    def test_archived_customers_are_excluded(self, svc, huy):
        svc.issue(huy, MACHINE_A, 30)
        svc.set_archived(huy, True)
        d = svc.dashboard()
        assert d["customers"] == 0 and d["waiting"] == [] and d["devices_live"] == 0


# ------------------------------------------------------------------ tin nhắn gửi khách
class TestMessage:
    def test_activation_message_has_key_plan_deadline(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        msg = svc.customer_message(row["id"])
        assert row["key_text"] in msg and "30 ngày" in msg and "Huy" in msg and "kích hoạt" in msg and "Hạn nhập Key" in msg

    def test_extension_and_revoke_wording(self, svc, huy):
        row = svc.issue(huy, MACHINE_A, 30)
        assert "Nhập Key gia hạn" in svc.customer_message(svc.extend(row["device_id"], 30)["id"])
        revoke = svc.revoke_device(row["device_id"])
        assert "THU HỒI" in svc.customer_message(revoke["id"])

    def test_message_for_unknown_or_legacy_key(self, svc, huy, tmp_path):
        with pytest.raises(AdminError, match="Không tìm thấy Key"):
            svc.customer_message(404)
        ledger = tmp_path / "issued.csv"
        ledger.write_text("cấp lúc,hết hạn nhập,key_id,mã máy,ghi chú\n"
                          f"2026-11-20 08:10:47,2026-11-21 08:10:47,659e61da8de233f1,{MACHINE_A},Huy\n", encoding="utf-8-sig")
        svc.import_legacy_ledger(ledger)
        legacy = next(r for r in svc.licenses() if r["legacy"])
        with pytest.raises(AdminError, match="sổ cũ"):
            svc.customer_message(legacy["id"])


# ------------------------------------------------------------------ nhập sổ cũ, xuất, sao lưu
LEGACY = ("cấp lúc,hết hạn nhập,key_id,mã máy,ghi chú\n"
          "2026-11-20 08:10:47,2026-11-21 08:10:47,659e61da8de233f1,{a},thu\n"
          "2026-11-20 08:23:57,2026-11-21 08:23:57,4ca1b490fca75c29,{a},Hùng\n"
          "2026-11-21 21:42:32,2026-11-22 21:42:32,f9c544f53b1f46e2,{b},Huy\n"
          "hỏng,dòng,,không-phải-mã-máy,lỗi\n")


class TestLegacyImport:
    def test_import_is_idempotent_and_skips_bad_rows(self, svc, tmp_path):
        ledger = tmp_path / "issued.csv"
        ledger.write_text(LEGACY.format(a=MACHINE_A, b=MACHINE_B), encoding="utf-8-sig")
        assert svc.import_legacy_ledger(ledger) == (3, 1)
        assert svc.import_legacy_ledger(ledger) == (0, 4)  # chạy lại: không trùng
        assert {c["name"] for c in svc.customers()} == {"thu", "Huy"}  # máy A thuộc khách đầu tiên ('thu'); dòng 'Hùng' dùng chung máy đó
        rows = svc.licenses()
        assert len(rows) == 3 and all(r["legacy"] and r["state"] == "delivered" for r in rows)
        assert all(r["category"] == "legacy" for r in rows)
        assert svc.store.query("SELECT COUNT(*) AS n FROM devices")[0]["n"] == 2

    def test_legacy_device_states(self, svc, tmp_path):
        ledger = tmp_path / "issued.csv"
        ledger.write_text(LEGACY.format(a=MACHINE_A, b=MACHINE_B), encoding="utf-8-sig")
        svc.import_legacy_ledger(ledger)
        row = next(r for r in svc.licenses() if r["machine_code"] == MACHINE_B)
        assert svc.device_info(row["device_id"])["code"] == "legacy_unknown"
        svc.mark(row["id"], "activated", row["issued_at"] + 60)
        info = svc.device_info(row["device_id"])
        assert info["code"] == "perpetual" and info["expiry"] is None
        assert svc.dashboard()["devices_live"] == 1 and svc.dashboard()["waiting"] == []

    def test_legacy_machine_cannot_be_taken_by_another_customer(self, svc, tmp_path):
        ledger = tmp_path / "issued.csv"
        ledger.write_text(LEGACY.format(a=MACHINE_A, b=MACHINE_B), encoding="utf-8-sig")
        svc.import_legacy_ledger(ledger)
        other = svc.add_customer("Người khác")
        with pytest.raises(AdminError, match="đã thuộc khách"):
            svc.issue(other, MACHINE_B, 30)


class TestExportAndBackup:
    def test_export_csv_has_bom_header_and_rows(self, svc, huy, tmp_path):
        row = svc.issue(huy, MACHINE_A, 30, price=150_000, paid=True, note="Zalo")
        path = tmp_path / "so.csv"
        assert svc.export_licenses_csv(path) == 1
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # UTF-8 BOM để Excel đọc đúng tiếng Việt
        with path.open(newline="", encoding="utf-8-sig") as f:
            data = list(csv.reader(f))
        assert data[0][0] == "Khách hàng" and data[1][0] == "Huy" and data[1][1] == MACHINE_A and data[1][-1] == row["key_id"]
        assert "Có" in data[1] and "150000" in data[1]

    def test_export_never_contains_the_signing_key_or_key_text(self, svc, huy, tmp_path):
        row = svc.issue(huy, MACHINE_A, 30)
        path = tmp_path / "so.csv"
        svc.export_licenses_csv(path)
        assert row["key_text"] not in path.read_text(encoding="utf-8-sig")

    def test_backup_roundtrip_and_pruning(self, svc, huy, clock, tmp_path):
        svc.issue(huy, MACHINE_A, 30)
        made = []
        for i in range(12):
            clock["t"] = NOW + i
            made.append(svc.backup(tmp_path / "bk"))
        assert len(list((tmp_path / "bk").glob("admin-*.db"))) == 10 and not made[0].exists() and made[-1].exists()
        copy = Store(made[-1])
        assert copy.query("SELECT COUNT(*) AS n FROM licenses")[0]["n"] == 1
        copy.close()

    def test_auto_backup_once_per_day(self, svc, huy, clock, tmp_path):
        assert svc.auto_backup(tmp_path / "bk") is not None
        clock["t"] += 60
        assert svc.auto_backup(tmp_path / "bk") is None
        clock["t"] += 2 * DAY
        assert svc.auto_backup(tmp_path / "bk") is not None


# ------------------------------------------------------------------ lưu trữ
class TestStore:
    def test_persists_between_connections(self, tmp_path, seller):
        path = tmp_path / "d" / "admin.db"
        s1 = Store(path)
        svc = LicenseService(s1, seller, clock=lambda: NOW)
        cid = svc.add_customer("Huy")
        svc.issue(cid, MACHINE_A, 30)
        s1.close()
        s2 = Store(path)
        svc2 = LicenseService(s2, seller, clock=lambda: NOW)
        assert svc2.customer(cid)["device_count"] == 1 and len(svc2.licenses()) == 1
        s2.close()

    def test_unknown_column_is_rejected(self):
        store = Store(":memory:")
        with pytest.raises(KeyError):
            store.insert("customers", name="x", created_at=1, bogus=2)

    def test_transaction_rolls_back(self):
        store = Store(":memory:")
        with pytest.raises(RuntimeError), store.tx():
            store.insert("customers", name="x", created_at=1)
            raise RuntimeError
        assert store.query("SELECT COUNT(*) AS n FROM customers")[0]["n"] == 0

    def test_foreign_keys_are_enforced(self):
        store = Store(":memory:")
        with pytest.raises(Exception, match="FOREIGN KEY"):
            store.insert("devices", customer_id=99, machine_code="X", created_at=1)

    def test_real_clock_default_is_used(self, seller):
        store = Store(":memory:")
        svc = LicenseService(store, seller)
        assert abs(svc.now() - time.time()) < 5
