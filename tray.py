# -*- coding: utf-8 -*-
"""托盘图标 + 后台监听。

右键菜单：打开 Foxmail / 打开日志目录 / 关于 / 退出
监听逻辑跑在后台线程；托盘消息循环在主线程。

注意：ctypes 不声明 restype 时一律按 32 位 int 处理，x64 上句柄会被截断，
表现为「点出来一个空白菜单、点不动」。所有涉及 HWND/HMENU 的函数都必须
显式声明 argtypes/restype。
"""
import os
import sys
import ctypes
import threading
from ctypes import wintypes as w

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
shell32 = ctypes.WinDLL('shell32', use_last_error=True)

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_NULL = 0x0000
WM_COMMAND = 0x0111
WM_CLOSE, WM_DESTROY = 0x0010, 0x0002
WM_RBUTTONUP, WM_LBUTTONDBLCLK = 0x0205, 0x0203
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x0010, 0x0040
IDI_APPLICATION = 32512
CS_HREDRAW, CS_VREDRAW = 0x2, 0x1
WS_POPUP = 0x80000000

CMD_OPEN_FOX, CMD_OPEN_LOG, CMD_ABOUT, CMD_EXIT = 1, 2, 3, 4

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [('Data1', w.DWORD), ('Data2', w.WORD), ('Data3', w.WORD),
                ('Data4', ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [('cbSize', w.DWORD), ('hWnd', w.HWND), ('uID', w.UINT),
                ('uFlags', w.UINT), ('uCallbackMessage', w.UINT),
                ('hIcon', w.HANDLE), ('szTip', w.WCHAR * 128),
                ('dwState', w.DWORD), ('dwStateMask', w.DWORD),
                ('szInfo', w.WCHAR * 256), ('uVersion', w.UINT),
                ('szInfoTitle', w.WCHAR * 64), ('dwInfoFlags', w.DWORD),
                ('guidItem', GUID), ('hBalloonIcon', w.HANDLE)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [('style', w.UINT), ('lpfnWndProc', WNDPROC),
                ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int),
                ('hInstance', w.HINSTANCE), ('hIcon', w.HANDLE),
                ('hCursor', w.HANDLE), ('hbrBackground', w.HBRUSH),
                ('lpszMenuName', w.LPCWSTR), ('lpszClassName', w.LPCWSTR)]


class MSG(ctypes.Structure):
    _fields_ = [('hwnd', w.HWND), ('message', w.UINT), ('wParam', w.WPARAM),
                ('lParam', w.LPARAM), ('time', w.DWORD), ('pt', w.POINT)]


# ---- 原型声明：一个都不能省 ----
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = w.ATOM
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = w.HWND
user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreatePopupMenu.restype = w.HMENU
user32.AppendMenuW.argtypes = [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]
user32.AppendMenuW.restype = w.BOOL
user32.GetMenuItemCount.argtypes = [w.HMENU]
user32.GetMenuItemCount.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, w.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_uint
user32.DestroyMenu.argtypes = [w.HMENU]
user32.DestroyMenu.restype = w.BOOL
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.SetForegroundWindow.restype = w.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
user32.GetCursorPos.restype = w.BOOL
user32.MessageBoxW.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT,
                              ctypes.c_int, ctypes.c_int, w.UINT]
user32.LoadImageW.restype = w.HANDLE
user32.LoadIconW.argtypes = [w.HINSTANCE, w.LPCWSTR]
user32.LoadIconW.restype = w.HANDLE
user32.DestroyWindow.argtypes = [w.HWND]
user32.DestroyWindow.restype = w.BOOL
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.PostMessageW.restype = w.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), w.HWND, w.UINT, w.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t
kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
kernel32.GetModuleHandleW.restype = w.HINSTANCE
shell32.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = w.BOOL


