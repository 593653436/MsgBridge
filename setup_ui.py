# -*- coding: utf-8 -*-
"""MsgBridge 安装 / 卸载界面（带进度条，不静默）。"""
import os
import sys
import json
import queue
import shutil
import ctypes
import zipfile
import threading
import subprocess
import winreg
import tkinter as tk
from tkinter import ttk

# 与 msgbridge.VERSION 保持一致；安装界面和日志里都显示它，方便区分版本
VERSION = '1.2.0'

PROGID = 'MsgBridge.msg'
BASE = os.path.join(os.environ['LOCALAPPDATA'], 'MsgBridge')
APP = os.path.join(BASE, 'app')
EXE = os.path.join(APP, 'MsgBridge.exe')
OPEN_EXE = os.path.join(APP, 'MsgBridgeOpen.exe')
SETUP_COPY = os.path.join(BASE, 'MsgBridgeSetup.exe')
SEP = '\\'
PROG_KEY = SEP.join(['Software', 'Classes', PROGID])
CMD_KEY = SEP.join([PROG_KEY, 'shell', 'open', 'command'])
ICON_KEY = SEP.join([PROG_KEY, 'DefaultIcon'])
DOTMSG_KEY = SEP.join(['Software', 'Classes', '.msg'])
OWP_KEY = SEP.join([DOTMSG_KEY, 'OpenWithProgids'])
RUN_KEY = SEP.join(['Software', 'Microsoft', 'Windows', 'CurrentVersion', 'Run'])
RUN_NAME = 'MsgBridgeWatcher'
DETACHED = 0x00000008 | 0x00000200 | 0x08000000
OUTLOOK_PROGID = 'Outlook.File.msg.15'
PENDING_CLEANUP = []
TEST_MODE = ('--auto' in sys.argv[1:]) or ('--auto-uninstall' in sys.argv[1:])


def _res(name):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def installed():
    return os.path.isfile(EXE)


def set_default(root, path, value):
    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, '', 0, winreg.REG_SZ, value)


def set_value(root, path, name, value, typ=winreg.REG_SZ):
    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, typ, value)


def del_key(root, path):
    try:
        winreg.DeleteKey(root, path)
    except OSError:
        pass


def read_default(root, path):
    try:
        with winreg.OpenKey(root, path) as k:
            return winreg.QueryValueEx(k, '')[0]
    except OSError:
        return None


def refresh_shell():
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def kill_workers():
    for name in ('MsgBridge.exe', 'MsgBridgeOpen.exe'):
        subprocess.run(['taskkill', '/F', '/IM', name],
                       capture_output=True, creationflags=0x08000000)


def shortcut_path():
    return os.path.join(os.environ['APPDATA'], 'Microsoft', 'Windows',
                        'Start Menu', 'Programs', 'MsgBridge', '卸载 MsgBridge.lnk')


def make_shortcut():
    lnk = shortcut_path()
    os.makedirs(os.path.dirname(lnk), exist_ok=True)
    ps = ("$w=New-Object -ComObject WScript.Shell;"
          "$s=$w.CreateShortcut('%s');"
          "$s.TargetPath='%s';$s.Arguments='';"
          "$s.IconLocation='%s';$s.Save()" % (lnk, SETUP_COPY, EXE))
    subprocess.run(['powershell', '-NoProfile', '-Command', ps],
                   capture_output=True, creationflags=0x08000000)
    return lnk


