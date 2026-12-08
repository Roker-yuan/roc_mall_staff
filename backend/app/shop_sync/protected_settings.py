import base64
import ctypes
import sys
from ctypes import wintypes

from cryptography.fernet import Fernet, InvalidToken

from app.shop_sync.models import ShopConnection


class ShopSecretError(RuntimeError):
    pass


_MAC_PREFIX = "keychain-v1:"


def _mac_cipher(shop: ShopConnection, *, create: bool) -> Fernet:
    try:
        import Security
    except ImportError as exc:
        raise ShopSecretError("无法访问 macOS 钥匙串，请检查 StaffDeck 安装") from exc

    item = {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: "ai.staffdeck.shop-sync.quick-accountant",
        Security.kSecAttrAccount: f"{shop.tenant_id}/{shop.profile_id}",
    }
    query = {**item, Security.kSecReturnData: True, Security.kSecMatchLimit: Security.kSecMatchLimitOne}
    status, data = Security.SecItemCopyMatching(query, None)
    if create and status == Security.errSecItemNotFound:
        key = Fernet.generate_key()
        status, _ = Security.SecItemAdd({**item, Security.kSecValueData: key}, None)
        if status == Security.errSecSuccess:
            return Fernet(key)
        if status == Security.errSecDuplicateItem:
            status, data = Security.SecItemCopyMatching(query, None)

    if status == Security.errSecSuccess and data is not None:
        try:
            return Fernet(bytes(data))
        except ValueError as exc:
            raise ShopSecretError("快计师钥匙串密钥已损坏，请联系管理员") from exc
    raise ShopSecretError("无法读取快计师的钥匙串，请解锁钥匙串后重试")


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
    if sys.platform == "darwin":
        return _MAC_PREFIX + _mac_cipher(shop, create=True).encrypt(password.encode()).decode("ascii")
    return base64.b64encode(_dpapi(password.encode(), shop, decrypt=False)).decode("ascii")


def unprotect_export_password(ciphertext: str, shop: ShopConnection) -> str:
    try:
        if sys.platform == "darwin":
            if not ciphertext.startswith(_MAC_PREFIX):
                raise ValueError("The password was saved on a different platform")
            return _mac_cipher(shop, create=False).decrypt(ciphertext.removeprefix(_MAC_PREFIX).encode()).decode()
        return _dpapi(base64.b64decode(ciphertext, validate=True), shop, decrypt=True).decode()
    except (ValueError, InvalidToken) as exc:
        raise ShopSecretError("快计师导出密码无法读取，请在店铺设置中重新保存") from exc

def protect_login_password(password: str, shop: ShopConnection) -> str:
    key = Fernet.generate_key()
    payload = Fernet(key).encrypt(password.encode()).decode()
    return protect_export_password(key.decode(), shop) + ":" + payload


def unprotect_login_password(value: str, shop: ShopConnection) -> str:
    try:
        wrapped, payload = value.rsplit(":", 1)
        key = unprotect_export_password(wrapped, shop)
        return Fernet(key.encode()).decrypt(payload.encode()).decode()
    except (ValueError, InvalidToken) as exc:
        raise ShopSecretError("登录密码无法读取，请重新保存店铺账号密码") from exc
