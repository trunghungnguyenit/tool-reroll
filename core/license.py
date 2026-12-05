"""Giấy phép offline: Key ký số gắn với đúng một máy, có hạn NHẬP ngắn và (Key v2) có số ngày DÙNG tính từ lúc kích hoạt.

Luồng: exe hiện MÃ MÁY → người dùng gửi cho người bán → người bán chạy công cụ cấp Key (giữ KHÓA RIÊNG, nằm ngoài repo và
không bao giờ đóng vào exe) → người dùng dán Key. Exe chỉ có KHÓA CÔNG KHAI nên chỉ kiểm tra được chữ ký, không tự tạo Key được.

Key v2 = chữ ký Ed25519 của {phiên bản, kiểu Key, mã máy, lúc cấp, hạn nhập, số ngày dùng, key_id}. Mọi trường nằm trong phần được ký
nên sửa là hỏng chữ ký. Có hai kiểu Key: KÍCH HOẠT/GIA HẠN (cộng dồn số ngày vào hạn hiện có) và THU HỒI (vô hiệu mọi Key cấp trước nó
cho máy này). Khóa công khai đã được ĐỔI: Key/giấy phép v1 (khóa cũ) không còn đọc được, khách cũ phải được cấp Key v2 mới.
Kích hoạt xong, giấy phép lưu ở %PROGRAMDATA% bằng DPAPI (gắn với máy): chép file đó hay chép riêng exe sang máy khác đều vô dụng.
Mỗi key_id đã dùng được ghi lại nên không nhập lại cùng một Key.

Giới hạn đã chấp nhận (offline, Key đã gửi không hủy được, file giấy phép không ký riêng nên sửa tay được...): xem LUONG_CHAY.md, mục
"Giới hạn đã chấp nhận của giấy phép" — ghi ở một chỗ duy nhất."""

import base64
import contextlib
import ctypes
import hashlib
import json
import os
import secrets
import struct
import threading
import time
import zlib
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey

from core import build_info

# Khóa công khai Ed25519 (base64) của người bán. Khóa riêng KHÔNG nằm trong dự án này.
PUBLIC_KEY_B64 = "JeGfdXOdgN7807ZEbVeRVw+RMvwAQA5qX4k+W/qfG9Q="

KEY_VERSION = 2  # định dạng đang cấp (có kiểu Key và số ngày dùng)
KIND_ACTIVATE = 1  # kích hoạt lần đầu hoặc gia hạn
KIND_REVOKE = 2  # thu hồi: mọi Key cấp cho máy này lúc hoặc trước Key thu hồi đều hết tác dụng
MAX_PLAN_DAYS = 3650
MAX_ENTRY_TTL_S = 60 * 24 * 3600
DAY_S = 24 * 3600
KEY_TTL_S = 24 * 3600  # hạn NHẬP mặc định kể từ lúc cấp, kể cả khi chưa ai kích hoạt
CLOCK_SKEW_S = 600  # giờ máy người dùng được phép chậm hơn máy người bán chừng này
BUILD_SKEW_S = 24 * 3600  # giờ máy sớm hơn ngày đóng gói exe quá mức này là bất thường (đã chỉnh lùi đồng hồ)

_PAYLOAD = struct.Struct(">BB16sIIH8s")  # phiên bản, kiểu Key, mã máy, lúc cấp, hạn nhập, số ngày dùng, key_id
_SIG_LEN = 64
_OLD_FORMAT_KEY_LEN = 97  # độ dài Key định dạng v1 (bản app trước khi đổi khóa ký): nhận ra để báo đúng lý do
_SALT = b"TFTAutoBuy/license/v1"

APP_DIR = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "TFT_Auto_Buy"  # không phụ thuộc tài khoản Windows (chạy Admin)
LICENSE_PATH = APP_DIR / "license.dat"
USED_PATH = APP_DIR / "used_keys.dat"
REVOKED_PATH = APP_DIR / "revoked.dat"


class LicenseError(Exception):
    """Lỗi giấy phép; nội dung là câu tiếng Việt hiển thị thẳng cho người dùng."""