# ------------------------------- 业务流程 -------------------------------
def do_install(progress, status, done):
    try:
        status('准备安装…')
        progress(3)
        kill_workers()
        progress(8)

        if os.path.isdir(APP):
            shutil.rmtree(APP, ignore_errors=True)
        os.makedirs(APP, exist_ok=True)
        os.makedirs(BASE, exist_ok=True)

        status('释放程序文件…')
        with zipfile.ZipFile(_res('payload.zip')) as z:
            names = z.namelist()
            total = max(1, len(names))
            for i, n in enumerate(names, 1):
                z.extract(n, APP)
                if i % 8 == 0 or i == total:
                    progress(10 + int(60 * i / total))
        progress(72)

        src_ico = _res('app.ico')
        if os.path.isfile(src_ico):
            # app.ico 是安装器自带的那枚；再复制一份叫 foxmail.ico，
            # 因为 tray.py 按这个名字找托盘图标
            for name in ('app.ico', 'foxmail.ico'):
                shutil.copy2(src_ico, os.path.join(APP, name))

        status('注册文件关联…')
        old = read_default(winreg.HKEY_CURRENT_USER, DOTMSG_KEY)
        if old == PROGID:          # 重装时读到的可能是上一次装的自己，不能当原值
            old = OUTLOOK_PROGID
        try:
            if (not os.path.exists(SETUP_COPY)
                    or os.path.getsize(SETUP_COPY) != os.path.getsize(sys.executable)):
                shutil.copy2(sys.executable, SETUP_COPY)
        except Exception:
            pass
        launcher = OPEN_EXE if os.path.isfile(OPEN_EXE) else EXE
        set_default(winreg.HKEY_CURRENT_USER, PROG_KEY, 'Outlook 邮件文件')
        set_default(winreg.HKEY_CURRENT_USER, CMD_KEY, '"%s" "%%1"' % launcher)
        set_default(winreg.HKEY_CURRENT_USER, ICON_KEY, launcher)
        set_default(winreg.HKEY_CURRENT_USER, DOTMSG_KEY, PROGID)
        set_value(winreg.HKEY_CURRENT_USER, OWP_KEY, OUTLOOK_PROGID, b'', winreg.REG_NONE)
        set_value(winreg.HKEY_CURRENT_USER, OWP_KEY, PROGID, b'', winreg.REG_NONE)
        set_value(winreg.HKEY_CURRENT_USER, RUN_KEY, RUN_NAME, '"%s" --watch' % EXE)
        refresh_shell()
        progress(86)

        status('创建卸载入口…')
        make_shortcut()
        with open(os.path.join(BASE, 'install.json'), 'w', encoding='utf-8') as f:
            json.dump({'dot_msg_default': old, 'app': APP}, f, ensure_ascii=False, indent=2)
        progress(93)

        status('启动托盘与监听…')
        subprocess.Popen([EXE, '--watch'], creationflags=DETACHED, close_fds=True)
        progress(100)
        status('安装完成')
        done(True, '安装完成。\n\n现在双击 .msg 文件即可用 Foxmail 打开。\n'
                   '邮件里的 .msg 附件也会自动打开。\n\n'
                   '托盘图标在右下角，右键可退出。')
    except Exception as e:
        done(False, '安装失败：%s' % e)


def _write_cleanup():
    """写一个隐藏执行的 VBS：等本进程退出后删掉安装器自身和空目录。

    早先用 cmd 批处理死循环删除，会弹出可见的 ping 窗口，还可能在重装时
    误删新文件。改成：单次执行、窗口样式 0（完全隐藏）、删不掉就算了。
    """
    q = '"'
    inner = ('cmd /c ping -n 3 127.0.0.1 >nul & del /f /q {q}{exe}{q} & rmdir {q}{base}{q}'
             .format(q=q, exe=SETUP_COPY, base=BASE))
    lines = [
        'Set sh = CreateObject("WScript.Shell")',
        'sh.Run "%s", 0, False' % inner.replace(q, q + q),
        '',
    ]
    path = os.path.join(os.environ.get('TEMP', '.'), 'msgbridge_cleanup.vbs')
    with open(path, 'w', encoding='mbcs', errors='replace') as f:
        f.write(chr(13).join(l + chr(10) for l in lines))
    return path


def _run_cleanup():
    if not PENDING_CLEANUP:
        return
    try:
        subprocess.Popen(['wscript.exe', PENDING_CLEANUP[0]],
                         creationflags=DETACHED, close_fds=True)
    except Exception:
        pass
    PENDING_CLEANUP[:] = []


