# -*- coding: utf-8 -*-
"""
MsgBridge — .msg 打开拦截器（最小可用版）

生命周期：被 Windows 文件关联拉起 → 转成 eml → 交给 Foxmail → 自己退出。
不常驻、不写开机自启、不监听目录。

日志：%LOCALAPPDATA%\\MsgBridge\\log.jsonl（一行一次调用，用于诊断）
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
import winreg

VERSION = '1.1.1'

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

BASE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'MsgBridge')
CACHE = os.path.join(BASE, 'cache')
LOG = os.path.join(BASE, 'log.jsonl')
os.makedirs(CACHE, exist_ok=True)
LEDGER = os.path.join(BASE, 'opened.json')


def ledger_mark(path):
    """记一笔「这个文件刚被打开过」，避免双击入口和监听器重复开同一封。"""
    try:
        d = {}
        if os.path.isfile(LEDGER):
            with open(LEDGER, encoding='utf-8') as f:
                d = json.load(f)
        now = time.time()
        d = {k: v for k, v in d.items() if now - v < 120}
        d[os.path.normcase(path)] = now
        with open(LEDGER, 'w', encoding='utf-8') as f:
            json.dump(d, f)
    except Exception:
        pass


def ledger_recent(path, window=15.0):
    try:
        if not os.path.isfile(LEDGER):
            return False
        with open(LEDGER, encoding='utf-8') as f:
            d = json.load(f)
        t = d.get(os.path.normcase(path))
        return bool(t) and (time.time() - t) < window
    except Exception:
        return False


def log(**kw):
    kw['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(kw, ensure_ascii=False) + '\n')
    except Exception:
        pass


def say(text, title='MsgBridge', icon=0x40):
    try:
        ctypes.windll.user32.MessageBoxW(0, text, title, icon)
    except Exception:
        pass


def _cmd_from_reg(root, path):
    try:
        with winreg.OpenKey(root, path) as k:
            val, _ = winreg.QueryValueEx(k, '')
            return val
    except OSError:
        return None


def find_foxmail():
    """三级回退：HKCU 的 Foxmail.eml 命令 → HKLM 同名 → 常见安装路径。"""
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
    """把 .msg 转成 eml。缓存命中时**不导入**解析库（省掉约 0.3 秒导入）。"""
    t0 = time.time()
    digest = _sha1(src)
    t_hash = time.time()
    dst = os.path.join(CACHE, digest + '.eml')
    if use_cache and os.path.isfile(dst) and os.path.getsize(dst) > 0:
        if stats is not None:
            stats['hash_ms'] = int((t_hash - t0) * 1000)
        return dst, True
    import msg2eml2
    t_imp = time.time()
    if stats is not None:
        stats['hash_ms'] = int((t_hash - t0) * 1000)
        stats['import_ms'] = int((t_imp - t_hash) * 1000)
    t1 = time.time()
    info = msg2eml2.build(src, outdir=CACHE)
    if info['eml'] != dst:
        os.replace(info['eml'], dst)
    if stats is not None:
        stats['build_ms'] = int((time.time() - t1) * 1000)
        stats['html_src'] = info.get('html_src')
        stats['atts'] = info.get('atts')
        stats['inline'] = info.get('inline')
        stats['skipped_atts'] = info.get('skipped_atts')
    return dst, False


def _process_age_ms():
    """进程从被创建（Explorer 拉起 exe）到现在过了多少毫秒。用于量化启动开销。"""
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [('lo', ctypes.c_ulong), ('hi', ctypes.c_ulong)]
        # ctypes 默认把句柄当 32 位 int 处理，x64 上会被截断，必须显式声明
        _k32.GetCurrentProcess.restype = ctypes.c_void_p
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
    """只做转换、不开 Foxmail，把各阶段耗时写进 BASE\\selftest.txt。

    用法：MsgBridge.exe --selftest "C:\\path\\x.msg"
    用于在客户机/老机器上量化「双击到窗口出现」到底慢在哪。
    """
    stats = {}
    t0 = time.time()
    lines = ['MsgBridge %s selftest' % VERSION,
             'file : %s' % src,
             'size : %d bytes' % (os.path.getsize(src) if os.path.isfile(src) else -1),
             'proc_age_ms (exe启动→现在): %s' % _process_age_ms()]
    try:
        eml, cached = convert(src, use_cache=False, stats=stats)
        stats['cached'] = cached
        stats['eml_bytes'] = os.path.getsize(eml)
        # 读回一次，确认 eml 真能被邮件库解析
        from email import policy
        from email.parser import BytesParser
        with open(eml, 'rb') as f:
            m = BytesParser(policy=policy.default).parse(f)
        stats['subject'] = str(m.get('Subject') or '')[:60]
        stats['parts'] = len(list(m.walk()))
        stats['total_ms'] = int((time.time() - t0) * 1000)
    except Exception:
        stats['total_ms'] = int((time.time() - t0) * 1000)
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



# ---------- 窗口前置 ----------
_u32 = ctypes.windll.user32
_k32 = ctypes.windll.kernel32
_CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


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
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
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
    """后台进程默认拿不到前台权，用 AttachThreadInput 借用前台线程的输入队列。"""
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
    """从 eml 里取主题，用作「窗口真的开了」的判据。"""
    try:
        from email import message_from_binary_file
        from email.header import decode_header, make_header
        with open(eml, 'rb') as f:
            m = message_from_binary_file(f)
        s = m.get('Subject') or ''
        try:
            s = str(make_header(decode_header(s)))
        except Exception:
            pass
        return ' '.join(s.split())
    except Exception:
        return ''


def _fox_titles():
    """当前 Foxmail 可见窗口 -> {hwnd: title}"""
    out = {}
    for h in _visible_windows():
        try:
            if not _exe_of(_pid_of(h)).lower().endswith('foxmail.exe'):
                continue
            n = _u32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            _u32.GetWindowTextW(h, buf, n + 1)
            out[h] = buf.value
        except Exception:
            continue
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


def open_in_foxmail(fox, eml, attempts=2, per_attempt=4.5, guard=True):
    """交给 Foxmail 并确认邮件窗口真的出现。

    Foxmail 在忙（刚展开附件、正在刷界面）时会吞掉命令行，所以必须按主题
    复核窗口是否出现，没出现就重发。顶到前台也连顶几次：Explorer 的 Attach
    文件夹往往晚一步抢焦点。

    返回 (窗口句柄, 尝试次数, 窗口出现耗时 ms, 顶前台耗时 ms)。
    """
    subject = _eml_subject(eml)
    target = None
    tried = 0
    detect_ms = None
    t_call = time.time()
    for _ in range(attempts):
        tried += 1
        before = _fox_titles()
        subprocess.Popen([fox, eml], close_fds=True)
        end = time.time() + per_attempt
        fresh = {}
        matched = None
        while time.time() < end:
            fresh = {h: t for h, t in _fox_titles().items() if h not in before}
            if fresh:
                for h, t in fresh.items():
                    if _matches(t, subject) or (not subject and t):
                        matched = h
                        break
                if matched:
                    break
            time.sleep(0.12)
        if matched:
            target = matched
            detect_ms = int((time.time() - t_call) * 1000)
            break
        if fresh:
            # Foxmail 已经有新窗口了（命令确实收到），只是标题还没刷新成主题。
            # 先多给一点时间等标题刷新，仍对不上就把最新窗口顶上去，
            # 不再重复投递，否则会多开一封。
            end2 = time.time() + 1.5
            while time.time() < end2:
                for h, t in _fox_titles().items():
                    if h in before:
                        continue
                    if _matches(t, subject):
                        matched = h
                        break
                if matched:
                    break
                time.sleep(0.12)
            target = matched or list(fresh)[-1]
            detect_ms = int((time.time() - t_call) * 1000)
            break
        time.sleep(0.5)

    guard_ms = 0
    if target:
        if guard:
            t_guard = time.time()
            _focus_guard(target)
            guard_ms = int((time.time() - t_guard) * 1000)
        else:
            _force_foreground(target)
    return target, tried, (detect_ms if detect_ms is not None else -1), guard_ms


def _focus_guard(target, seconds=2.5):
    """顶到前台后再守一小会儿，但只在「资源管理器抢了前台」时才抢回来。

    Foxmail 展开附件时会把 Attach 文件夹拉起来，往往晚于我们的窗口一步。
    这里只针对 explorer.exe 抢焦点做回夺，用户主动切走就不干扰。
    """
    end = time.time() + seconds
    while time.time() < end:
        try:
            fg = _u32.GetForegroundWindow()
            if fg == target:
                time.sleep(0.25)
                continue
            if _exe_of(_pid_of(fg)).lower().endswith('explorer.exe'):
                _force_foreground(target)
        except Exception:
            pass
        time.sleep(0.25)


def _ppid_info():
    """谁拉起了我们：父进程 pid + 可执行文件名。用来判定 Foxmail 到底调没调我们。"""
    try:
        class PE32(ctypes.Structure):
            _fields_ = [('dwSize', ctypes.c_ulong), ('cntUsage', ctypes.c_ulong),
                        ('th32ProcessID', ctypes.c_ulong), ('th32DefaultHeapID', ctypes.c_void_p),
                        ('th32ModuleID', ctypes.c_ulong), ('cntThreads', ctypes.c_ulong),
                        ('th32ParentProcessID', ctypes.c_ulong), ('pcPriClassBase', ctypes.c_long),
                        ('dwFlags', ctypes.c_ulong), ('szExeFile', ctypes.c_wchar * 260)]
        snap = _k32.CreateToolhelp32Snapshot(2, 0)
        e = PE32()
        e.dwSize = ctypes.sizeof(PE32)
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



def main():
    t0 = time.time()
    age = _process_age_ms()
    if '--selftest' in sys.argv[1:]:
        args = [a for a in sys.argv[1:] if a != '--selftest']
        if not args:
            log(event='selftest', error='no path')
            return
        selftest(args[0].strip('"'))
        return
    _pp, _ppexe = _ppid_info()
    log(event='start', version=VERSION, ppid=_pp, ppexe=_ppexe, proc_age_ms=age,
        argv=sys.argv[1:3], cwd=os.getcwd())
    if len(sys.argv) < 2:
        say('MsgBridge 需要接收一个 .msg 文件路径。\n\n请通过双击 .msg 文件使用。')
        log(event='noarg')
        return
    src = sys.argv[1].strip('"')
    rec = {'event': 'open', 'src': src, 'exists': os.path.isfile(src)}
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

        rec.update(eml=eml, cached=cached, size=os.path.getsize(eml),
                   convert_ms=int((time.time() - t0) * 1000), **stats)
        t_open = time.time()
        hwnd, tried, detect_ms, guard_ms = open_in_foxmail(fox, eml)
        rec['fronted'] = bool(hwnd)
        rec['attempts'] = tried
        rec['detect_ms'] = detect_ms       # 双击到 Foxmail 窗口出现
        rec['guard_ms'] = guard_ms         # 之后顶前台耗时（用户看不见）
        rec['open_ms'] = int((time.time() - t_open) * 1000)
        rec['proc_age_ms'] = age
        log(**rec, result='ok', total_ms=int((time.time() - t0) * 1000))
    except Exception:
        log(**rec, result='crash', tb=traceback.format_exc()[-1500:])
        say('MsgBridge 出现异常，详见日志：\n%s' % LOG, icon=0x10)


if __name__ == '__main__':
    main()
