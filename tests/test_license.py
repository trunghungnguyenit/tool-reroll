"""Giấy phép offline: Key ký số gắn máy, hạn nhập, số ngày dùng tính từ lúc kích hoạt, gia hạn cộng dồn, thu hồi, lưu DPAPI."""

import base64
import os
import struct
import subprocess
import sys
import time

import pytest
from nacl.signing import SigningKey, VerifyKey

from core import license as lic

pytestmark = pytest.mark.real_license

REAL_MACHINE_HASH = lic.machine_hash  # hàm thật, giữ lại trước khi fixture thay bằng máy giả
REAL_PUBLIC_KEY_B64 = lic.PUBLIC_KEY_B64

MACHINE_A = bytes(range(16))
MACHINE_B = bytes(range(16, 32))
NOW = 1_800_000_000.0  # mốc cố định (đã sau ngày build nên không vướng kiểm tra đồng hồ)


@pytest.fixture
def seller():
    return SigningKey.generate()


@pytest.fixture
def env(tmp_path, monkeypatch, seller):
    """Máy A với giấy phép trong thư mục tạm, khóa công khai của người bán thử."""
    monkeypatch.setattr(lic, "APP_DIR", tmp_path)
    monkeypatch.setattr(lic, "LICENSE_PATH", tmp_path / "license.dat")
    monkeypatch.setattr(lic, "USED_PATH", tmp_path / "used_keys.dat")
    monkeypatch.setattr(lic, "REVOKED_PATH", tmp_path / "revoked.dat")
    monkeypatch.setattr(lic, "PUBLIC_KEY_B64", base64.b64encode(bytes(seller.verify_key)).decode())
    state = {"machine": MACHINE_A}
    monkeypatch.setattr(time, "time", lambda: NOW)  # đồng hồ máy đứng ở NOW; test cần thời gian khác thì tự đặt lại hoặc truyền now=
    monkeypatch.setattr(lic, "machine_hash", lambda: state["machine"])
    monkeypatch.setattr(lic.build_info, "build_time", lambda: None)
    return state


DAY = 86400


def key_for(seller, machine=MACHINE_A, now=NOW, ttl=lic.KEY_TTL_S, days=30):
    return lic.issue_key(seller, lic.format_machine_code(machine), days, now=now, ttl_s=ttl)


def revoke_for(seller, machine=MACHINE_A, now=NOW, ttl=lic.KEY_TTL_S):
    return lic.issue_revoke_key(seller, lic.format_machine_code(machine), now=now, ttl_s=ttl)


def legacy_key_for(seller, machine=MACHINE_A, now=NOW, ttl=lic.KEY_TTL_S):
    """Key định dạng v1 (app trước khi đổi khóa): phiên bản, mã máy, lúc cấp, hạn nhập, key_id. App hiện tại không còn đọc loại này."""
    payload = struct.pack(">B16sII8s", 1, machine, int(now), int(now) + ttl, bytes([7]) * 8)
    return lic._group(lic._b32(payload + seller.sign(payload).signature), 8)


class TestMachineCode:
    def test_roundtrip_and_format(self):
        code = lic.format_machine_code(MACHINE_A)
        assert code.count("-") == 7 and all(len(g) == 4 for g in code.split("-"))
        assert lic.parse_machine_code(code) == MACHINE_A

    def test_tolerates_case_spaces_and_missing_dashes(self):
        code = lic.format_machine_code(MACHINE_A)
        assert lic.parse_machine_code("  " + code.lower().replace("-", " ") + "\n") == MACHINE_A

    def test_typo_is_caught_by_checksum(self):
        code = lic.format_machine_code(MACHINE_A)
        bad = ("B" if code[0] != "B" else "C") + code[1:]
        with pytest.raises(lic.LicenseError, match="Mã máy không đúng"):
            lic.parse_machine_code(bad)

    def test_garbage_is_rejected_not_crashing(self):
        for text in ("", "!!!", "ABC", "1111-1111"):
            with pytest.raises(lic.LicenseError):
                lic.parse_machine_code(text)

    def test_real_machine_hash_is_stable_and_16_bytes(self):
        a, b = REAL_MACHINE_HASH(), REAL_MACHINE_HASH()
        assert a == b and len(a) == 16
        assert lic.parse_machine_code(lic.format_machine_code(a)) == a


