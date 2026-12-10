"""Native directory picker, invoked only by an authenticated local user action."""

from __future__ import annotations

import sys
from threading import Event, Lock

from app.shop_sync.storage import StorageError

_picker_lock = Lock()


def choose_directory() -> str | None:
    if not _picker_lock.acquire(blocking=False):
        raise StorageError("文件夹选择窗口已打开，请先完成或取消选择")
    try:
        if sys.platform == "win32":
            return _windows_directory()
        if sys.platform == "darwin":
            return _macos_directory()
        raise StorageError("当前环境不支持文件夹选择，请直接输入完整路径")
    finally:
        _picker_lock.release()


def _windows_directory():
    import ctypes as c
    import uuid

    ole = c.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [c.c_void_p, c.c_uint32]
    ole.CoInitializeEx.restype = c.c_long
    ole.CoCreateInstance.argtypes = [
        c.c_void_p,
        c.c_void_p,
        c.c_uint32,
        c.c_void_p,
        c.POINTER(c.c_void_p),
    ]
    ole.CoCreateInstance.restype = c.c_long
    ole.CoTaskMemFree.argtypes = [c.c_void_p]
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    # Starlette executes this synchronous endpoint in a worker thread.
    initialized = ole.CoInitializeEx(None, 2)
    if initialized < 0:
        raise StorageError("无法打开系统选择窗口，请直接输入完整的文件夹路径")
    dialog, item, name = c.c_void_p(), c.c_void_p(), c.c_void_p()

    def check(code):
        if code < 0:
            raise StorageError("无法打开系统文件夹选择器，请直接输入完整路径")

    def call(pointer, index, types=(), *args):
        table = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(c.c_long, c.c_void_p, *types)(table[index])(pointer, *args)

    try:
        clsid = (c.c_ubyte * 16).from_buffer_copy(
            uuid.UUID("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7").bytes_le
        )
        iid = (c.c_ubyte * 16).from_buffer_copy(
            uuid.UUID("D57C7288-D4AD-4768-BE02-9D969532D960").bytes_le
        )
        check(ole.CoCreateInstance(c.byref(clsid), None, 1, c.byref(iid), c.byref(dialog)))
        options = c.c_uint32()
        check(call(dialog, 10, (c.POINTER(c.c_uint32),), c.byref(options)))
        check(call(dialog, 9, (c.c_uint32,), options.value | 0x20 | 0x40 | 0x800))
        check(call(dialog, 17, (c.c_wchar_p,), "选择 StaffDeck 报表存储位置"))
        result = call(dialog, 3, (c.c_void_p,), None)
        if result & 0xFFFFFFFF == 0x800704C7:  # User cancelled; do not change settings.
            return None
        check(result)
        check(call(dialog, 20, (c.POINTER(c.c_void_p),), c.byref(item)))
        check(call(item, 5, (c.c_uint32, c.POINTER(c.c_void_p)), 0x80058000, c.byref(name)))
        return c.wstring_at(name.value)
    finally:
        if name.value:
            ole.CoTaskMemFree(name)
        if item.value:
            call(item, 2)
        if dialog.value:
            call(dialog, 2)
        ole.CoUninitialize()


def _macos_directory():
    try:
        import AppKit
        from PyObjCTools import AppHelper
    except ImportError as exc:
        raise StorageError("请在 Mac 桌面端选择文件夹，或直接输入完整路径") from exc
    if AppKit.NSApp() is None:
        raise StorageError("当前未运行 Mac 桌面窗口，请直接输入完整的文件夹路径")
    done = Event()
    result = {}

    def choose():
        try:
            panel = AppKit.NSOpenPanel.openPanel()
            panel.setTitle_("选择 StaffDeck 报表存储位置")
            panel.setCanChooseDirectories_(True)
            panel.setCanChooseFiles_(False)
            panel.setAllowsMultipleSelection_(False)
            panel.setCanCreateDirectories_(True)
            result["path"] = (
                str(panel.URL().path()) if panel.runModal() == AppKit.NSModalResponseOK else None
            )
        except Exception:  # noqa: BLE001 - native UI failures must return an actionable API error
            result["error"] = True
        finally:
            done.set()

    AppHelper.callAfter(choose)
    if not done.wait(300) or result.get("error"):
        raise StorageError("文件夹选择未完成，请关闭选择窗口后重试，或直接输入完整路径")
    return result.get("path")
