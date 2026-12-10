# -*- coding: utf-8 -*-
"""
MsgBridge — .msg 打开拦截器（v1.2.0 极速版）

两条运行路径：
  1. 热常驻 IPC 路径（默认，最快）：双击 .msg → 原生 31KB MsgBridgeOpen.exe
     经 WM_COPYDATA 转发给后台常驻的 MsgBridge.exe --watch → 0ms 冷启动/冷导入。
  2. 独立一次性回退路径：后台托盘未运行时直接拉起 MsgBridge.exe "x.msg" 完成转换。

日志：%LOCALAPPDATA%\\MsgBridge\\log.jsonl
缓存：%LOCALAPPDATA%\\MsgBridge\\cache\\<sha1>.eml
"""
import os
import re
import sys
import json
import time
import hashlib
import ctypes
import traceback
import subprocess
import threading
import winreg
from ctypes import wintypes as w

VERSION = '1.2.0'

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

BASE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'MsgBridge')
CACHE = os.path.join(BASE, 'cache')
LOG = os.path.join(BASE, 'log.jsonl')
LEDGER = os.path.join(BASE, 'opened.json')
CACHE_INDEX_PATH = os.path.join(BASE, 'cache_index.json')
os.makedirs(CACHE, exist_ok=True)

_u32 = ctypes.windll.user32
_k32 = ctypes.windll.kernel32
_CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

# 显式声明 Win32 关键原型（x64 防句柄截断）
_k32.GetCurrentProcess.restype = ctypes.c_void_p
_k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_k32.OpenProcess.restype = ctypes.c_void_p
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.restype = w.BOOL
_k32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
_k32.QueryFullProcessImageNameW.restype = w.BOOL
_k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
_k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
_u32.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
_u32.FindWindowW.restype = ctypes.c_void_p
_u32.AllowSetForegroundWindow.argtypes = [w.DWORD]
_u32.AllowSetForegroundWindow.restype = w.BOOL
_u32.SendMessageTimeoutW.argtypes = [
    ctypes.c_void_p, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
    w.UINT, w.UINT, ctypes.POINTER(ctypes.c_size_t),
]
_u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

COPYDATA_OPEN_MSG = 0x4D534731
WM_COPYDATA = 0x004A
TRAY_WND_CLASS = 'MsgBridgeTrayWnd'


class _COPYDATASTRUCT(ctypes.Structure):
    _fields_ = [('dwData', ctypes.c_size_t),
                ('cbData', w.DWORD),
                ('lpData', ctypes.c_void_p)]


# ---------- 内存态台账与 L1 缓存索引 ----------
_LEDGER_LOCK = threading.Lock()
_LEDGER_MEM = {}
_CACHE_LOCK = threading.Lock()
_CACHE_INDEX = None       # normpath -> [size, mtime_ns, dst, subject]
_FOXMAIL_CACHE = None
_LOG_LOCK = threading.Lock()


def _save_json_atomic(path, obj):
    tmp = '%s.tmp.%d.%d' % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def ledger_mark(path):
    """记一笔「这个文件刚被打开过」，避免双击入口和监听器重复开同一封。"""
    key = os.path.normcase(os.path.abspath(path))
    now = time.time()
    with _LEDGER_LOCK:
        _LEDGER_MEM[key] = now
        stale = [k for k, v in _LEDGER_MEM.items() if now - v >= 120]
        for k in stale:
            _LEDGER_MEM.pop(k, None)
        snap = dict(_LEDGER_MEM)
    try:
        d = {}
        if os.path.isfile(LEDGER):
            with open(LEDGER, encoding='utf-8') as f:
                d = json.load(f)
        d = {k: v for k, v in d.items() if now - v < 120}
        d.update(snap)
        _save_json_atomic(LEDGER, d)
    except Exception:
        pass


def ledger_recent(path, window=15.0):
    key = os.path.normcase(os.path.abspath(path))
    now = time.time()
    with _LEDGER_LOCK:
        t = _LEDGER_MEM.get(key)
        if t and (now - t) < window:
            return True
    try:
        if not os.path.isfile(LEDGER):
            return False
        with open(LEDGER, encoding='utf-8') as f:
            d = json.load(f)
        t = d.get(key)
        if t and (now - t) < window:
            with _LEDGER_LOCK:
                _LEDGER_MEM[key] = t
            return True
        return False
    except Exception:
        return False