@dataclass(frozen=True)
class KeyInfo:
    machine: bytes
    issued_at: int
    expires_at: int  # hạn NHẬP Key (không phải hạn dùng)
    key_id: str
    version: int = KEY_VERSION
    kind: int = KIND_ACTIVATE
    days: int | None = None  # số ngày dùng kể từ lúc kích hoạt; None = Key thu hồi


@dataclass(frozen=True)
class Status:
    ok: bool
    reason: str = ""
    missing: bool = False  # chưa từng kích hoạt (khác với giấy phép có nhưng hỏng/không hợp lệ)
    info: KeyInfo | None = None
    activated_at: int | None = None  # giờ máy lúc kích hoạt lần đầu (giây Unix), để hiển thị
    expires_at: int | None = None  # hạn DÙNG (giây Unix); None khi chưa có giấy phép
    expired: bool = False  # giấy phép hợp lệ nhưng đã quá hạn dùng: cần Key gia hạn


# ------------------------------------------------------------------ mã hóa văn bản
def _b32(data: bytes) -> str:
    return base64.b32encode(data).decode("ascii").rstrip("=")


def _group(text: str, size: int) -> str:
    return "-".join(text[i:i + size] for i in range(0, len(text), size))


def _unb32(text: str) -> bytes:
    clean = "".join(ch for ch in str(text).upper() if not ch.isspace() and ch != "-")
    try:
        return base64.b32decode(clean + "=" * (-len(clean) % 8))
    except (ValueError, UnicodeError):
        raise LicenseError("Có ký tự không hợp lệ. Hãy dán nguyên văn, không gõ tay.") from None


def _canonical(text: str) -> str:
    return "".join(ch for ch in str(text).upper() if not ch.isspace() and ch != "-")


# ------------------------------------------------------------------ mã máy
def _machine_guid() -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except OSError:
        raise LicenseError("Không đọc được định danh của máy này nên không tạo được Mã máy.") from None


def _volume_serial() -> int:
    serial = wintypes.DWORD(0)
    root = os.environ.get("SystemDrive", "C:") + "\\"
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, ctypes.byref(serial), None, None, None, 0)
    return int(serial.value) if ok else 0


def machine_hash() -> bytes:
    """16 byte định danh máy: băm MachineGuid + số serial ổ hệ thống (đổi ổ hay cài lại Windows thì phải xin Key mới)."""
    raw = _SALT + b"|" + _machine_guid().encode("utf-8") + b"|" + str(_volume_serial()).encode("ascii")
    return hashlib.sha256(raw).digest()[:16]


def format_machine_code(machine: bytes) -> str:
    """Mã máy hiển thị cho người dùng: 16 byte + 4 byte kiểm tra (bắt lỗi chép sai), dạng XXXX-XXXX-..."""
    return _group(_b32(machine + struct.pack(">I", zlib.crc32(machine))), 4)


def parse_machine_code(text: str) -> bytes:
    raw = _unb32(text)
    if len(raw) != 20 or struct.pack(">I", zlib.crc32(raw[:16])) != raw[16:]:
        raise LicenseError("Mã máy không đúng (chép thiếu hoặc sai ký tự).")
    return raw[:16]


def machine_code() -> str:
    return format_machine_code(machine_hash())


# ------------------------------------------------------------------ cấp và kiểm tra Key
def public_key_bytes() -> bytes:
    if not PUBLIC_KEY_B64:
        raise LicenseError("Bản này chưa được cấu hình khóa công khai (lỗi đóng gói).")
    return base64.b64decode(PUBLIC_KEY_B64)


def _check_days(days: int) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_PLAN_DAYS:
        raise LicenseError(f"Số ngày dùng phải từ 1 đến {MAX_PLAN_DAYS}.")
    return days


def _issue(signing_key: SigningKey, machine_code_text: str, kind: int, days: int, now: float | None, ttl_s: int) -> str:
    machine = parse_machine_code(machine_code_text)
    if not 0 < int(ttl_s) <= MAX_ENTRY_TTL_S:
        raise LicenseError("Hạn nhập Key phải từ vài giây đến 60 ngày.")
    issued = int(time.time() if now is None else now)
    payload = _PAYLOAD.pack(KEY_VERSION, kind, machine, issued, issued + int(ttl_s), days, secrets.token_bytes(8))
    return _group(_b32(payload + signing_key.sign(payload).signature), 8)


