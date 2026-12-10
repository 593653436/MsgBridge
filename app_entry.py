# -*- coding: utf-8 -*-
"""MsgBridge 统一入口（v1.2.0）。

    MsgBridgeOpen.exe "C:\\path\\x.msg" → 31KB 原生转发器 → 毫秒转发给常驻守护进程
    MsgBridge.exe "C:\\path\\x.msg"     → 若常驻进程在跑则转发，否则独立转换并交给 Foxmail
    MsgBridge.exe --watch               → 常驻托盘 + 事件驱动监听 + WM_COPYDATA IPC 守护进程
"""
import os
import sys

if getattr(sys, 'frozen', False):
    HERE = os.path.dirname(sys.executable)
    if HERE not in sys.path:
        sys.path.insert(0, HERE)

if __name__ == '__main__':
    if '--watch' in sys.argv[1:]:
        import tray
        tray.main()
    else:
        import msgbridge
        msgbridge.main()