class TestVerifyKey:
    def test_valid_key(self, env, seller):
        info = lic.verify_key(key_for(seller), MACHINE_A)
        assert info.machine == MACHINE_A and info.expires_at - info.issued_at == lic.KEY_TTL_S and len(info.key_id) == 16
        assert info.version == 2 and info.kind == lic.KIND_ACTIVATE and info.days == 30

    def test_days_are_part_of_the_signature(self, env, seller):
        """Sửa số ngày dùng (30 → 3000) trong Key phải hỏng chữ ký."""
        raw = bytearray(lic._unb32(key_for(seller)))
        raw[26:28] = (3000).to_bytes(2, "big")  # trường days
        with pytest.raises(lic.LicenseError, match="sai chữ ký"):
            lic.verify_key(lic._b32(bytes(raw)), MACHINE_A)

    def test_revoke_key_has_kind_and_no_days(self, env, seller):
        info = lic.verify_key(revoke_for(seller), MACHINE_A)
        assert info.kind == lic.KIND_REVOKE and info.days is None

    @pytest.mark.parametrize("days", [0, -5, 3651, 1.5, True, None])
    def test_issue_rejects_bad_days(self, env, seller, days):
        with pytest.raises(lic.LicenseError, match="Số ngày"):
            lic.issue_key(seller, lic.format_machine_code(MACHINE_A), days)

    @pytest.mark.parametrize("ttl", [0, -1, lic.MAX_ENTRY_TTL_S + 1])
    def test_issue_rejects_bad_entry_window(self, env, seller, ttl):
        with pytest.raises(lic.LicenseError, match="Hạn nhập"):
            lic.issue_key(seller, lic.format_machine_code(MACHINE_A), 30, ttl_s=ttl)

    def test_key_is_pasteable_in_any_layout(self, env, seller):
        text = key_for(seller)
        mangled = "  " + text.lower().replace("-", "\n") + "  "
        assert lic.verify_key(mangled, MACHINE_A).key_id == lic.verify_key(text, MACHINE_A).key_id

    def test_other_machine_is_rejected(self, env, seller):
        with pytest.raises(lic.LicenseError, match="máy khác"):
            lic.verify_key(key_for(seller, machine=MACHINE_B), MACHINE_A)

    def test_key_from_another_seller_is_rejected(self, env):
        forged = key_for(SigningKey.generate())
        with pytest.raises(lic.LicenseError, match="sai chữ ký"):
            lic.verify_key(forged, MACHINE_A)

    def test_any_changed_character_breaks_the_key(self, env, seller):
        text = key_for(seller).replace("-", "")
        for pos in (0, 10, 60, len(text) - 6):  # phần mã máy, thời gian, chữ ký
            ch = "A" if text[pos] != "A" else "B"
            with pytest.raises(lic.LicenseError):
                lic.verify_key(text[:pos] + ch + text[pos + 1:], MACHINE_A)

    def test_extending_expiry_invalidates_signature(self, env, seller):
        """Sửa hạn nhập trong phần được ký để kéo dài 24h phải hỏng chữ ký."""
        raw = bytearray(lic._unb32(key_for(seller)))
        raw[22:26] = (int(NOW) + 10 * 365 * 86400).to_bytes(4, "big")  # trường expires_at (hạn nhập)
        with pytest.raises(lic.LicenseError, match="sai chữ ký"):
            lic.verify_key(lic._b32(bytes(raw)), MACHINE_A)

    def test_key_with_other_format_version_is_rejected(self, env, seller):
        """Key ký đúng nhưng thuộc phiên bản định dạng khác (bản app cũ/mới) phải báo rõ, không đoán nghĩa các trường."""
        payload = lic._PAYLOAD.pack(lic.KEY_VERSION + 1, 1, MACHINE_A, int(NOW), int(NOW) + 86400, 30, bytes([1]) * 8)
        text = lic._b32(payload + seller.sign(payload).signature)
        with pytest.raises(lic.LicenseError, match="phiên bản khác"):
            lic.verify_key(text, MACHINE_A)

    def test_wrong_length_and_garbage(self, env, seller):
        for text in ("", "ABCD", key_for(seller)[:-9], key_for(seller) + "AAAA", "!!!! ????"):
            with pytest.raises(lic.LicenseError):
                lic.verify_key(text, MACHINE_A)

    def test_each_key_has_unique_id(self, env, seller):
        ids = {lic.verify_key(key_for(seller), MACHINE_A).key_id for _ in range(20)}
        assert len(ids) == 20


