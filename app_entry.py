# -*- coding: utf-8 -*-
"""MsgBridge 统一入口。

    MsgBridge.exe "C:\\path\\x.msg"   → 转换并交给 Foxmail
    MsgBridge.exe --watch             → 常驻监听 Foxmail 的附件落地目录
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