def do_uninstall(progress, status, done):
    try:
        status('停止托盘与监听…')
        progress(8)
        kill_workers()
        progress(16)

        status('移除注册表项…')
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, RUN_NAME)
        except OSError:
            pass
        info = {}
        try:
            with open(os.path.join(BASE, 'install.json'), encoding='utf-8') as f:
                info = json.load(f)
        except Exception:
            info = {}
        restore = info.get('dot_msg_default') or OUTLOOK_PROGID
        if restore == PROGID:
            restore = OUTLOOK_PROGID
        set_default(winreg.HKEY_CURRENT_USER, DOTMSG_KEY, restore)
        for p in (CMD_KEY, ICON_KEY, PROG_KEY + SEP + 'shell' + SEP + 'open',
                  PROG_KEY + SEP + 'shell', PROG_KEY):
            del_key(winreg.HKEY_CURRENT_USER, p)
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, OWP_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, PROGID)
        except OSError:
            pass
        refresh_shell()
        progress(45)

        status('删除快捷方式…')
        shutil.rmtree(os.path.dirname(shortcut_path()), ignore_errors=True)
        progress(55)

        status('删除程序文件…')
        # 卸载器自己住在 BASE 根目录，不在 app 里面，所以 app 可以整目录直接删
        shutil.rmtree(APP, ignore_errors=True)
        # 除安装器自身之外，BASE 里的缓存/日志/配置也一起清掉，否则收尾的 rmdir 会失败
        try:
            for name in os.listdir(BASE):
                q = os.path.join(BASE, name)
                if os.path.normcase(os.path.abspath(q)) == os.path.normcase(os.path.abspath(SETUP_COPY)):
                    continue
                if os.path.isdir(q):
                    shutil.rmtree(q, ignore_errors=True)
                else:
                    try:
                        os.remove(q)
                    except OSError:
                        pass
        except OSError:
            pass
        progress(82)

        status('准备收尾…')
        PENDING_CLEANUP[:] = [_write_cleanup()]
        progress(100)
        status('卸载完成')
        done(True, '已卸载。\n\n.msg 的默认程序已还原为：%s\n\n'
                   '点“确定”后会清理残留的安装器文件。' % restore)
    except Exception as e:
        done(False, '卸载失败：%s' % e)


