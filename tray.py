# -*- coding: utf-8 -*-
"""托盘图标 + 后台监听 + 单实例 WM_COPYDATA IPC 守护进程。

右键菜单：打开 Foxmail / 打开日志目录 / 关于 / 退出
- 主线程：托盘与隐藏窗口 MsgBridgeTrayWnd 消息循环（接收 MsgBridgeOpen.exe 的 WM_COPYDATA）。
- 后台线程 1：预热 msgbridge / msg2eml2 / fastmsg / olefile / Foxmail 路径缓存。
- 后台线程 2：事件驱动 watchdog（监听 Foxmail Attach 目录）。
- 每次双击 .msg 经原生 31KB 启动器转发到这里：零冷启动、零重导入、直接继承前台权限。
"""
import os
import sys
import time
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
WM_COPYDATA = 0x004A
WM_RBUTTONUP, WM_LBUTTONDBLCLK = 0x0205, 0x0203
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x0010, 0x0040
IDI_APPLICATION = 32512
CS_HREDRAW, CS_VREDRAW = 0x2, 0x1
WS_POPUP = 0x80000000
ERROR_ALREADY_EXISTS = 183

COPYDATA_PING = 0x4D534730       # "MSG0"
COPYDATA_OPEN_MSG = 0x4D534731   # "MSG1"
TRAY_WND_CLASS = 'MsgBridgeTrayWnd'
SINGLE_INSTANCE_MUTEX = 'Local\\MsgBridgeWatcher_v1'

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


class COPYDATASTRUCT(ctypes.Structure):
    _fields_ = [('dwData', ctypes.c_size_t),
                ('cbData', w.DWORD),
                ('lpData', ctypes.c_void_p)]


# ---- 原型声明：x64 下必须完整声明，防句柄截断 ----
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
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
kernel32.CreateMutexW.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.CloseHandle.restype = w.BOOL
shell32.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = w.BOOL


def _base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _load_icon():
    base = _base_dir()
    for name in ('foxmail.ico', 'app.ico'):
        ico = os.path.join(base, name)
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


def _version():
    try:
        import msgbridge as MB
        return MB.VERSION
    except Exception:
        return '1.2.0'


def _handle_ipc_open(path, recv_ts):
    """在独立工作线程里处理经 WM_COPYDATA 发来的 .msg 打开请求。"""
    try:
        import msgbridge as MB
        MB.open_path(path, via='ipc', recv_ts=recv_ts)
    except Exception as e:
        import traceback
        try:
            log_dir = os.path.join(os.environ.get('LOCALAPPDATA', ''), 'MsgBridge')
            os.makedirs(log_dir, exist_ok=True)
            with open(os.path.join(log_dir, 'tray.err'), 'a', encoding='utf-8') as f:
                f.write('[ipc] %s: %s\n%s\n' % (path, e, traceback.format_exc()))
        except Exception:
            pass


def _warmup():
    """后台预热核心解析模块、邮件头解析器与 Foxmail 路径，消除首次双击冷导入延迟。"""
    try:
        import email.parser  # noqa: F401
        import msgbridge as MB
        MB.find_foxmail()
        import msg2eml2  # noqa: F401
        MB._load_cache_index()
    except Exception:
        pass


class Tray(object):
    def __init__(self, mutex_handle=None):
        self.hwnd = None
        self.hicon = None
        self._proc = None
        self._nid = None
        self._mutex = mutex_handle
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
                'MsgBridge %s\n\n'
                '双击 .msg 文件或邮件里的 .msg 附件，\n'
                '会转成标准邮件后用 Foxmail 打开。\n\n'
                '日志目录：%s' % (_version(), self.log_dir),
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
            if self._mutex:
                kernel32.CloseHandle(self._mutex)
                self._mutex = None
        except Exception:
            pass
        try:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
        os._exit(0)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_COPYDATA and lparam:
            try:
                cds = ctypes.cast(lparam, ctypes.POINTER(COPYDATASTRUCT)).contents
                if cds.dwData == COPYDATA_PING:
                    return 1
                if cds.dwData == COPYDATA_OPEN_MSG and cds.lpData and cds.cbData >= 2:
                    path = ctypes.wstring_at(cds.lpData, cds.cbData // 2).rstrip('\x00').strip()
                    if path:
                        recv_ts = time.time()
                        threading.Thread(
                            target=_handle_ipc_open,
                            args=(path, recv_ts),
                            daemon=True,
                        ).start()
                        return 1
            except Exception:
                return 0
            return 0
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
        wc.lpszClassName = TRAY_WND_CLASS
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:
                raise OSError('RegisterClass 失败 %d' % err)
        self.hwnd = user32.CreateWindowExW(0, TRAY_WND_CLASS, 'MsgBridge',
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
    # 单实例锁：重复启动 --watch 直接退出，不重复挂托盘图标
    mutex = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
    if mutex and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(mutex)
        return

    def worker():
        try:
            import watchdog
            watchdog.main()
        except Exception as e:
            import traceback
            try:
                log_dir = os.path.join(os.environ.get('LOCALAPPDATA', ''), 'MsgBridge')
                os.makedirs(log_dir, exist_ok=True)
                with open(os.path.join(log_dir, 'tray.err'), 'a', encoding='utf-8') as f:
                    f.write(str(e) + '\n' + traceback.format_exc() + '\n')
            except Exception:
                pass

    os.makedirs(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'MsgBridge'), exist_ok=True)
    tray = Tray(mutex_handle=mutex).create()
    # 先把托盘窗口创建出来，使 MsgBridgeOpen.exe 能第一时间 FindWindowW 命中，
    # 再在后台并行预热解析器与启动 Attach 目录事件监听
    threading.Thread(target=_warmup, daemon=True).start()
    threading.Thread(target=worker, daemon=True).start()
    tray.run()


if __name__ == '__main__':
    main()
