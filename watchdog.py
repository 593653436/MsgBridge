# -*- coding: utf-8 -*-
"""
MsgBridgeWatcher — 监听 Foxmail 的附件落地目录，把 .msg 自动转成 eml 并调起 Foxmail。

生命周期（方案 A）：
    Foxmail 在跑 → 每 0.4s 扫一次 Temp-*\\Attach；发现新 .msg 就转换并打开
    Foxmail 退出 → 停止扫描，每 2s 只看一眼进程表
    无托盘、无窗口。

日志：%LOCALAPPDATA%\\MsgBridge\\watch.jsonl
"""
import os
import sys
import json
import time
import ctypes
import glob
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import msgbridge as MB

BASE = MB.BASE
CACHE = MB.CACHE
LOG = os.path.join(BASE, 'watch.jsonl')
LEDGER = os.path.join(BASE, 'opened.json')
CLOSE_FOLDER = True          # 关掉 Foxmail 弹出那一下的 Attach 文件夹
QUIET_WHEN_IDLE = 2.0        # Foxmail 不在时的检查间隔
SCAN_INTERVAL = 0.4          # Foxmail 在跑时的扫描间隔
START_TS = time.time()       # 监听器启动时刻：比它更早的文件一律视为存量，不碰
MAX_OPENS_PER_10S = 3        # 防连点/防暴走的速率闸

_k32 = ctypes.windll.kernel32
_u32 = ctypes.windll.user32
_CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def log(**kw):
    kw['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(kw, ensure_ascii=False) + '\n')
    except Exception:
        pass


class _PE32(ctypes.Structure):
    _fields_ = [('dwSize', ctypes.c_ulong), ('cntUsage', ctypes.c_ulong),
                ('th32ProcessID', ctypes.c_ulong), ('th32DefaultHeapID', ctypes.c_void_p),
                ('th32ModuleID', ctypes.c_ulong), ('cntThreads', ctypes.c_ulong),
                ('th32ParentProcessID', ctypes.c_ulong), ('pcPriClassBase', ctypes.c_long),
                ('dwFlags', ctypes.c_ulong), ('szExeFile', ctypes.c_wchar * 260)]


def fox_pids():
    out = set()
    snap = _k32.CreateToolhelp32Snapshot(2, 0)   # TH32CS_SNAPPROCESS
    if snap in (0, -1):
        return out
    e = _PE32()
    e.dwSize = ctypes.sizeof(_PE32)
    try:
        if _k32.Process32FirstW(snap, ctypes.byref(e)):
            while True:
                if e.szExeFile.lower() == 'foxmail.exe':
                    out.add(e.th32ProcessID)
                if not _k32.Process32NextW(snap, ctypes.byref(e)):
                    break
    finally:
        _k32.CloseHandle(snap)
    return out


def attach_dirs():
    root = os.path.join(os.environ.get('APPDATA', ''), 'Foxmail7')
    return sorted(glob.glob(os.path.join(root, 'Temp-*', 'Attach')))


# ---------- 已打开台账：避免监听器和双击关联重复开同一封 ----------
def _ledger_load():
    try:
        with open(LEDGER, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _ledger_mark(path):
    d = _ledger_load()
    now = time.time()
    d = {k: v for k, v in d.items() if now - v < 120}
    d[os.path.normcase(path)] = now
    try:
        with open(LEDGER, 'w', encoding='utf-8') as f:
            json.dump(d, f)
    except Exception:
        pass


def _recently_opened(path, window=15.0):
    d = _ledger_load()
    t = d.get(os.path.normcase(path))
    return bool(t) and (time.time() - t) < window


def _explorer_attach_windows():
    """找出正在显示 Attach 目录的资源管理器窗口。"""
    hits = []

    def _cb(h, l):
        if not _u32.IsWindowVisible(h):
            return True
        n = _u32.GetWindowTextLengthW(h)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _u32.GetWindowTextW(h, buf, n + 1)
        title = buf.value
        if title.lower() not in ('attach',):
            return True
        pid = ctypes.c_ulong()
        _u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if MB._exe_of(pid.value).lower().endswith('explorer.exe'):
            hits.append(int(h))
        return True

    _u32.EnumWindows(_CB(_cb), 0)
    return hits


def close_folder_window(seconds=4.0):
    """Foxmail 会顺手弹出 Attach 文件夹；持续扫到就关，直到超时。

    必须在转换开始前就并行跑：Foxmail 弹文件夹和我们的转换是同时发生的，
    等转换完再关，用户就会看到「邮件出来了，文件夹还挂着」。
    """
    if not CLOSE_FOLDER:
        return 0
    closed = 0
    end = time.time() + seconds
    seen = set()
    while time.time() < end:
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
        time.sleep(0.15)
    return closed


_closer_lock = threading.Lock()


def kick_closer(seconds=4.5):
    """起一个后台线程去关附件文件夹（同一时刻只保留一个）。"""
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


_recent_opens = []


def _rate_ok():
    now = time.time()
    global _recent_opens
    _recent_opens = [t for t in _recent_opens if now - t < 10]
    if len(_recent_opens) >= MAX_OPENS_PER_10S:
        return False
    _recent_opens.append(now)
    return True


def handle(path):
    t0 = time.time()
    if not _rate_ok():
        log(event='rate_limited', path=path)
        return
    if MB.ledger_recent(path):
        log(event='skip_dup', path=path)
        return
    MB.ledger_mark(path)
    kick_closer(4.5)
    try:
        eml, cached = MB.convert(path)
    except Exception as e:
        log(event='convert_fail', path=path, err=str(e)[:200])
        return
    fox = MB.find_foxmail()
    if not fox:
        log(event='no_foxmail', path=path)
        return
    hwnd, tried, detect_ms, guard_ms = MB.open_in_foxmail(fox, eml)
    closed = -1   # 由后台线程负责，这里不再串行等待
    log(event='open', path=path, eml=os.path.basename(eml), cached=cached,
        attempts=tried, fronted=bool(hwnd), closed_folder=closed,
        detect_ms=detect_ms, ms=int((time.time() - t0) * 1000))


def main():
    log(event='start', pid=os.getpid())
    state = {}            # path -> [size, mtime, first_seen]
    last_fox = None
    while True:
        pids = fox_pids()
        running = bool(pids)
        if running != last_fox:
            log(event='foxmail', running=running, pids=len(pids))
            last_fox = running
        if not running:
            state.clear()
            time.sleep(QUIET_WHEN_IDLE)
            continue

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
                    # 存量文件（监听器启动前就在的）→ 直接标已处理，不打开
                    stale = st.st_mtime < START_TS - 2
                    state[p] = [st.st_size, st.st_mtime, time.time(), stale]
                    if stale:
                        continue
                    kick_closer(4.5)
                    continue
                if rec[3]:
                    continue
                if st.st_size != rec[0] or st.st_mtime != rec[1]:
                    state[p] = [st.st_size, st.st_mtime, time.time(), False]
                    continue
                if time.time() - rec[2] >= 0.3:   # 落盘稳定 0.3s 才动
                    rec[3] = True
                    handle(p)

        for p in list(state):
            if p not in live:
                state.pop(p, None)

        time.sleep(SCAN_INTERVAL)


if __name__ == '__main__':
    main()