def issue_key(signing_key: SigningKey, machine_code_text: str, days: int, now: float | None = None, ttl_s: int = KEY_TTL_S) -> str:
    """Dành cho công cụ của người bán (cần khóa riêng): Key kích hoạt/gia hạn `days` ngày cho đúng một Mã máy.
    `ttl_s` là hạn NHẬP Key; số ngày dùng chỉ bắt đầu đếm khi người dùng kích hoạt."""
    return _issue(signing_key, machine_code_text, KIND_ACTIVATE, _check_days(days), now, ttl_s)


def issue_revoke_key(signing_key: SigningKey, machine_code_text: str, now: float | None = None, ttl_s: int = KEY_TTL_S) -> str:
    """Key thu hồi: người dùng dán vào thì giấy phép trên máy đó mất hiệu lực, và mọi Key cấp lúc hoặc trước đó không nhập được nữa."""
    return _issue(signing_key, machine_code_text, KIND_REVOKE, 0, now, ttl_s)


def verify_key(key_text: str, machine: bytes, public_key: bytes | None = None) -> KeyInfo:
    """Kiểm tra định dạng, chữ ký và mã máy (KHÔNG kiểm tra thời gian: xem check_window). Chỉ nhận Key v2."""
    raw = _unb32(key_text)
    if len(raw) == _OLD_FORMAT_KEY_LEN and raw[0] != KEY_VERSION:
        raise LicenseError("Key này thuộc bản cũ nên không dùng được nữa. Hãy xin người bán Key mới.")
    if len(raw) != _PAYLOAD.size + _SIG_LEN:
        raise LicenseError("Key không đúng định dạng (thiếu hoặc thừa ký tự). Hãy dán nguyên văn Key đã nhận.")
    if raw[0] != KEY_VERSION:
        raise LicenseError("Key thuộc phiên bản khác, không dùng được với bản này.")
    payload, signature = raw[:_PAYLOAD.size], raw[_PAYLOAD.size:]
    try:
        VerifyKey(public_key if public_key is not None else public_key_bytes()).verify(payload, signature)
    except BadSignatureError:
        raise LicenseError("Key không hợp lệ (sai chữ ký). Hãy dán lại nguyên văn Key đã nhận.") from None
    _, kind, key_machine, issued, expires, days, key_id = _PAYLOAD.unpack(payload)
    if kind not in (KIND_ACTIVATE, KIND_REVOKE) or (kind == KIND_ACTIVATE and not 1 <= days <= MAX_PLAN_DAYS):
        raise LicenseError("Key thuộc phiên bản khác, không dùng được với bản này.")
    plan_days = days if kind == KIND_ACTIVATE else None
    if not secrets.compare_digest(key_machine, machine):
        raise LicenseError("Key này được cấp cho máy khác, không dùng được trên máy này.")
    return KeyInfo(machine=key_machine, issued_at=issued, expires_at=expires, key_id=key_id.hex(), version=KEY_VERSION, kind=kind, days=plan_days)


def check_window(info: KeyInfo, now: float) -> None:
    """Key còn trong hạn nhập không? Hạn tính từ lúc cấp nên Key hết hạn kể cả khi chưa từng được dùng."""
    if now > info.expires_at:
        hours = (info.expires_at - info.issued_at) / 3600
        raise LicenseError(f"Key đã hết hạn (chỉ có hiệu lực {hours:g} giờ kể từ lúc cấp). Hãy xin Key mới.")
    if now < info.issued_at - CLOCK_SKEW_S:
        raise LicenseError("Giờ trên máy sớm hơn lúc cấp Key. Hãy chỉnh lại ngày giờ Windows rồi thử lại.")
    built = build_info.build_time()
    if built is not None and now < built.timestamp() - BUILD_SKEW_S:
        raise LicenseError("Ngày giờ trên máy sớm hơn ngày tạo bản này. Hãy chỉnh lại ngày giờ Windows rồi thử lại.")


