"""
Правильно типізовані виклики Win32.

Без явних ``restype``/``argtypes`` ctypes вважає, що функція повертає 32-бітний int.
На 64-бітній Windows вказівники (GlobalLock, GetClipboardData, GlobalAlloc …) обрізались
до 32 біт — і програма падала з «access violation» на першому ж читанні буфера обміну.
Тут кожна функція описана повністю, тож вказівники та дескриптори передаються без втрат.
"""
from __future__ import annotations

import sys

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("winapi доступний лише у Windows")

import ctypes
from ctypes import wintypes as W

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HGLOBAL = W.HANDLE


def _fn(dll, name, restype, *argtypes):
    f = getattr(dll, name)
    f.restype = restype
    f.argtypes = argtypes
    return f


# ── буфер обміну ──
OpenClipboard = _fn(user32, "OpenClipboard", W.BOOL, W.HWND)
CloseClipboard = _fn(user32, "CloseClipboard", W.BOOL)
EmptyClipboard = _fn(user32, "EmptyClipboard", W.BOOL)
GetClipboardData = _fn(user32, "GetClipboardData", W.HANDLE, W.UINT)
SetClipboardData = _fn(user32, "SetClipboardData", W.HANDLE, W.UINT, W.HANDLE)
IsClipboardFormatAvailable = _fn(user32, "IsClipboardFormatAvailable", W.BOOL, W.UINT)
RegisterClipboardFormatW = _fn(user32, "RegisterClipboardFormatW", W.UINT, W.LPCWSTR)
AddClipboardFormatListener = _fn(user32, "AddClipboardFormatListener", W.BOOL, W.HWND)
RemoveClipboardFormatListener = _fn(user32, "RemoveClipboardFormatListener", W.BOOL, W.HWND)

GlobalAlloc = _fn(kernel32, "GlobalAlloc", HGLOBAL, W.UINT, ctypes.c_size_t)
GlobalLock = _fn(kernel32, "GlobalLock", ctypes.c_void_p, HGLOBAL)
GlobalUnlock = _fn(kernel32, "GlobalUnlock", W.BOOL, HGLOBAL)
GlobalFree = _fn(kernel32, "GlobalFree", HGLOBAL, HGLOBAL)
GlobalSize = _fn(kernel32, "GlobalSize", ctypes.c_size_t, HGLOBAL)

# ── вікна та повідомлення ──
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", W.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", W.HINSTANCE),
        ("hIcon", W.HICON),
        ("hCursor", W.HANDLE),
        ("hbrBackground", W.HBRUSH),
        ("lpszMenuName", W.LPCWSTR),
        ("lpszClassName", W.LPCWSTR),
    ]


DefWindowProcW = _fn(user32, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
RegisterClassW = _fn(user32, "RegisterClassW", W.ATOM, ctypes.POINTER(WNDCLASSW))
CreateWindowExW = _fn(user32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                      W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
DestroyWindow = _fn(user32, "DestroyWindow", W.BOOL, W.HWND)
FindWindowExW = _fn(user32, "FindWindowExW", W.HWND, W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR)
GetMessageW = _fn(user32, "GetMessageW", W.BOOL, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
TranslateMessage = _fn(user32, "TranslateMessage", W.BOOL, ctypes.POINTER(W.MSG))
DispatchMessageW = _fn(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(W.MSG))
PostMessageW = _fn(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
PostThreadMessageW = _fn(user32, "PostThreadMessageW", W.BOOL, W.DWORD, W.UINT, W.WPARAM, W.LPARAM)
GetModuleHandleW = _fn(kernel32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
GetCurrentThreadId = _fn(kernel32, "GetCurrentThreadId", W.DWORD)

# ── гарячі клавіші, фокус, введення ──
RegisterHotKey = _fn(user32, "RegisterHotKey", W.BOOL, W.HWND, ctypes.c_int, W.UINT, W.UINT)
UnregisterHotKey = _fn(user32, "UnregisterHotKey", W.BOOL, W.HWND, ctypes.c_int)
GetForegroundWindow = _fn(user32, "GetForegroundWindow", W.HWND)
SetForegroundWindow = _fn(user32, "SetForegroundWindow", W.BOOL, W.HWND)
BringWindowToTop = _fn(user32, "BringWindowToTop", W.BOOL, W.HWND)
IsIconic = _fn(user32, "IsIconic", W.BOOL, W.HWND)
IsWindow = _fn(user32, "IsWindow", W.BOOL, W.HWND)
ShowWindow = _fn(user32, "ShowWindow", W.BOOL, W.HWND, ctypes.c_int)
GetWindowThreadProcessId = _fn(user32, "GetWindowThreadProcessId", W.DWORD, W.HWND, W.LPDWORD)
AttachThreadInput = _fn(user32, "AttachThreadInput", W.BOOL, W.DWORD, W.DWORD, W.BOOL)
SendInput = _fn(user32, "SendInput", W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_int)

# ── процес ──
CreateMutexW = _fn(kernel32, "CreateMutexW", W.HANDLE, W.LPVOID, W.BOOL, W.LPCWSTR)

HWND_MESSAGE = W.HWND(-3)
WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
WM_CLIPBOARDUPDATE = 0x031D
WM_APP = 0x8000
WM_APP_ACTIVATE = WM_APP + 1      # друга копія програми просить показати історію
ERROR_ALREADY_EXISTS = 183

WATCHER_CLASS = "MariClipWatcherWnd"


def last_error() -> int:
    return ctypes.get_last_error()