# ------------------------------- 界面 -------------------------------
class App(object):
    def __init__(self):
        self.root = tk.Tk()
        self.root.title('MsgBridge 安装程序')
        self.root.resizable(False, False)
        self.root.geometry('560x300')
        try:
            self.root.iconbitmap(_res('app.ico'))
        except Exception:
            pass
        self._center()

        self.q = queue.Queue()
        self.busy = False

        head = ttk.Frame(self.root, padding=(18, 16, 18, 6))
        head.pack(fill='x')
        ttk.Label(head, text='MsgBridge %s' % VERSION,
                  font=('Microsoft YaHei UI', 16, 'bold')).pack(anchor='w')
        ttk.Label(head, text='让 Foxmail 直接打开 .msg 邮件',
                  font=('Microsoft YaHei UI', 9), foreground='#666').pack(anchor='w', pady=(2, 0))

        body = ttk.Frame(self.root, padding=(18, 6, 18, 6))
        body.pack(fill='both', expand=True)

        self.status = tk.StringVar(value='准备就绪' if not installed() else '检测到已安装的 MsgBridge')
        ttk.Label(body, textvariable=self.status,
                  font=('Microsoft YaHei UI', 9)).pack(anchor='w')

        self.bar = ttk.Progressbar(body, mode='determinate', maximum=100)
        self.bar.pack(fill='x', pady=(8, 10))

        self.detail = tk.Text(body, height=6, wrap='word', relief='flat',
                              background='#f6f6f6', font=('Microsoft YaHei UI', 9))
        self.detail.pack(fill='both', expand=True)
        self.detail.insert('end', '安装内容：\n'
                                  '  · 程序文件（极速原生转发器 + 精简内核，装到当前用户目录，不需要管理员）\n'
                                  '  · .msg 文件关联（双击毫秒级热转发）\n'
                                  '  · 右下角托盘与事件驱动监听器（右键可退出）\n'
                                  '  · 开始菜单里的卸载入口\n')
        self.detail.configure(state='disabled')

        foot = ttk.Frame(self.root, padding=(18, 8, 18, 16))
        foot.pack(fill='x')
        self.btn_un = ttk.Button(foot, text='卸载', command=self.on_uninstall,
                                 state='normal' if installed() else 'disabled')
        self.btn_un.pack(side='right')
        self.btn_ok = ttk.Button(foot, text='修复 / 重装' if installed() else '安装',
                                 command=self.on_install)
        self.btn_ok.pack(side='right', padx=(0, 8))
        self.btn_close = ttk.Button(foot, text='关闭', command=self.root.destroy)
        self.btn_close.pack(side='right', padx=(0, 8))
        self.btn_close.state(['disabled'])

        self.root.after(100, self._drain)

    def _center(self):
        self.root.update_idletasks()
        w, h = 560, 300
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry('%dx%d+%d+%d' % (w, h, (sw - w) // 2, (sh - h) // 2))

    def _log(self, text):
        self.detail.configure(state='normal')
        self.detail.insert('end', '\n' + text)
        self.detail.see('end')
        self.detail.configure(state='disabled')

    def _set_busy(self, busy):
        self.busy = busy
        for b in (self.btn_ok, self.btn_un):
            b.state(['disabled'] if busy else ['!disabled'])
        if busy:
            self.btn_close.state(['disabled'])
        else:
            self.btn_close.state(['!disabled'])

    def _worker(self, fn, name):
        def progress(v):
            self.q.put(('progress', v))
        def status(s):
            self.q.put(('status', s))
        def done(ok, msg):
            self.q.put(('done', (ok, msg, name)))
        fn(progress, status, done)

    def on_install(self):
        self._set_busy(True)
        self.bar['value'] = 0
        self._log('开始安装…')
        threading.Thread(target=self._worker, args=(do_install, 'install'), daemon=True).start()

    def on_uninstall(self):
        from tkinter import messagebox
        if not messagebox.askyesno('确认卸载', '确定要卸载 MsgBridge 吗？\n\n'
                                              '.msg 的默认打开方式会还原为 Outlook。'):
            return
        self._set_busy(True)
        self.bar['value'] = 0
        self._log('开始卸载…')
        threading.Thread(target=self._worker, args=(do_uninstall, 'uninstall'), daemon=True).start()

    def _drain(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == 'progress':
                    self.bar['value'] = val
                elif kind == 'status':
                    self.status.set(val)
                elif kind == 'done':
                    ok, msg, name = val
                    self._set_busy(False)
                    self.status.set('完成' if ok else '失败')
                    self._log(msg.split('\n')[0])
                    from tkinter import messagebox
                    if not TEST_MODE:
                        (messagebox.showinfo if ok else messagebox.showerror)(
                            'MsgBridge', msg)
                    if ok and name == 'install':
                        self.btn_ok.configure(text='修复 / 重装')
                        self.btn_un.state(['!disabled'])
                    if ok and name == 'uninstall':
                        _run_cleanup()
                        self.root.destroy()
                        return
        except queue.Empty:
            pass
        self.root.after(80, self._drain)

    def run(self):
        self.root.mainloop()


if __name__ == '__main__':
    app = App()
    if '--auto' in sys.argv[1:]:
        app.root.after(900, app.on_install)
    if '--auto-uninstall' in sys.argv[1:]:
        def _auto():
            app._set_busy(True)
            app.bar['value'] = 0
            app._log('开始卸载…')
            import threading as _th
            _th.Thread(target=app._worker, args=(do_uninstall, 'uninstall'), daemon=True).start()
        app.root.after(900, _auto)
    app.run()