class TestWindow:
    def info(self, seller, now=NOW, ttl=lic.KEY_TTL_S):
        return lic.verify_key(key_for(seller, now=now, ttl=ttl), MACHINE_A)

    def test_inside_and_boundary(self, env, seller):
        info = self.info(seller)
        lic.check_window(info, NOW)
        lic.check_window(info, NOW + lic.KEY_TTL_S)  # đúng giây cuối vẫn được

    def test_expires_after_24h_even_if_never_used(self, env, seller):
        with pytest.raises(lic.LicenseError, match="hết hạn.*24 giờ"):
            lic.check_window(self.info(seller), NOW + lic.KEY_TTL_S + 1)

    def test_short_ttl_is_reported_in_hours(self, env, seller):
        with pytest.raises(lic.LicenseError, match="6 giờ"):
            lic.check_window(self.info(seller, ttl=6 * 3600), NOW + 6 * 3600 + 5)

    def test_clock_before_issue_time(self, env, seller):
        with pytest.raises(lic.LicenseError, match="sớm hơn lúc cấp"):
            lic.check_window(self.info(seller), NOW - lic.CLOCK_SKEW_S - 60)
        lic.check_window(self.info(seller), NOW - lic.CLOCK_SKEW_S + 60)  # lệch nhẹ giữa hai máy thì chấp nhận

    def test_clock_rolled_back_before_build_date(self, env, seller, monkeypatch):
        from datetime import datetime

        monkeypatch.setattr(lic.build_info, "build_time", lambda: datetime.fromtimestamp(NOW + 3 * 86400))
        info = self.info(seller, now=NOW + 3 * 86400)
        lic.check_window(info, NOW + 3 * 86400)
        monkeypatch.setattr(lic.build_info, "build_time", lambda: datetime.fromtimestamp(NOW + 10 * 86400))
        with pytest.raises(lic.LicenseError, match="sớm hơn ngày tạo bản"):
            lic.check_window(info, NOW + 3 * 86400)


