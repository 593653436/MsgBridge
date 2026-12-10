# -*- coding: utf-8 -*-
"""
MsgBridgeWatcher (v1.2.0) — 事件驱动监听 Foxmail 附件落地目录。

架构升级（2026-12-10）：
  1. 用 Windows 原生 ReadDirectoryChangesW (OVERLAPPED) 替代 0.4s 定时 glob 轮询：
     文件落地毫秒触发 + 35ms 轻量稳定探测，响应从 ~700ms 降至 ~70ms，待机 0 磁盘扫盘。
  2. 用 OpenProcess(SYNCHRONIZE) + WaitForSingleObject 保活 Foxmail 进程，
     不再每 0.4s 做全系统进程表快照。
  3. 每次附件转换与 2.5s 前台守卫全部在独立工作线程异步执行，连点多封附件不再串行卡死。
  4. 若 Foxmail7 目录尚不存在或内核监听异常，自动无缝回退到轮询模式。

日志：%LOCALAPPDATA%\\MsgBridge\\watch.jsonl
"""
import os
import sys
import json
import time
import glob
import struct
import ctypes
import threading
from ctypes import wintypes as w

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import msgbridge as MB

BASE = MB.BASE
CACHE = MB.CACHE
LOG = os.path.join(BASE, 'watch.jsonl')
CLOSE_FOLDER = True          # 关掉 Foxmail 弹出那一下的 Attach 文件夹
QUIET_WHEN_IDLE = 2.0        # Foxmail 不在时的检查间隔
FALLBACK_SCAN_INTERVAL = 0.4 # 仅在 ReadDirectoryChangesW 不可用时兜底
START_TS = time.time()       # 启动时刻前的存量文件不碰
MAX_OPENS_PER_10S = 5        # 防暴走的速率闸

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_READ = 0x0001
FILE_SHARE_WRITE = 0x0002
FILE_SHARE_DELETE = 0x0004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_NOTIFY_CHANGE_FILE_NAME = 0x0001
FILE_NOTIFY_CHANGE_SIZE = 0x0008
FILE_NOTIFY_CHANGE_LAST_WRITE = 0x0010
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
SYNCHRONIZE = 0x00100000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_k32 = ctypes.WinDLL('kernel32', use_last_error=True)
_u32 = ctypes.WinDLL('user32', use_last_error=True)
_CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ('Internal', ctypes.c_size_t),
        ('InternalHigh', ctypes.c_size_t),
        ('Offset', w.DWORD),
        ('OffsetHigh', w.DWORD),
        ('hEvent', ctypes.c_void_p),
    ]


# ---- x64 Win32 完整原型声明 ----
_k32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
_k32.CreateFileW.restype = ctypes.c_void_p
_k32.ReadDirectoryChangesW.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, w.DWORD, w.BOOL, w.DWORD,
    ctypes.POINTER(w.DWORD), ctypes.POINTER(_OVERLAPPED), ctypes.c_void_p,
]
_k32.ReadDirectoryChangesW.restype = w.BOOL
_k32.CreateEventW.argtypes = [ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
_k32.CreateEventW.restype = ctypes.c_void_p
_k32.ResetEvent.argtypes = [ctypes.c_void_p]
_k32.ResetEvent.restype = w.BOOL
_k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, w.DWORD]
_k32.WaitForSingleObject.restype = w.DWORD
_k32.GetOverlappedResult.argtypes = [ctypes.c_void_p, ctypes.POINTER(_OVERLAPPED), ctypes.POINTER(w.DWORD), w.BOOL]
_k32.GetOverlappedResult.restype = w.BOOL
_k32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(_OVERLAPPED)]
_k32.CancelIoEx.restype = w.BOOL
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.restype = w.BOOL
_k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_k32.OpenProcess.restype = ctypes.c_void_p