def _base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _load_icon():
    ico = os.path.join(_base_dir(), 'foxmail.ico')
    if os.path.isfile(ico):
        h = user32.LoadImageW(None, ico, IMAGE_ICON, 0, 0,
                              LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if h:
            return h
    return user32.LoadIconW(None, w.LPCWSTR(IDI_APPLICATION))


def build_menu():
    """单独抽出来，方便验证菜单项数量。"""
    h = user32.CreatePopupMenu()
    user32.AppendMenuW(h, MF_STRING, CMD_OPEN_FOX, '打开 Foxmail')
    user32.AppendMenuW(h, MF_STRING, CMD_OPEN_LOG, '打开日志目录')
    user32.AppendMenuW(h, MF_SEPARATOR, 0, None)
    user32.AppendMenuW(h, MF_STRING, CMD_ABOUT, '关于 MsgBridge')
    user32.AppendMenuW(h, MF_STRING, CMD_EXIT, '退出')
    return h


class Tray(object):
    def __init__(self):
        self.hwnd = None
        self.hicon = None
        self._proc = None
        self._nid = None
        self.log_dir = os.path.join(os.environ.get('LOCALAPPDATA', ''), 'MsgBridge')

    def _on_command(self, cmd):
        if cmd == CMD_OPEN_FOX:
            self.open_foxmail()
        elif cmd == CMD_OPEN_LOG:
            os.makedirs(self.log_dir, exist_ok=True)
            try:
                os.startfile(self.log_dir)
            except Exception:
                pass
        elif cmd == CMD_ABOUT:
            user32.MessageBoxW(
                None,
                'MsgBridge 1.0\n\n'
                '双击 .msg 文件或邮件里的 .msg 附件，\n'
                '会转成标准邮件后用 Foxmail 打开。\n\n'
                '日志目录：%s' % self.log_dir,
                '关于 MsgBridge', 0x40)
        elif cmd == CMD_EXIT:
            self.quit()

    def open_foxmail(self):
        try:
            import msgbridge as MB
            fox = MB.find_foxmail()
            if fox:
                os.startfile(fox)
            else:
                user32.MessageBoxW(None, '未检测到 Foxmail。', 'MsgBridge', 0x30)
        except Exception:
            pass

    def quit(self):
        try:
            if self._nid:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
        except Exception:
            pass
        try:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
        os._exit(0)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            ev = int(lparam) & 0xFFFF
            if ev == WM_RBUTTONUP:
                hmenu = build_menu()
                pt = w.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                cmd = user32.TrackPopupMenu(
                    hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                    pt.x, pt.y, 0, hwnd, None)
                user32.PostMessageW(hwnd, WM_NULL, 0, 0)
                user32.DestroyMenu(hmenu)
                if cmd:
                    self._on_command(int(cmd))
                return 0
            if ev == WM_LBUTTONDBLCLK:
                self.open_foxmail()
                return 0
        elif msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def create(self):
        hinst = kernel32.GetModuleHandleW(None)
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.style = CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = 'MsgBridgeTrayWnd'
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:
                raise OSError('RegisterClass 失败 %d' % err)
        self.hwnd = user32.CreateWindowExW(0, 'MsgBridgeTrayWnd', 'MsgBridge',
                                           WS_POPUP, 0, 0, 0, 0,
                                           None, None, hinst, None)
        if not self.hwnd:
            raise OSError('CreateWindow 失败 %d' % ctypes.get_last_error())

        self.hicon = _load_icon()
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = 'MsgBridge — 双击 .msg 用 Foxmail 打开'
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            raise OSError('托盘图标添加失败 %d' % ctypes.get_last_error())
        self._nid = nid
        return self

    def run(self):
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def main():
    def worker():
        try:
            import watchdog
            watchdog.main()
        except Exception as e:
            import traceback
            try:
                os.makedirs(os.path.join(os.environ['LOCALAPPDATA'], 'MsgBridge'), exist_ok=True)
                with open(os.path.join(os.environ['LOCALAPPDATA'], 'MsgBridge', 'tray.err'),
                          'a', encoding='utf-8') as f:
                    f.write(str(e) + '\n' + traceback.format_exc() + '\n')
            except Exception:
                pass

    os.makedirs(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'MsgBridge'), exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    Tray().create().run()


if __name__ == '__main__':
    main()