class TestActivate:
    def test_activate_then_installed_ok(self, env, seller):
        assert lic.check_installed().missing
        info = lic.activate(key_for(seller), now=NOW)
        status = lic.check_installed()
        assert status.ok and status.info.key_id == info.key_id
        lic.require_active()  # không ném

    def test_not_activated_means_require_active_raises(self, env):
        with pytest.raises(lic.LicenseError, match="Chưa kích hoạt"):
            lic.require_active()

    def test_expired_key_cannot_activate_and_leaves_nothing(self, env, seller):
        with pytest.raises(lic.LicenseError, match="hết hạn"):
            lic.activate(key_for(seller), now=NOW + lic.KEY_TTL_S + 60)
        assert not lic.LICENSE_PATH.exists() and not lic.USED_PATH.exists()

    def test_key_for_other_machine_cannot_activate(self, env, seller):
        with pytest.raises(lic.LicenseError, match="máy khác"):
            lic.activate(key_for(seller, machine=MACHINE_B), now=NOW)
        assert lic.check_installed().missing

    def test_key_is_single_use_even_after_license_is_deleted(self, env, seller):
        key = key_for(seller)
        lic.activate(key, now=NOW)
        lic.LICENSE_PATH.unlink()  # ví dụ người dùng xóa giấy phép để 'làm lại'
        with pytest.raises(lic.LicenseError, match="đã được dùng"):
            lic.activate(key, now=NOW + 60)
        lic.activate(key_for(seller, now=NOW + 120), now=NOW + 120)  # Key mới thì được

    def test_license_survives_after_key_window_closed(self, env, seller, monkeypatch):
        """Hạn 24h chỉ là hạn NHẬP Key: kích hoạt rồi thì dùng suốt số ngày của gói, không phụ thuộc hạn nhập."""
        lic.activate(key_for(seller, days=30), now=NOW)
        monkeypatch.setattr(time, "time", lambda: NOW + 20 * DAY)
        assert lic.check_installed().ok

    def test_copied_license_does_not_work_on_another_machine(self, env, seller):
        """Chép nguyên file giấy phép (và cả exe) sang máy khác: mã máy khác nên không hợp lệ."""
        lic.activate(key_for(seller), now=NOW)
        env["machine"] = MACHINE_B
        status = lic.check_installed()
        assert not status.ok and not status.missing and "máy khác" in status.reason
        with pytest.raises(lic.LicenseError):
            lic.require_active()

    def test_dpapi_blob_from_elsewhere_is_unreadable(self, env, seller):
        lic.activate(key_for(seller), now=NOW)
        lic.LICENSE_PATH.write_bytes(lic.LICENSE_PATH.read_bytes()[:-8] + b"XXXXXXXX")  # như blob của máy khác/bị sửa
        status = lic.check_installed()
        assert not status.ok and "không dùng được trên máy này" in status.reason

    def test_plain_json_license_is_not_accepted(self, env, seller):
        """Tự viết file giấy phép dạng chữ thường (không qua DPAPI) không có tác dụng."""
        lic.LICENSE_PATH.write_text('{"key": "%s"}' % key_for(seller), encoding="utf-8")
        assert not lic.check_installed().ok

    def test_forged_license_with_other_sellers_key_is_rejected(self, env):
        evil = SigningKey.generate()
        lic._write_protected(lic.LICENSE_PATH, {"key": key_for(evil)})
        status = lic.check_installed()
        assert not status.ok and "sai chữ ký" in status.reason

    def test_unwritable_location_gives_actionable_message(self, env, seller, monkeypatch):
        def boom(path, obj):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(lic, "_write_protected", boom)
        with pytest.raises(lic.LicenseError, match="quyền Admin"):
            lic.activate(key_for(seller), now=NOW)

    def test_failure_to_record_used_id_refuses_activation(self, env, seller, monkeypatch):
        """Không ghi được sổ Key đã dùng thì không kích hoạt: nếu không, dán lại cùng Key sẽ cộng ngày mãi."""
        real = lic._write_protected

        def only_license(path, obj):
            if path == lic.USED_PATH:
                raise OSError("đĩa đầy")
            return real(path, obj)

        monkeypatch.setattr(lic, "_write_protected", only_license)
        with pytest.raises(lic.LicenseError, match="Không ghi được"):
            lic.activate(key_for(seller), now=NOW)
        assert lic.check_installed().missing

    def test_failure_to_write_license_gives_the_key_back(self, env, seller, monkeypatch):
        real = lic._write_protected
        state = {"fail": True}

        def flaky(path, obj):
            if path == lic.LICENSE_PATH and state["fail"]:
                raise OSError("khóa bởi phần mềm khác")
            return real(path, obj)

        monkeypatch.setattr(lic, "_write_protected", flaky)
        key = key_for(seller)
        with pytest.raises(lic.LicenseError):
            lic.activate(key, now=NOW)
        state["fail"] = False
        lic.activate(key, now=NOW)  # Key chưa bị tính là đã dùng
        assert lic.check_installed().ok

    def test_deleting_used_keys_does_not_allow_replay_to_add_days(self, env, seller):
        key = key_for(seller, days=30, ttl=10 * DAY)
        lic.activate(key, now=NOW)
        lic.USED_PATH.unlink()
        with pytest.raises(lic.LicenseError, match="đã được dùng"):
            lic.activate(key, now=NOW + DAY)
        assert lic.check_installed(now=NOW + DAY).expires_at == int(NOW + 30 * DAY)

    def test_two_renewals_across_a_last_seen_update_accumulate(self, env, seller):
        """Gia hạn hai lần, giữa hai lần có cập nhật mốc giờ: ngày cộng dồn đủ (khóa chung bảo vệ đọc-sửa-ghi giữa các luồng)."""
        lic.activate(key_for(seller, days=30), now=NOW)
        later = NOW + 2 * 3600
        lic.activate(key_for(seller, now=later, days=30), now=later)
        st = lic.check_installed(now=later + 4000)
        assert st.ok and st.expires_at == int(NOW + 30 * DAY + 30 * DAY)

    def test_renewal_while_clock_is_rolled_back_keeps_the_remaining_days(self, env, seller):
        lic.activate(key_for(seller, days=60), now=NOW)
        lic.check_installed(now=NOW + 3600)  # last_seen = NOW + 1h
        lic.check_installed(now=NOW + 3 * DAY)  # last_seen = NOW + 3 ngày
        back = NOW + DAY  # đồng hồ bị lùi 2 ngày so với lần chạy trước
        assert not lic.check_installed(now=back).ok
        lic.activate(key_for(seller, now=back, days=30), now=back)
        st = lic.check_installed(now=back)
        assert st.ok and st.expires_at == int(NOW + 60 * DAY + 30 * DAY) and st.activated_at == int(NOW)