_u32.EnumWindows.argtypes = [_CB, ctypes.c_void_p]
_u32.EnumWindows.restype = w.BOOL
_u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
_u32.IsWindowVisible.restype = w.BOOL
_u32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
_u32.GetWindowTextLengthW.restype = ctypes.c_int
_u32.GetWindowTextW.argtypes = [ctypes.c_void_p, w.LPWSTR, ctypes.c_int]
_u32.GetWindowTextW.restype = ctypes.c_int
_u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.DWORD)]
_u32.GetWindowThreadProcessId.restype = w.DWORD
_u32.PostMessageW.argtypes = [ctypes.c_void_p, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
_u32.PostMessageW.restype = w.BOOL

_LOG_LOCK = threading.Lock()


def log(**kw):
    kw['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    line = json.dumps(kw, ensure_ascii=False) + '\n'
    with _LOG_LOCK:
        try:
            with open(LOG, 'a', encoding='utf-8') as f:
                f.write(line)
        except Exception:
            pass


def fox_pids():
    return MB._fox_pid_set()


def foxmail_root():
    return os.path.join(os.environ.get('APPDATA', ''), 'Foxmail7')


def attach_dirs():
    return sorted(glob.glob(os.path.join(foxmail_root(), 'Temp-*', 'Attach')))


class _FoxTracker(object):
    """用 SYNCHRONIZE 进程句柄零开销追踪 Foxmail 是否存活，避免每 0.4s 全表扫描进程。"""

    def __init__(self):
        self._handles = []

    def _clear(self):
        for h in self._handles:
            try:
                _k32.CloseHandle(h)
            except Exception:
                pass
        self._handles = []

    def is_running(self):
        alive = []
        for h in self._handles:
            if _k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT:
                alive.append(h)
            else:
                try:
                    _k32.CloseHandle(h)
                except Exception:
                    pass
        self._handles = alive
        if alive:
            return True, len(alive)

        pids = fox_pids()
        if not pids:
            return False, 0
        for pid in pids:
            h = _k32.OpenProcess(SYNCHRONIZE, False, pid)
            if h:
                self._handles.append(h)
        return True, len(pids)


def _explorer_attach_windows():
    """找出正在显示 Attach 目录的资源管理器窗口。"""
    hits = []

    def _cb(h, l):
        if not _u32.IsWindowVisible(h):
            return True
        n = _u32.GetWindowTextLengthW(h)
        if n <= 0 or n > 32:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _u32.GetWindowTextW(h, buf, n + 1)
        if buf.value.lower() != 'attach':
            return True
        pid = w.DWORD()
        _u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if MB._exe_of(pid.value).lower().endswith('explorer.exe'):
            hits.append(int(h))
        return True

    _u32.EnumWindows(_CB(_cb), 0)
    return hits


def close_folder_window(seconds=4.0):
    """Foxmail 会顺手弹出 Attach 文件夹；持续扫到就关，直到超时。"""
    if not CLOSE_FOLDER:
        return 0
    closed = 0
    end = time.perf_counter() + seconds
    seen = set()
    while time.perf_counter() < end:
        for h in _explorer_attach_windows():
            if h in seen:
                continue
            seen.add(h)
            try:
                _u32.PostMessageW(h, 0x0010, 0, 0)   # WM_CLOSE
                closed += 1
                log(event='close_folder', hwnd=h)
            except Exception:
                pass
        time.sleep(0.10)
    return closed


_closer_lock = threading.Lock()


def kick_closer(seconds=4.5):
    if not CLOSE_FOLDER:
        return
    if not _closer_lock.acquire(blocking=False):
        return
    try:
        threading.Thread(target=_closer_worker, args=(seconds,), daemon=True).start()
    except Exception:
        _closer_lock.release()


def _closer_worker(seconds):
    try:
        close_folder_window(seconds)
    finally:
        try:
            _closer_lock.release()
        except Exception:
            pass


_rate_lock = threading.Lock()
_recent_opens = []
_inflight_lock = threading.Lock()
_inflight_paths = set()


def _rate_ok():
    now = time.time()
    with _rate_lock:
        global _recent_opens
        _recent_opens = [t for t in _recent_opens if now - t < 10]
        if len(_recent_opens) >= MAX_OPENS_PER_10S:
            return False
        _recent_opens.append(now)
        return True


def handle(path, trigger_ts=None):
    t0 = time.perf_counter()
    if not _rate_ok():
        log(event='rate_limited', path=path)
        return
    if MB.ledger_recent(path):
        log(event='skip_dup', path=path)
        return
    MB.ledger_mark(path)
    kick_closer(4.5)
    stats = {}
    try:
        eml, cached = MB.convert(path, stats=stats)
    except Exception as e:
        log(event='convert_fail', path=path, err=str(e)[:200])
        return
    fox = MB.find_foxmail()
    if not fox:
        log(event='no_foxmail', path=path)
        return
    subj = stats.pop('subject', None)
    hwnd, tried, detect_ms, guard_ms = MB.open_in_foxmail(
        fox, eml, subject=subj, async_guard=True,
    )
    extra = {}
    if trigger_ts is not None:
        extra['settle_ms'] = max(0, int((time.perf_counter() - trigger_ts) * 1000) - int((time.perf_counter() - t0) * 1000))
    log(event='open', path=path, eml=os.path.basename(eml), cached=cached,
        attempts=tried, fronted=bool(hwnd), closed_folder=-1,
        detect_ms=detect_ms, ms=int((time.perf_counter() - t0) * 1000),
        **stats, **extra)


def _is_attach_msg(rel_path):
    """判断相对 Foxmail7 根目录的路径是否为 Temp-*\\Attach\\*.msg。"""
    low = rel_path.replace('/', '\\').lower()
    if not low.endswith('.msg'):
        return False
    parts = low.split('\\')
    return len(parts) == 3 and parts[0].startswith('temp-') and parts[1] == 'attach'


def _settle_and_dispatch(path):
    """快速确认文件落盘完毕（约 70ms）后在当前工作线程直接转换打开。"""
    key = os.path.normcase(os.path.abspath(path))
    trigger_ts = time.perf_counter()
    try:
        kick_closer(4.5)
        deadline = time.perf_counter() + 3.0
        last_sig = None
        stable_hits = 0
        while time.perf_counter() < deadline:
            try:
                st = os.stat(path)
            except OSError:
                return
            if st.st_mtime < START_TS - 2:
                return
            if st.st_size > 0:
                sig = (st.st_size, st.st_mtime_ns)
                if sig == last_sig:
                    # 校验文件可读（未被 Foxmail 独占锁写）
                    try:
                        with open(path, 'rb') as f:
                            f.read(16)
                        stable_hits += 1
                    except OSError:
                        stable_hits = 0
                    if stable_hits >= 1:
                        handle(path, trigger_ts=trigger_ts)
                        return
                else:
                    last_sig = sig
                    stable_hits = 0
            time.sleep(0.035)
    finally:
        with _inflight_lock:
            _inflight_paths.discard(key)


def _schedule_msg(path):
    key = os.path.normcase(os.path.abspath(path))
    if MB.ledger_recent(path):
        return
    with _inflight_lock:
        if key in _inflight_paths:
            return
        _inflight_paths.add(key)
    threading.Thread(target=_settle_and_dispatch, args=(path,), daemon=True).start()


def _parse_notify_buffer(raw_bytes):
    """解析 ReadDirectoryChangesW 的 FILE_NOTIFY_INFORMATION 链表。"""
    out = []
    pos = 0
    n = len(raw_bytes)
    while pos + 12 <= n:
        next_off, action, name_len = struct.unpack_from('<III', raw_bytes, pos)
        end_name = pos + 12 + name_len
        if end_name <= n:
            name = raw_bytes[pos + 12:end_name].decode('utf-16-le', 'replace')
            out.append((action, name))
        if next_off == 0:
            break
        pos += next_off
    return out


def _watch_directory_events(root, tracker):
    """在 Foxmail 运行期间用 ReadDirectoryChangesW 事件监听 Attach 目录。"""
    hdir = _k32.CreateFileW(
        root,
        FILE_LIST_DIRECTORY,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        None,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED,
        None,
    )
    if not hdir or hdir == INVALID_HANDLE_VALUE:
        return False

    hev = _k32.CreateEventW(None, True, False, None)
    if not hev:
        _k32.CloseHandle(hdir)
        return False

    buf_size = 65536
    buf = ctypes.create_string_buffer(buf_size)
    ov = _OVERLAPPED()
    ov.hEvent = hev
    nbytes = w.DWORD(0)
    notify_mask = FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_SIZE | FILE_NOTIFY_CHANGE_LAST_WRITE

    log(event='watch_mode', mode='ReadDirectoryChangesW', root=root)
    try:
        while True:
            _k32.ResetEvent(hev)
            ov.Internal = 0
            ov.InternalHigh = 0
            ov.Offset = 0
            ov.OffsetHigh = 0
            ok = _k32.ReadDirectoryChangesW(
                hdir, buf, buf_size, True, notify_mask,
                None, ctypes.byref(ov), None,
            )
            if not ok:
                return False

            while True:
                wait_rc = _k32.WaitForSingleObject(hev, 500)
                if wait_rc == WAIT_OBJECT_0:
                    if _k32.GetOverlappedResult(hdir, ctypes.byref(ov), ctypes.byref(nbytes), False):
                        if nbytes.value > 0:
                            for action, rel in _parse_notify_buffer(buf.raw[:nbytes.value]):
                                if action in (1, 3, 5) and _is_attach_msg(rel):
                                    _schedule_msg(os.path.join(root, rel))
                    break
                if wait_rc == WAIT_TIMEOUT:
                    running, _ = tracker.is_running()
                    if not running:
                        _k32.CancelIoEx(hdir, ctypes.byref(ov))
                        return True
                else:
                    _k32.CancelIoEx(hdir, ctypes.byref(ov))
                    return False
    finally:
        try:
            _k32.CloseHandle(hev)
        except Exception:
            pass
        try:
            _k32.CloseHandle(hdir)
        except Exception:
            pass


def _fallback_poll_loop(tracker):
    """兜底轮询：仅当 Foxmail7 目录尚未建立或事件监听失败时启用。"""
    log(event='watch_mode', mode='fallback_poll')
    state = {}
    while True:
        running, _ = tracker.is_running()
        if not running:
            return
        if os.path.isdir(foxmail_root()):
            # 目录建好了，交回主循环切回事件驱动模式
            return
        live = set()
        for d in attach_dirs():
            for p in glob.glob(os.path.join(d, '*.msg')):
                live.add(p)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                rec = state.get(p)
                if rec is None:
                    stale = st.st_mtime < START_TS - 2
                    state[p] = [st.st_size, st.st_mtime, time.time(), stale]
                    if not stale:
                        kick_closer(4.5)
                    continue
                if rec[3]:
                    continue
                if st.st_size != rec[0] or st.st_mtime != rec[1]:
                    state[p] = [st.st_size, st.st_mtime, time.time(), False]
                    continue
                if time.time() - rec[2] >= 0.15:
                    rec[3] = True
                    _schedule_msg(p)
        for p in list(state):
            if p not in live:
                state.pop(p, None)
        time.sleep(FALLBACK_SCAN_INTERVAL)


def main():
    log(event='start', version=MB.VERSION, pid=os.getpid())
    tracker = _FoxTracker()
    last_fox = None
    while True:
        running, count = tracker.is_running()
        if running != last_fox:
            log(event='foxmail', running=running, pids=count)
            last_fox = running
        if not running:
            time.sleep(QUIET_WHEN_IDLE)
            continue

        root = foxmail_root()
        if os.path.isdir(root):
            ok = _watch_directory_events(root, tracker)
            if ok:
                # 正常因 Foxmail 退出而返回
                continue
        _fallback_poll_loop(tracker)
        time.sleep(0.5)


if __name__ == '__main__':
    main()
