import base64
import ctypes
import sys
from ctypes import wintypes

from app.shop_sync.models import ShopConnection


class ShopSecretError(RuntimeError):
    pass


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    @classmethod
    def from_bytes(cls, data: bytes):
        buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        return cls(len(data), buffer)


def _dpapi(data: bytes, shop: ShopConnection, *, decrypt: bool) -> bytes:
    if sys.platform != "win32":
        raise ShopSecretError("请在 Windows 采集机上的 StaffDeck 配置快计师导出密码")
    crypt = ctypes.windll.crypt32
    local_free = ctypes.windll.kernel32.LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    source = _Blob.from_bytes(data)
    scope = _Blob.from_bytes(f"StaffDeck/Tmall/QuickAccountant/{shop.tenant_id}/{shop.profile_id}".encode())
    result = _Blob()
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    try:
        # 1 is CRYPTPROTECT_UI_FORBIDDEN. With no machine flag, only this Windows user can decrypt.
        if not operation(ctypes.byref(source), None, ctypes.byref(scope), None, None, 1, ctypes.byref(result)):
            raise ShopSecretError("无法访问采集机的加密存储，请用运行采集器的 Windows 用户重新保存密码")
        return ctypes.string_at(result.data, result.size)
    finally:
        if decrypt and result.data:
            ctypes.memset(result.data, 0, result.size)
        if not decrypt:
            ctypes.memset(source.data, 0, source.size)
        if result.data:
            local_free(result.data)


def protect_export_password(password: str, shop: ShopConnection) -> str:
    return base64.b64encode(_dpapi(password.encode(), shop, decrypt=False)).decode("ascii")


def unprotect_export_password(ciphertext: str, shop: ShopConnection) -> str:
    try:
        return _dpapi(base64.b64decode(ciphertext, validate=True), shop, decrypt=True).decode()
    except ValueError as exc:
        raise ShopSecretError("快计师导出密码无法读取，请在店铺设置中重新保存") from exc