# ------------------------------------------------------------------ DPAPI (gắn dữ liệu với máy)
_UI_FORBIDDEN = 0x1
_LOCAL_MACHINE = 0x4


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_BLOB_P = ctypes.POINTER(_Blob)
_crypt32.CryptProtectData.argtypes = [_BLOB_P, wintypes.LPCWSTR, _BLOB_P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, _BLOB_P]
_crypt32.CryptProtectData.restype = wintypes.BOOL
_crypt32.CryptUnprotectData.argtypes = [_BLOB_P, ctypes.c_void_p, _BLOB_P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, _BLOB_P]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = ctypes.c_void_p
_kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
_kernel32.ReleaseMutex.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
_kernel32.CloseHandle.restype = wintypes.BOOL


def _blob_of(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.c_void_p)), buf  # buf phải còn sống tới khi gọi xong


def _dpapi(data: bytes, protect: bool) -> bytes:
    src, keep_src = _blob_of(data)
    entropy, keep_entropy = _blob_of(_SALT)
    out = _Blob()
    if protect:
        ok = _crypt32.CryptProtectData(ctypes.byref(src), "TFT_Auto_Buy", ctypes.byref(entropy), None, None,
                                       _UI_FORBIDDEN | _LOCAL_MACHINE, ctypes.byref(out))
    else:
        ok = _crypt32.CryptUnprotectData(ctypes.byref(src), None, ctypes.byref(entropy), None, None,
                                         _UI_FORBIDDEN, ctypes.byref(out))
    del keep_src, keep_entropy
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kernel32.LocalFree(out.pbData)


