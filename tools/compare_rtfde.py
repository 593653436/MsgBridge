# -*- coding: utf-8 -*-
"""fastrtf 与 RTFDE 的等价性校验（维护者工具，不随安装包分发）。

做法：对每个 .msg 取正文 RTF，分别用 fastrtf 与 RTFDE 还原 HTML，
逐字节比较，并打印各自耗时。真实邮件样本通常不方便公开，所以脚本
不内置任何路径，由使用者传入。

用法：
    python tools/compare_rtfde.py 样本1.msg 样本2.msg ...
    python tools/compare_rtfde.py "D:/样本/**/*.msg"

依赖：pip install extract-msg（含 RTFDE）。
"""
import glob
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import fastrtf                                     # noqa: E402
import RTFDE.text_extraction as te                 # noqa: E402
import extract_msg                                 # noqa: E402
from RTFDE.deencapsulate import DeEncapsulator     # noqa: E402

_orig = te.decode_hex_char


def tolerant(item, codec):
    """生产环境里对 RTFDE 打的补丁：解码失败不再抛异常。

    没有这个补丁，含 \\'a1\\'88 这类 GB18030 才认的字节会直接抛
    UnicodeDecodeError，下面的对比也无法进行。
    """
    try:
        return _orig(item, codec)
    except Exception:
        for alt in ('gb18030',):
            try:
                return item.decode(alt).encode()
            except Exception:
                pass
        out = []
        for b in item:
            try:
                out.append(bytes([b]).decode(codec or 'cp1252'))
            except Exception:
                out.append(bytes([b]).decode('cp1252', 'replace'))
        return ''.join(out).encode()


te.decode_hex_char = tolerant


def collect(args):
    files = []
    for a in args:
        if os.path.isdir(a):
            files += sorted(glob.glob(os.path.join(a, '*.msg')))
        elif os.path.isfile(a):
            files.append(a)
        else:
            files += sorted(glob.glob(a, recursive=True))
    return files


def main(args):
    files = collect(args)
    if not files:
        print('没找到 .msg 样本')
        return 1
    equal = diff = skipped = 0
    print('%-40s %8s %9s %9s  %s' % ('file', 'rtfKB', 'fast_ms', 'rtfde_ms', 'verdict'))
    for f in files:
        try:
            msg = extract_msg.openMsg(f)
            rtf = msg.rtfBody
            msg.close()
        except Exception as e:
            print('%-40s  %s: %s' % (os.path.basename(f)[:38], type(e).__name__, e))
            skipped += 1
            continue
        if not rtf:
            print('%-40s  no RTF body' % os.path.basename(f)[:38])
            skipped += 1
            continue
        t0 = time.time()
        fast = fastrtf.extract_html(rtf)
        t_fast = (time.time() - t0) * 1000
        try:
            t0 = time.time()
            dec = DeEncapsulator(rtf)
            dec.deencapsulate()
            ref = dec.html
            t_ref = (time.time() - t0) * 1000
        except Exception as e:
            print('%-40s  RTFDE failed: %s: %s' % (os.path.basename(f)[:38],
                                                   type(e).__name__, e))
            skipped += 1
            continue
        if fast is None:
            verdict = 'FAST-NONE'
            diff += 1
        elif fast == ref:
            verdict = 'EQUAL'
            equal += 1
        else:
            n = max(len(fast), len(ref))
            bad = sum(1 for a, b in zip(fast, ref) if a != b) + abs(len(fast) - len(ref))
            verdict = 'DIFF %d/%d bytes' % (bad, n)
            diff += 1
        print('%-40s %8d %9.1f %9.1f  %s' % (os.path.basename(f)[:38], len(rtf) // 1024,
                                             t_fast, t_ref, verdict))
    print('\nequal %d, diff %d, skipped %d' % (equal, diff, skipped))
    return 0 if diff == 0 else 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))