class TestPlanDuration:
    """Số ngày dùng tính từ lúc KÍCH HOẠT (không phải lúc cấp), hết hạn thì chặn, gia hạn cộng dồn."""

    def test_days_count_from_activation_not_from_issue(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW + 3600)  # nhập sau lúc cấp 1 giờ
        st = lic.check_installed(now=NOW + 3600)
        assert st.ok and st.expires_at == int(NOW + 3600 + 30 * DAY) and st.activated_at == int(NOW + 3600)

    def test_boundary_last_second_is_still_valid(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        end = NOW + 30 * DAY
        assert lic.check_installed(now=end).ok
        st = lic.check_installed(now=end + 1)
        assert not st.ok and st.expired and not st.missing and "hết hạn" in st.reason and st.expires_at == int(end)

    def test_expired_license_blocks_require_active(self, env, seller, monkeypatch):
        lic.activate(key_for(seller, days=30), now=NOW)
        monkeypatch.setattr(time, "time", lambda: NOW + 31 * DAY)
        with pytest.raises(lic.LicenseError, match="hết hạn.*gia hạn"):
            lic.require_active()

    def test_renewal_adds_days_to_remaining_time(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        later = NOW + 10 * DAY  # còn 20 ngày
        lic.activate(key_for(seller, now=later, days=60), now=later)
        st = lic.check_installed(now=later)
        assert st.ok and st.expires_at == int(NOW + 30 * DAY + 60 * DAY)
        assert st.activated_at == int(NOW)  # giữ ngày kích hoạt đầu tiên

    def test_renewal_after_expiry_counts_from_now(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        later = NOW + 40 * DAY  # đã hết hạn 10 ngày
        assert lic.check_installed(now=later).expired
        lic.activate(key_for(seller, now=later, days=30), now=later)
        st = lic.check_installed(now=later)
        assert st.ok and st.expires_at == int(later + 30 * DAY)

    def test_long_plan_one_year(self, env, seller):
        lic.activate(key_for(seller, days=365), now=NOW)
        assert lic.check_installed(now=NOW + 364 * DAY).ok and not lic.check_installed(now=NOW + 366 * DAY).ok

    def test_license_without_expiry_field_is_rejected(self, env, seller):
        """Xóa trường hạn dùng khỏi giấy phép v2 không biến nó thành vĩnh viễn."""
        lic._write_protected(lic.LICENSE_PATH, {"key": lic._canonical(key_for(seller)), "activated_at": int(NOW)})
        st = lic.check_installed()
        assert not st.ok and "thiếu hạn dùng" in st.reason

    def test_clock_rolled_back_is_detected(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        assert lic.check_installed(now=NOW + 10 * DAY).ok  # ghi nhận đã thấy giờ này
        st = lic.check_installed(now=NOW + DAY)  # chỉnh lùi đồng hồ để kéo dài hạn
        assert not st.ok and "sớm hơn lần chạy trước" in st.reason and not st.expired

    def test_small_clock_skew_is_tolerated(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        assert lic.check_installed(now=NOW - 60).ok

    def test_new_key_clears_a_clock_block(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        assert lic.check_installed(now=NOW + 10 * DAY).ok
        later = NOW + DAY
        assert not lic.check_installed(now=later).ok
        lic.activate(key_for(seller, now=later, days=30), now=later)  # người bán cấp Key gia hạn: giờ chuẩn lại
        assert lic.check_installed(now=later).ok

    def test_failure_to_store_last_seen_does_not_break_license(self, env, seller, monkeypatch):
        lic.activate(key_for(seller, days=30), now=NOW)

        def fail(path, obj):
            raise OSError("đĩa chỉ đọc")

        monkeypatch.setattr(lic, "_write_protected", fail)
        assert lic.check_installed(now=NOW + 2 * DAY).ok

    def test_renewal_key_cannot_be_used_twice(self, env, seller):
        key = key_for(seller, days=30)
        lic.activate(key, now=NOW)
        with pytest.raises(lic.LicenseError, match="đã được dùng"):
            lic.activate(key, now=NOW + 60)


class TestCrossProcessLock:
    """Mutex tên của Windows: một TIẾN TRÌNH khác đang giữ khóa thì activate/check_installed phải chờ."""

    HOLDER = chr(10).join(["import time", "from core import license as lic", "with lic._locked():",
                           "    print('ready', flush=True)", "    time.sleep({hold})"])

    def start_holder(self, hold):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.Popen([sys.executable, "-c", self.HOLDER.format(hold=hold)], cwd=root, text=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        assert proc.stdout.readline().strip() == "ready"  # tiến trình kia đã giữ khóa
        return proc

    def test_waits_for_another_process_to_release(self):
        proc = self.start_holder(1.0)
        try:
            began = time.perf_counter()
            with lic._locked():
                waited = time.perf_counter() - began
            assert waited >= 0.5
        finally:
            proc.wait(timeout=10)

    def test_gives_up_waiting_instead_of_hanging_the_app(self, monkeypatch):
        monkeypatch.setattr(lic, "_MUTEX_WAIT_MS", 100)
        proc = self.start_holder(2.0)
        try:
            began = time.perf_counter()
            with lic._locked():
                waited = time.perf_counter() - began
            assert waited < 1.5
        finally:
            proc.wait(timeout=10)

    def test_lock_is_reentrant_within_one_thread(self):
        with lic._locked(), lic._locked():
            pass


class TestRequireActive:
    def test_returns_the_expiry_so_callers_can_schedule_the_stop(self, env, seller):
        lic.activate(key_for(seller, days=30), now=NOW)
        assert lic.require_active() == int(NOW + 30 * DAY)

    def test_raises_when_not_valid(self, env, seller):
        with pytest.raises(lic.LicenseError):
            lic.require_active()


class TestOldFormatKeys:
    """Khóa ký đã đổi và Key v1 không còn được đọc: khách cũ nhận lý do rõ ràng thay vì 'sai chữ ký'."""

    def test_old_format_key_is_refused_with_a_clear_reason(self, env, seller):
        with pytest.raises(lic.LicenseError, match="thuộc bản cũ"):
            lic.activate(legacy_key_for(seller), now=NOW)
        assert lic.check_installed().missing

    def test_installed_old_license_asks_for_a_new_key(self, env, seller):
        lic._write_protected(lic.LICENSE_PATH, {"key": lic._canonical(legacy_key_for(seller)), "activated_at": int(NOW)})
        st = lic.check_installed(now=NOW + 5000 * DAY)
        assert not st.ok and not st.missing and "thuộc bản cũ" in st.reason

    def test_a_v2_key_replaces_an_old_license_without_inheriting_it(self, env, seller):
        lic._write_protected(lic.LICENSE_PATH, {"key": lic._canonical(legacy_key_for(seller)), "activated_at": int(NOW)})
        later = NOW + 5 * DAY
        lic.activate(key_for(seller, now=later, days=30), now=later)
        st = lic.check_installed(now=later)
        assert st.ok and st.expires_at == int(later + 30 * DAY) and st.activated_at == int(later)


class TestRevoke:
    def activated(self, seller, days=30):
        lic.activate(key_for(seller, days=days), now=NOW)

    def test_revoke_key_blocks_the_license(self, env, seller, monkeypatch):
        self.activated(seller)
        later = NOW + 5 * DAY
        info = lic.activate(revoke_for(seller, now=later), now=later)
        st = lic.check_installed(now=later)
        assert info.kind == lic.KIND_REVOKE and not st.ok and not st.missing and "thu hồi" in st.reason
        monkeypatch.setattr(time, "time", lambda: later)
        with pytest.raises(lic.LicenseError, match="thu hồi"):
            lic.require_active()

    def test_revoke_failure_midway_can_be_retried(self, env, seller, monkeypatch):
        self.activated(seller)
        later = NOW + 5 * DAY
        key = revoke_for(seller, now=later)
        real = lic._write_protected
        state = {"fail": True}

        def flaky(path, obj):
            if path == lic.REVOKED_PATH and state["fail"]:
                raise OSError("khóa")
            return real(path, obj)

        monkeypatch.setattr(lic, "_write_protected", flaky)
        with pytest.raises(lic.LicenseError):
            lic.activate(key, now=later)
        assert not lic.check_installed(now=later).ok  # giấy phép đã vô hiệu, không bị hở
        state["fail"] = False
        lic.activate(key, now=later)  # nhập lại được, không báo 'trước lệnh thu hồi'
        assert "thu hồi" in lic.check_installed(now=later).reason

    def test_restoring_old_license_file_does_not_undo_revoke(self, env, seller):
        self.activated(seller)
        saved = lic.LICENSE_PATH.read_bytes()
        later = NOW + 5 * DAY
        lic.activate(revoke_for(seller, now=later), now=later)
        lic.LICENSE_PATH.write_bytes(saved)  # người dùng chép lại giấy phép cũ
        st = lic.check_installed(now=later)
        assert not st.ok and "thu hồi" in st.reason

    def test_keys_issued_before_revoke_are_refused_but_later_ones_work(self, env, seller):
        self.activated(seller)
        unused_old = key_for(seller, now=NOW + DAY, days=30, ttl=10 * DAY)
        lic.activate(revoke_for(seller, now=NOW + 2 * DAY, ttl=10 * DAY), now=NOW + 3 * DAY)
        with pytest.raises(lic.LicenseError, match="trước lệnh thu hồi"):
            lic.activate(unused_old, now=NOW + 4 * DAY)
        fresh = key_for(seller, now=NOW + 3 * DAY, days=90)
        lic.activate(fresh, now=NOW + 4 * DAY)
        st = lic.check_installed(now=NOW + 4 * DAY)
        assert st.ok and st.expires_at == int(NOW + 4 * DAY + 90 * DAY)  # sau thu hồi: tính lại từ bây giờ, không cộng dồn

    def test_revoke_key_for_another_machine_is_rejected(self, env, seller):
        self.activated(seller)
        with pytest.raises(lic.LicenseError, match="máy khác"):
            lic.activate(revoke_for(seller, machine=MACHINE_B), now=NOW)
        assert lic.check_installed().ok

    def test_revoke_key_is_single_use_and_expires(self, env, seller):
        self.activated(seller)
        key = revoke_for(seller)
        with pytest.raises(lic.LicenseError, match="hết hạn"):
            lic.activate(key, now=NOW + 2 * DAY)
        lic.activate(key, now=NOW + 60)
        with pytest.raises(lic.LicenseError, match="đã được dùng"):
            lic.activate(key, now=NOW + 120)

    def test_revoke_works_even_without_a_license(self, env, seller):
        lic.activate(revoke_for(seller), now=NOW)
        st = lic.check_installed()
        assert not st.ok and not st.missing

    def test_revoke_from_other_seller_is_rejected(self, env):
        with pytest.raises(lic.LicenseError, match="sai chữ ký"):
            lic.activate(revoke_for(SigningKey.generate()), now=NOW)


class TestDpapi:
    def test_roundtrip_and_ciphertext_differs(self):
        data = b'{"key": "abc"}' * 10
        blob = lic._dpapi(data, protect=True)
        assert blob != data and data not in blob
        assert lic._dpapi(blob, protect=False) == data

    def test_tampered_blob_is_rejected(self):
        blob = bytearray(lic._dpapi(b"hello world", protect=True))
        blob[-3] ^= 0xFF
        with pytest.raises(OSError):
            lic._dpapi(bytes(blob), protect=False)


class TestPublicKey:
    def test_embedded_public_key_is_a_valid_ed25519_key(self):
        assert len(base64.b64decode(REAL_PUBLIC_KEY_B64)) == 32
        VerifyKey(base64.b64decode(REAL_PUBLIC_KEY_B64))

    def test_no_private_key_material_in_module(self):
        """Khóa riêng không được nằm trong mã nguồn đóng gói vào exe."""
        import inspect

        src = inspect.getsource(lic)
        assert "private" not in src.lower().replace("khóa riêng", "")


def test_private_key_can_never_be_committed():
    """Khóa riêng (và sổ cấp Key) có thể nằm trong thư mục dự án, nhưng không được nằm trong git, kể cả khi `git add .`."""
    import shutil
    import subprocess
    from pathlib import Path

    if shutil.which("git") is None:
        pytest.skip("không có git")
    root = Path(__file__).resolve().parent.parent
    tracked = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, encoding="utf-8",
                             stdin=subprocess.DEVNULL).stdout.splitlines()
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root, capture_output=True,
                               text=True, encoding="utf-8", stdin=subprocess.DEVNULL).stdout.splitlines()
    leaked = [f for f in tracked + untracked if f.endswith(".key") or Path(f).name == "issued.csv"]
    assert not leaked, f"file bí mật sẽ bị commit: {leaked}"


def test_installed_status_reports_activation_time(env, seller):
    lic.activate(key_for(seller), now=NOW)
    status = lic.check_installed()
    assert status.ok and status.activated_at == int(NOW)


def test_activation_time_missing_or_wrong_type_is_none_not_an_error(env, seller):
    key = key_for(seller)
    for bad in (None, "hôm qua", 1.5):
        lic._write_protected(lic.LICENSE_PATH, {"key": lic._canonical(key), "activated_at": bad, "expires_at": int(NOW + 30 * DAY)})
        status = lic.check_installed()
        assert status.ok and status.activated_at is None
