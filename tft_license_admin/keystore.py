"""Khóa riêng Ed25519 của người bán: tạo, nạp, nhập từ file cũ, đối chiếu với khóa công khai nhúng trong app khách."""

import base64
import binascii
import shutil
from pathlib import Path

from nacl.signing import SigningKey

from core import license as lic


class KeyStoreError(Exception):
    """Lỗi khóa; nội dung là câu tiếng Việt hiển thị thẳng cho người dùng."""


def _decode(text: str) -> SigningKey:
    try:
        raw = base64.b64decode(text.strip(), validate=True)
        if len(raw) != 32:
            raise ValueError("độ dài khóa sai")
        return SigningKey(raw)
    except (binascii.Error, ValueError):
        raise KeyStoreError("File không phải khóa riêng hợp lệ (cần 32 byte, mã hóa base64).") from None


def load(path: Path) -> SigningKey:
    try:
        return _decode(path.read_text(encoding="ascii"))
    except FileNotFoundError:
        raise KeyStoreError(f"Chưa có khóa riêng tại {path}.") from None
    except (OSError, UnicodeError) as e:
        raise KeyStoreError(f"Không đọc được {path} ({type(e).__name__}).") from None


def generate(path: Path) -> SigningKey:
    """Tạo khóa mới. KHÔNG bao giờ ghi đè khóa đang có (mất khóa là không cấp được Key nữa)."""
    if path.exists():
        raise KeyStoreError(f"Đã có khóa tại {path}. Không ghi đè.")
    key = SigningKey.generate()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(base64.b64encode(bytes(key)).decode("ascii"), encoding="ascii")
    return key


def import_key(source: Path, dest: Path) -> SigningKey:
    """Sao chép khóa có sẵn (đã kiểm tra hợp lệ) vào thư mục dữ liệu; file gốc giữ nguyên. Không ghi đè khóa đang có."""
    key = load(source)
    if dest.exists():
        raise KeyStoreError(f"Đã có khóa tại {dest}. Không ghi đè.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    return key


def public_b64(key: SigningKey) -> str:
    return base64.b64encode(bytes(key.verify_key)).decode("ascii")


def matches_app(key: SigningKey) -> bool:
    """Khóa công khai của khóa này có trùng khóa nhúng trong app khách (core/license.py) không? Không trùng thì Key cấp ra không dùng được."""
    return public_b64(key) == lic.PUBLIC_KEY_B64