def _load_cache_index():
    global _CACHE_INDEX
    with _CACHE_LOCK:
        if _CACHE_INDEX is not None:
            return _CACHE_INDEX
        try:
            if os.path.isfile(CACHE_INDEX_PATH):
                with open(CACHE_INDEX_PATH, encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    _CACHE_INDEX = data
                    return _CACHE_INDEX
        except Exception:
            pass
        _CACHE_INDEX = {}
        return _CACHE_INDEX


def _update_cache_index(src, st, dst, subject):
    idx = _load_cache_index()
    key = os.path.normcase(os.path.abspath(src))
    with _CACHE_LOCK:
        idx[key] = [st.st_size, st.st_mtime_ns, dst, subject or '']
        if len(idx) > 2000:
            # 保留最近写入的后 1500 条索引（不删任何缓存文件）
            for k in list(idx.keys())[:-1500]:
                idx.pop(k, None)
        snap = dict(idx)
    _save_json_atomic(CACHE_INDEX_PATH, snap)


def log(**kw):
    kw['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    line = json.dumps(kw, ensure_ascii=False) + '\n'
    with _LOG_LOCK:
        try:
            with open(LOG, 'a', encoding='utf-8') as f:
                f.write(line)
        except Exception:
            pass


def say(text, title='MsgBridge', icon=0x40):
    try:
        _u32.MessageBoxW(0, text, title, icon)
    except Exception:
        pass


def _cmd_from_reg(root, path):
    try:
        with winreg.OpenKey(root, path) as k:
            val, _ = winreg.QueryValueEx(k, '')
            return val
    except OSError:
        return None


def find_foxmail(refresh=False):
    """三级回退并内存缓存 Foxmail.exe 路径，避免每次打开重复查注册表。"""
    global _FOXMAIL_CACHE
    if not refresh and _FOXMAIL_CACHE and os.path.isfile(_FOXMAIL_CACHE):
        return _FOXMAIL_CACHE
    cands = []
    for root, path in (
        (winreg.HKEY_CURRENT_USER, r'Software\Classes\Foxmail.eml\shell\open\command'),
        (winreg.HKEY_LOCAL_MACHINE, r'Software\Classes\Foxmail.eml\shell\open\command'),
        (winreg.HKEY_LOCAL_MACHINE, r'Software\Clients\Mail\Foxmail\shell\open\command'),
    ):
        v = _cmd_from_reg(root, path)
        if v:
            m = re.match(r'\s*"([^"]+)"', v)
            cands.append(m.group(1) if m else v.split()[0])
    for env in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA', 'SystemDrive'):
        base = os.environ.get(env)
        if not base:
            continue
        cands.append(os.path.join(base, 'Foxmail', 'Foxmail.exe'))
    cands += [r'C:\Foxmail\Foxmail.exe', r'D:\Foxmail\Foxmail.exe']
    for c in cands:
        if c and os.path.isfile(c):
            _FOXMAIL_CACHE = c
            return c
    return None


def _sha1(path, chunk=1 << 20):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def convert(src, use_cache=True, stats=None):
    """把 .msg 转成 .eml。

    两级缓存：
      - L1：内存/索引 (path, size, mtime_ns) → <0.2ms 命中，跳过全文件 SHA-1 与解析库导入
      - L2：SHA-1 内容哈希 → 移动/复制过的同一封邮件依然命中缓存
    容错：若目标缓存文件正被 Foxmail 占用导致 os.replace 报 WinError 5，直接改用新路径返回。
    """
    t0 = time.perf_counter()
    st = os.stat(src)

    # L1 路径+stat 快查
    if use_cache:
        idx = _load_cache_index()
        key = os.path.normcase(os.path.abspath(src))
        with _CACHE_LOCK:
            hit = idx.get(key)
        if hit and len(hit) >= 4 and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            dst_l1, subj_l1 = hit[2], hit[3]
            if os.path.isfile(dst_l1) and os.path.getsize(dst_l1) > 0:
                if stats is not None:
                    stats['hash_ms'] = 0
                    stats['cache_tier'] = 'L1'
                    if subj_l1:
                        stats['subject'] = subj_l1
                return dst_l1, True

    # L2 内容 SHA-1 查重
    digest = _sha1(src)
    t_hash = time.perf_counter()
    dst = os.path.join(CACHE, digest + '.eml')
    if use_cache and os.path.isfile(dst) and os.path.getsize(dst) > 0:
        subj = _eml_subject(dst)
        _update_cache_index(src, st, dst, subj)
        if stats is not None:
            stats['hash_ms'] = int((t_hash - t0) * 1000)
            stats['cache_tier'] = 'L2'
            stats['subject'] = subj
        return dst, True

    # 实际转换（主路径纯 olefile + fastrtf + 直出 MIME）
    import msg2eml2
    t_imp = time.perf_counter()
    if stats is not None:
        stats['hash_ms'] = int((t_hash - t0) * 1000)
        stats['import_ms'] = int((t_imp - t_hash) * 1000)

    t1 = time.perf_counter()
    tmp_dst = os.path.join(CACHE, '%s.%d.%d.tmp.eml' % (digest[:16], os.getpid(), threading.get_ident()))
    info = msg2eml2.build(src, dst_path=tmp_dst)
    final_dst = dst
    try:
        os.replace(info['eml'], dst)
    except PermissionError:
        # Foxmail 正占用旧缓存文件（WinError 5）：保留唯一文件名直接打开，不弹报错
        alt_dst = os.path.join(CACHE, '%s_%d.eml' % (digest[:16], int(time.time() * 1000) % 1000000))
        try:
            os.replace(info['eml'], alt_dst)
            final_dst = alt_dst
        except OSError:
            final_dst = info['eml']

    subj = info.get('subject') or ''
    if use_cache:
        _update_cache_index(src, st, final_dst, subj)

    if stats is not None:
        stats['build_ms'] = int((time.perf_counter() - t1) * 1000)
        stats['html_src'] = info.get('html_src')
        stats['atts'] = info.get('atts')
        stats['inline'] = info.get('inline')
        stats['skipped_atts'] = info.get('skipped_atts')
        stats['subject'] = subj
    return final_dst, False


def _process_age_ms():
    """进程从被创建（Explorer 拉起 exe）到现在过了多少毫秒。"""
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [('lo', ctypes.c_ulong), ('hi', ctypes.c_ulong)]
        _k32.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(FILETIME)] * 4
        _k32.GetProcessTimes.restype = ctypes.c_int
        c, e, k, u = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not _k32.GetProcessTimes(_k32.GetCurrentProcess(),
                                    ctypes.byref(c), ctypes.byref(e),
                                    ctypes.byref(k), ctypes.byref(u)):
            return None
        created = (c.hi << 32) | c.lo
        now = int(time.time() * 10_000_000) + 116444736000000000
        return int((now - created) // 10000)
    except Exception:
        return None


def selftest(src, report_path=None):
    """只做转换、不开 Foxmail，把各阶段耗时写进 BASE\\selftest.txt。"""
    stats = {}
    t0 = time.perf_counter()
    lines = ['MsgBridge %s selftest' % VERSION,
             'file : %s' % src,
             'size : %d bytes' % (os.path.getsize(src) if os.path.isfile(src) else -1),
             'proc_age_ms (exe启动→现在): %s' % _process_age_ms()]
    try:
        eml, cached = convert(src, use_cache=False, stats=stats)
        stats['cached'] = cached
        stats['eml_bytes'] = os.path.getsize(eml)
        from email import policy
        from email.parser import BytesParser
        with open(eml, 'rb') as f:
            m = BytesParser(policy=policy.default).parse(f)
        stats['subject'] = str(m.get('Subject') or '')[:60]
        stats['parts'] = len(list(m.walk()))
        stats['total_ms'] = int((time.perf_counter() - t0) * 1000)
    except Exception:
        stats['total_ms'] = int((time.perf_counter() - t0) * 1000)
        stats['error'] = traceback.format_exc()[-1200:]
    lines.append(json.dumps(stats, ensure_ascii=False, indent=2))
    text = '\n'.join(lines)
    rep = report_path or os.path.join(BASE, 'selftest.txt')
    try:
        with open(rep, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    except Exception:
        pass
    log(event='selftest', **stats)
    return text


# ---------- 进程与窗口前置 ----------
class _PE32(ctypes.Structure):
    _fields_ = [('dwSize', ctypes.c_ulong), ('cntUsage', ctypes.c_ulong),
                ('th32ProcessID', ctypes.c_ulong), ('th32DefaultHeapID', ctypes.c_void_p),
                ('th32ModuleID', ctypes.c_ulong), ('cntThreads', ctypes.c_ulong),
                ('th32ParentProcessID', ctypes.c_ulong), ('pcPriClassBase', ctypes.c_long),
                ('dwFlags', ctypes.c_ulong), ('szExeFile', ctypes.c_wchar * 260)]


def _fox_pid_set():
    out = set()
    snap = _k32.CreateToolhelp32Snapshot(2, 0)
    if snap in (0, -1, None):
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


def _visible_windows():
    hs = set()

    def _cb(h, l):
        if _u32.IsWindowVisible(h) and _u32.GetWindowTextLengthW(h):
            hs.add(int(h))
        return True

    _u32.EnumWindows(_CB(_cb), 0)
    return hs


def _pid_of(hwnd):
    pid = ctypes.c_ulong()
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _exe_of(pid):
    h = _k32.OpenProcess(0x1000, False, pid)
    if not h:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ''
    finally:
        _k32.CloseHandle(h)


def _force_foreground(hwnd):
    """后台进程默认拿不到前台权，用 AttachThreadInput 借用前台线程输入队列。"""
    _u32.ShowWindow(hwnd, 9)  # SW_RESTORE
    fg = _u32.GetForegroundWindow()
    tid_fg = _u32.GetWindowThreadProcessId(fg, None) if fg else 0
    tid_me = _k32.GetCurrentThreadId()
    attached = False
    if tid_fg and tid_fg != tid_me:
        attached = bool(_u32.AttachThreadInput(tid_me, tid_fg, True))
    try:
        _u32.BringWindowToTop(hwnd)
        _u32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            _u32.AttachThreadInput(tid_me, tid_fg, False)


def _eml_subject(eml):
    """只读取 .eml 文件头部（≤32KB）提取主题，避免解析带大附件的整封邮件。"""
    try:
        from email.parser import BytesHeaderParser
        from email.header import decode_header, make_header
        with open(eml, 'rb') as f:
            head = f.read(32768)
        for sep in (b'\r\n\r\n', b'\n\n'):
            pos = head.find(sep)
            if pos != -1:
                head = head[:pos]
                break
        m = BytesHeaderParser().parsebytes(head)
        s = m.get('Subject') or ''
        try:
            s = str(make_header(decode_header(s)))
        except Exception:
            pass
        return ' '.join(s.split())
    except Exception:
        return ''


def _fox_titles(pids=None):
    """当前 Foxmail 可见窗口 -> {hwnd: title}；按 PID 集合快筛，避免反复 OpenProcess。"""
    if pids is None:
        pids = _fox_pid_set()
    if not pids:
        return {}
    out = {}

    def _cb(h, l):
        if not _u32.IsWindowVisible(h):
            return True
        if _pid_of(h) not in pids:
            return True
        n = _u32.GetWindowTextLengthW(h)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _u32.GetWindowTextW(h, buf, n + 1)
        out[int(h)] = buf.value
        return True

    _u32.EnumWindows(_CB(_cb), 0)
    return out


def _strip_re(s):
    s = s.strip()
    for p in ('RE:', 'Re:', 're:'):
        if s.startswith(p):
            return s[len(p):].strip()
    return s


def _matches(title, subject):
    if not subject:
        return False
    return _strip_re(subject)[:16] in _strip_re(title)


def _focus_guard(target, seconds=2.5):
    """顶到前台后再守一小会儿，只在「资源管理器抢了前台」时抢回来。"""
    end = time.time() + seconds
    while time.time() < end:
        try:
            fg = _u32.GetForegroundWindow()
            if fg == target:
                time.sleep(0.20)
                continue
            if _exe_of(_pid_of(fg)).lower().endswith('explorer.exe'):
                _force_foreground(target)
        except Exception:
            pass
        time.sleep(0.20)


def open_in_foxmail(fox, eml, attempts=2, per_attempt=4.5, guard=True,
                    subject=None, async_guard=False):
    """交给 Foxmail 并确认邮件窗口真的出现。

    - 已有 subject 时直接复用，跳过 _eml_subject 文件读取。
    - 轮询间隔缩短至 40ms，窗口弹出后更快顶前台。
    - async_guard=True 时（常驻守护进程场景）把 2.5s 守卫放后台线程，不阻塞连续打开。
    """
    if subject is None:
        subject = _eml_subject(eml)
    target = None
    tried = 0
    detect_ms = None
    t_call = time.perf_counter()

    for _ in range(attempts):
        tried += 1
        pids = _fox_pid_set()
        before = _fox_titles(pids)
        subprocess.Popen([fox, eml], close_fds=True)
        end = time.perf_counter() + per_attempt
        fresh = {}
        matched = None
        last_pid_scan = time.perf_counter()
        while time.perf_counter() < end:
            # Foxmail 刚冷启动时 PID 会晚一步出现，每 240ms 补刷一次 PID 集合
            if not pids or (time.perf_counter() - last_pid_scan) >= 0.24:
                pids = _fox_pid_set()
                last_pid_scan = time.perf_counter()
            if pids:
                fresh = {h: t for h, t in _fox_titles(pids).items() if h not in before}
                if fresh:
                    for h, t in fresh.items():
                        if _matches(t, subject) or (not subject and t):
                            matched = h
                            break
                    if matched:
                        break
            time.sleep(0.04)
        if matched:
            target = matched
            detect_ms = int((time.perf_counter() - t_call) * 1000)
            break
        if fresh:
            end2 = time.perf_counter() + 1.2
            while time.perf_counter() < end2:
                for h, t in _fox_titles(pids).items():
                    if h in before:
                        continue
                    if _matches(t, subject):
                        matched = h
                        break
                if matched:
                    break
                time.sleep(0.05)
            target = matched or list(fresh)[-1]
            detect_ms = int((time.perf_counter() - t_call) * 1000)
            break
        time.sleep(0.3)

    guard_ms = 0
    if target:
        _force_foreground(target)
        if guard:
            if async_guard:
                threading.Thread(target=_focus_guard, args=(target, 2.5), daemon=True).start()
            else:
                t_guard = time.perf_counter()
                _focus_guard(target)
                guard_ms = int((time.perf_counter() - t_guard) * 1000)
    return target, tried, (detect_ms if detect_ms is not None else -1), guard_ms


def _ppid_info():
    """谁拉起了我们：父进程 pid + 可执行文件名（仅在非关键路径记日志用）。"""
    try:
        snap = _k32.CreateToolhelp32Snapshot(2, 0)
        e = _PE32()
        e.dwSize = ctypes.sizeof(_PE32)
        me = os.getpid()
        pp = 0
        if _k32.Process32FirstW(snap, ctypes.byref(e)):
            while True:
                if e.th32ProcessID == me:
                    pp = e.th32ParentProcessID
                    break
                if not _k32.Process32NextW(snap, ctypes.byref(e)):
                    break
        _k32.CloseHandle(snap)
        return pp, os.path.basename(_exe_of(pp)) if pp else ''
    except Exception:
        return 0, ''


def _try_forward_to_daemon(path):
    """兜底转发：即使通过 MsgBridge.exe 直接打开，若常驻守护进程在跑仍优先转发。"""
    try:
        hwnd = _u32.FindWindowW(TRAY_WND_CLASS, None)
        if not hwnd:
            return False
        pid = ctypes.c_ulong()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            _u32.AllowSetForegroundWindow(pid.value)
        full = os.path.abspath(path)
        buf = ctypes.create_unicode_buffer(full)
        cds = _COPYDATASTRUCT()
        cds.dwData = COPYDATA_OPEN_MSG
        cds.cbData = ctypes.sizeof(buf)
        cds.lpData = ctypes.cast(buf, ctypes.c_void_p)
        res = ctypes.c_size_t(0)
        ok = _u32.SendMessageTimeoutW(
            hwnd, WM_COPYDATA, 0, ctypes.addressof(cds),
            0x0002, 2500, ctypes.byref(res),
        )
        return bool(ok) and res.value == 1
    except Exception:
        return False


def open_path(src, via='cli', recv_ts=None, proc_age_ms=None):
    """统一打开入口（IPC 热进程 & 独立 CLI 进程共用）。"""
    t0 = time.perf_counter()
    rec = {'event': 'open', 'version': VERSION, 'via': via, 'src': src,
           'exists': os.path.isfile(src)}
    if recv_ts is not None:
        rec['ipc_queue_ms'] = max(0, int((time.time() - recv_ts) * 1000))
    try:
        if not os.path.isfile(src):
            say('文件不存在或已被移走：\n%s' % src, icon=0x30)
            log(**rec, result='missing')
            return

        fox = find_foxmail()
        rec['foxmail'] = fox
        if not fox:
            say('未检测到 Foxmail。\n\n'
                '请先安装 Foxmail，安装后重新双击这个 .msg 文件即可。',
                icon=0x30)
            log(**rec, result='no_foxmail')
            return

        stats = {}
        try:
            eml, cached = convert(src, stats=stats)
            ledger_mark(src)
        except Exception as e:
            msg = str(e)
            if 'incomplete OLE sector' in msg or not os.access(src, os.R_OK):
                say('这个 .msg 文件不完整（可能传输时被截断），无法读取。\n\n'
                    '请让对方重新导出或重新发送。', icon=0x30)
                log(**rec, result='corrupt', err=msg)
            else:
                say('转换失败：\n%s' % msg[:300], icon=0x10)
                log(**rec, result='convert_fail', err=msg, tb=traceback.format_exc()[-800:])
            return

        subj = stats.pop('subject', None)
        rec.update(eml=eml, cached=cached, size=os.path.getsize(eml),
                   convert_ms=int((time.perf_counter() - t0) * 1000), **stats)

        t_open = time.perf_counter()
        hwnd, tried, detect_ms, guard_ms = open_in_foxmail(
            fox, eml, subject=subj, async_guard=(via == 'ipc'),
        )
        rec['fronted'] = bool(hwnd)
        rec['attempts'] = tried
        rec['detect_ms'] = detect_ms
        rec['guard_ms'] = guard_ms
        rec['open_ms'] = int((time.perf_counter() - t_open) * 1000)
        if proc_age_ms is not None:
            rec['proc_age_ms'] = proc_age_ms
        if via == 'cli':
            pp, ppexe = _ppid_info()
            rec['ppid'] = pp
            rec['ppexe'] = ppexe
        log(**rec, result='ok', total_ms=int((time.perf_counter() - t0) * 1000))
    except Exception:
        log(**rec, result='crash', tb=traceback.format_exc()[-1500:])
        say('MsgBridge 出现异常，详见日志：\n%s' % LOG, icon=0x10)


def main():
    age = _process_age_ms()
    argv = sys.argv[1:]
    if '--selftest' in argv:
        args = [a for a in argv if a != '--selftest']
        if not args:
            log(event='selftest', error='no path')
            return
        selftest(args[0].strip('"'))
        return

    direct = '--direct' in argv
    paths = [a.strip('"') for a in argv if not a.startswith('--')]
    if not paths:
        say('MsgBridge 需要接收一个 .msg 文件路径。\n\n请通过双击 .msg 文件使用。')
        log(event='noarg', version=VERSION, proc_age_ms=age)
        return

    src = paths[0]
    if not direct and _try_forward_to_daemon(src):
        return
    open_path(src, via='cli', proc_age_ms=age)


if __name__ == '__main__':
    main()