def _write_protected(path: Path, obj: dict) -> None:
    blob = _dpapi(json.dumps(obj).encode("utf-8"), protect=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")  # mỗi luồng một file tạm: hai bên ghi cùng lúc không đè nhau
    try:
        tmp.write_bytes(blob)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _read_protected(path: Path) -> dict:
    obj = json.loads(_dpapi(path.read_bytes(), protect=False))
    if not isinstance(obj, dict):
        raise ValueError("định dạng không đúng")
    return obj


# ------------------------------------------------------------------ kích hoạt và kiểm tra giấy phép đã lưu
_LOCK = threading.RLock()  # giao diện, luồng quét và kích hoạt cùng đọc-sửa-ghi license.dat: tuần tự hóa để không ghi đè bản vừa kích hoạt
_MUTEX_NAME = "Global\\TFT_Auto_Buy_license"  # cùng phạm vi với dữ liệu (cả máy): hai TIẾN TRÌNH cũng không ghi đè nhau (vd. bản chạy chớp nhoáng khi --selftest)
_MUTEX_WAIT_MS = 5000  # chờ tối đa chừng này; quá thì làm tiếp không khóa, thà có nguy cơ ghi đè hiếm còn hơn treo app
_WAIT_OBJECT_0, _WAIT_ABANDONED = 0x0, 0x80


@contextlib.contextmanager
def _locked():
    """Khóa đọc-sửa-ghi giấy phép: giữa các luồng (RLock) và giữa các tiến trình (mutex tên của Windows)."""
    with _LOCK:
        handle = _kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        held = False
        if handle:
            held = _kernel32.WaitForSingleObject(handle, _MUTEX_WAIT_MS) in (_WAIT_OBJECT_0, _WAIT_ABANDONED)
        try:
            yield
        finally:
            if handle:
                if held:
                    _kernel32.ReleaseMutex(handle)
                _kernel32.CloseHandle(handle)


def _used_ids() -> set[str]:
    try:
        ids = _read_protected(USED_PATH).get("ids", [])
        return {str(i) for i in ids}
    except (OSError, ValueError):
        return set()


def _revoked_before() -> int:
    """Mọi Key cấp lúc hoặc trước mốc này (Key thu hồi đã nhập) đều hết tác dụng; 0 nếu chưa từng bị thu hồi."""
    try:
        value = _read_protected(REVOKED_PATH).get("before", 0)
    except (OSError, ValueError):
        return 0
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _fmt_date(ts: float) -> str:
    return time.strftime("%d/%m/%Y", time.localtime(ts))


def _write_or_explain(path: Path, obj: dict) -> None:
    try:
        _write_protected(path, obj)
    except OSError as e:
        raise LicenseError(f"Không ghi được giấy phép vào {path.parent} ({e.strerror or type(e).__name__}). "
                           "Hãy chạy bằng quyền Admin.") from None


def activate(key_text: str, now: float | None = None, public_key: bytes | None = None) -> KeyInfo:
    """Nhập một Key (trong hạn nhập, đúng máy, chưa dùng, chưa bị thu hồi). Key kích hoạt/gia hạn cộng `days` ngày vào hạn dùng hiện có
    (hết hạn hoặc chưa có thì tính từ bây giờ); Key thu hồi vô hiệu giấy phép. Lỗi thì ném LicenseError (tiếng Việt)."""
    with _locked():
        return _activate(key_text, now, public_key)


def _activate(key_text: str, now: float | None, public_key: bytes | None) -> KeyInfo:
    ts = time.time() if now is None else now
    info = verify_key(key_text, machine_hash(), public_key)
    used = _used_ids()
    try:
        applied = _read_protected(LICENSE_PATH).get("applied")
    except (OSError, ValueError):
        applied = None
    used |= {str(a.get("id")) for a in applied if isinstance(a, dict)} if isinstance(applied, list) else set()  # sổ trong giấy phép: xóa used_keys.dat không đủ để nhập lại
    if info.key_id in used:
        raise LicenseError("Key này đã được dùng rồi. Mỗi Key chỉ dùng một lần; hãy xin Key mới nếu cần.")
    check_window(info, ts)
    if info.issued_at <= _revoked_before():
        raise LicenseError("Key này được cấp trước lệnh thu hồi nên không còn dùng được. Hãy xin Key mới.")
    stored_used = _used_ids()
    _write_or_explain(USED_PATH, {"ids": sorted(stored_used | {info.key_id})})  # ghi TRƯỚC: không ghi được thì không kích hoạt
    try:
        if info.kind == KIND_REVOKE:
            _write_or_explain(LICENSE_PATH, {"revoked": True, "revoked_at": int(ts)})  # giấy phép vô hiệu trước; lỗi giữa chừng vẫn nhập lại được
            _write_or_explain(REVOKED_PATH, {"before": info.issued_at})
        else:
            _write_or_explain(LICENSE_PATH, _renewed_license(info, key_text, ts, public_key))
    except LicenseError:
        try:
            _write_protected(USED_PATH, {"ids": sorted(stored_used)})  # chưa áp dụng được: trả Key về trạng thái chưa dùng
        except OSError:
            pass
        raise
    return info


def _carried(previous: dict, public_key: bytes | None) -> tuple[bool, int | None]:
    """(còn của máy này?, hạn dùng đang lưu) của giấy phép đã lưu: hợp lệ và chưa thu hồi thì còn của máy này — kể cả đã hết hạn hay
    đồng hồ đang bị lùi."""
    if previous.get("revoked"):
        return False, None
    try:
        info = verify_key(str(previous.get("key", "")), machine_hash(), public_key)
    except LicenseError:
        return False, None
    if info.kind != KIND_ACTIVATE or info.issued_at <= _revoked_before():
        return False, None
    expires = previous.get("expires_at")
    return (True, expires) if isinstance(expires, int) and not isinstance(expires, bool) else (False, None)


def _renewed_license(info: KeyInfo, key_text: str, ts: float, public_key: bytes | None) -> dict:
    """Nội dung giấy phép sau khi nhập Key kích hoạt/gia hạn: hạn mới = max(hạn hiện có, bây giờ) + số ngày của Key.
    Giấy phép cũ còn là của máy này thì giữ hạn, ngày kích hoạt đầu tiên và nhật ký; mốc giờ đã thấy được đặt lại theo giờ hiện tại (đây là
    cách gỡ khi bị chặn vì đồng hồ), còn số ngày còn lại không bao giờ mất."""
    try:
        previous = _read_protected(LICENSE_PATH)
    except (OSError, ValueError):
        previous = {}
    carry, carried = _carried(previous, public_key)
    first = previous.get("activated_at") if carry else None
    history = previous.get("applied") if carry and isinstance(previous.get("applied"), list) else []
    history = [*history[-49:], {"id": info.key_id, "at": int(ts), "days": info.days}]
    return {
        "key": _canonical(key_text),
        "activated_at": first if isinstance(first, int) and not isinstance(first, bool) else int(ts),
        "expires_at": int(max(carried if carried is not None else ts, ts) + info.days * DAY_S),
        "last_seen": int(ts),
        "applied": history,
    }


def check_installed(public_key: bytes | None = None, now: float | None = None) -> Status:
    """Giấy phép đã lưu có dùng được trên máy này không: chữ ký, mã máy, chưa bị thu hồi, chưa quá hạn dùng."""
    with _locked():
        return _check_installed(public_key, now)


def _check_installed(public_key: bytes | None, now: float | None) -> Status:
    ts = time.time() if now is None else now
    try:
        data = _read_protected(LICENSE_PATH)
    except FileNotFoundError:
        return Status(False, "Chưa kích hoạt.", missing=True)
    except (OSError, ValueError):
        return Status(False, "Giấy phép không dùng được trên máy này (có thể bị sao chép từ máy khác hoặc đã hỏng). "
                             "Hãy kích hoạt lại bằng Key mới.")
    revoked_text = "Giấy phép trên máy này đã bị thu hồi. Hãy liên hệ người bán để xin Key mới."
    if data.get("revoked"):
        return Status(False, revoked_text)
    try:
        info = verify_key(str(data.get("key", "")), machine_hash(), public_key)
    except LicenseError as e:
        return Status(False, f"Giấy phép không hợp lệ: {e}")
    if info.kind != KIND_ACTIVATE:
        return Status(False, "Giấy phép không hợp lệ: không phải Key kích hoạt.")
    activated = data.get("activated_at")
    activated = activated if isinstance(activated, int) and not isinstance(activated, bool) else None
    expires = data.get("expires_at")
    if not isinstance(expires, int) or isinstance(expires, bool):
        return Status(False, "Giấy phép bị hỏng (thiếu hạn dùng). Hãy kích hoạt lại bằng Key mới.", info=info, activated_at=activated)
    if info.issued_at <= _revoked_before():
        return Status(False, revoked_text, info=info, activated_at=activated)
    last_seen = data.get("last_seen")
    built = build_info.build_time()
    rolled_back = (isinstance(last_seen, int) and ts < last_seen - CLOCK_SKEW_S) or (built is not None and ts < built.timestamp() - BUILD_SKEW_S)
    if rolled_back:
        return Status(False, "Giờ trên máy sớm hơn lần chạy trước. Hãy chỉnh lại ngày giờ Windows cho đúng rồi mở lại.",
                      info=info, activated_at=activated, expires_at=expires)
    if ts > expires:
        return Status(False, f"Giấy phép đã hết hạn ngày {_fmt_date(expires)}. Hãy xin Key gia hạn từ người bán.",
                      info=info, activated_at=activated, expires_at=expires, expired=True)
    if not isinstance(last_seen, int) or ts > last_seen + 3600:  # ghi mốc thời gian đã thấy, nhiều nhất mỗi giờ một lần
        try:
            _write_protected(LICENSE_PATH, {**data, "last_seen": int(ts)})
        except OSError:
            pass
    return Status(True, info=info, activated_at=activated, expires_at=expires)


def require_active() -> int | None:
    """Gọi ở những bước quan trọng (khởi động, bấm Bắt đầu, bật quét, vòng quét): ném LicenseError nếu chưa/không còn hợp lệ,
    ngược lại trả hạn dùng (giây Unix) để bên gọi hẹn giờ dừng đúng lúc hết hạn."""
    status = check_installed()
    if not status.ok:
        raise LicenseError(status.reason)
    return status.expires_at
