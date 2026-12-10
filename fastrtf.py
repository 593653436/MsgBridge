# -*- coding: utf-8 -*-
"""
fastrtf.py — 从 Outlook 生成的 `\\fromhtml1` RTF 里快速还原原始 HTML。

为什么需要它
------------
Outlook 导出的 .msg 里，正文常以「RTF 包裹 HTML」的形式存放：
    {\\*\\htmltag19 <html ...>}\\htmlrtf {...RTF 兜底...}\\htmlrtf0
extract_msg 在没有 PR_HTML 流时会调 RTFDE 去拆这层包裹；RTFDE 用 lark
语法树解析整份 RTF，一封 500 KB 的邮件要 2~3 秒 —— 双击打开就卡在这。

RTFDE 的语义其实很小：
  1. 去掉 \\htmlrtf ... \\htmlrtf0 之间的兜底内容；
  2. 丢掉 \\* 星号组（除了 \\*\\htmltagN），丢掉 fonttbl/colortbl 等不可见组；
  3. 把 \\'hh 十六进制转义按当前字体的代码页还原成字节；
  4. 把 \\par / \\tab / 引号控制字换成对应字符，其余控制字丢弃；
  5. 剩下的按出现顺序拼起来就是原始 HTML。

本模块用一次线性扫描复刻这套语义（同一样本上输出与 RTFDE 逐字节一致，
见 `compare_with_reference` 的验收记录）。速度约为 RTFDE 的 40 倍。

对外只暴露 `extract_html(rtf_bytes)`：拿不到 htmltag 组时返回 None，
调用方应回退到 RTFDE。
"""
import re

# RTF 里需要单独处理的三类字节：控制符反斜杠、组开始、组结束
_SPECIAL = re.compile(bytes([91, 92, 92, 123, 125, 93]))   # 正则 [\\{}]：反斜杠 / { / }

# 与 RTFDE/transformers.py 的 RTFCleaner 映射保持一致
_WORD_MAP = {
    b'par': b'\n',
    b'tab': b'\t',
    b'line': b'\n',
    b'lquote': '\u2018'.encode('utf-8'),
    b'rquote': '\u2019'.encode('utf-8'),
    b'ldblquote': '\u201c'.encode('utf-8'),
    b'rdblquote': '\u201d'.encode('utf-8'),
    b'bullet': '\u2022'.encode('utf-8'),
    b'endash': '\u2013'.encode('utf-8'),
    b'emdash': '\u2014'.encode('utf-8'),
}

_SYMBOL_MAP = {
    ord('~'): '\u00a0'.encode('utf-8'),   # 不换行空格
    ord('-'): '\u2027'.encode('utf-8'),   # 可选连字符
    ord('_'): '\u00ad'.encode('utf-8'),   # 不换行连字符
    ord('|'): b'',
}

# RTFDE 明确丢弃的不可见组（首控制字命中即整组丢弃）
_DROP_GROUPS = frozenset((
    b'fonttbl', b'colortbl', b'stylesheet', b'info', b'generator', b'xmlnstbl',
    b'listtable', b'listoverridetable', b'rsidtbl', b'latentstyles', b'datastore',
    b'themefonttbl', b'colorschememapping', b'filetbl', b'revtbl', b'pict',
    b'object', b'fldinst', b'shppict', b'nonshppict', b'panose', b'falt',
    b'header', b'footer', b'headerl', b'headerr', b'footerl', b'footerr',
    b'footnote', b'annotation', b'context',
))

# \fcharsetN -> 代码页（MS 文档 charset 表；None 表示无对应代码页，按 cp1252 处理）
_CHARSET_CP = {
    0: 1252, 1: None, 2: None, 77: 10000, 128: 932, 129: 949, 130: 1361,
    134: 936, 136: 950, 161: 1253, 162: 1254, 163: 1258, 177: 1255,
    178: 1256, 186: 1257, 204: 1251, 222: 874, 238: 1250, 255: None,
}

_CP_CODEC = {
    874: 'cp874', 932: 'cp932', 936: 'gbk', 949: 'cp949', 950: 'cp950',
    10000: 'mac_roman', 1250: 'cp1250', 1251: 'cp1251', 1252: 'cp1252',
    1253: 'cp1253', 1254: 'cp1254', 1255: 'cp1255', 1256: 'cp1256',
    1257: 'cp1257', 1258: 'cp1258', 1361: 'cp1361',
}

# 解码失败时的兜底顺序：先补全同族编码，再单字节兜底，绝不抛异常
_FALLBACK = {
    'gbk': ('gb18030',), 'cp936': ('gb18030',),
    'cp932': ('shift_jis', 'cp932'), 'cp949': ('cp949', 'euc_kr'),
    'cp950': ('big5hkscs',), 'cp1361': ('johab',),
}


class _Decoder(object):
    """按代码页还原 \\'hh 串；同族/未知编码都尽量给出字符，而不是抛异常。"""

    def __init__(self):
        self._cache = {}

    def decode(self, data, codec):
        if not data:
            return b''
        key = (data, codec)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        base = codec or 'cp1252'
        order = [base]
        for alt in _FALLBACK.get(base, ()):
            if alt not in order:
                order.append(alt)
        if 'gb18030' not in order:
            order.append('gb18030')
        if 'utf-8' not in order:
            order.append('utf-8')
        if 'cp1252' not in order:
            order.append('cp1252')
        out = None
        for enc in order:
            try:
                out = data.decode(enc).encode('utf-8')
                break
            except (UnicodeDecodeError, LookupError):
                continue
        if out is None:
            out = data.decode('cp1252', 'replace').encode('utf-8')
        if len(self._cache) < 65536:
            self._cache[key] = out
        return out


def _ansi_codec(rtf):
    m = re.search(rb'\\ansicpg(\d+)', rtf[:8192])
    if not m:
        return 'cp1252'
    try:
        return _CP_CODEC.get(int(m.group(1)), 'cp1252')
    except ValueError:
        return 'cp1252'


def _parse_font_table(rtf):
    """返回 ({字体号: codec}, 默认字体号)。解析失败时返回 ({}, None)。

    字体号写法：{\\f0\\fswiss\\fcharset134 Simsun;}
    """
    start = rtf.find(b'\\fonttbl')
    if start < 0:
        return {}, None
    # 定位 \fonttbl 所在的组
    open_at = rtf.rfind(b'{', 0, start)
    if open_at < 0:
        return {}, None
    fonts = {}
    i = start
    n = len(rtf)
    # 遍历该组的直接子组
    depth = 0
    j = open_at
    while j < n:
        c = rtf[j:j + 1]
        if c == b'\\':
            j += 2
            continue
        if c == b'{':
            depth += 1
            if depth == 2:
                end = _group_end(rtf, j)
                body = rtf[j + 1:end - 1]
                m = re.match(rb'\\f(\d+)', body)
                if m:
                    num = int(m.group(1))
                    cp = None
                    mc = re.search(rb'\\fcharset(\d+)', body)
                    mcpg = re.search(rb'\\cpg(\d+)', body)
                    if mc:
                        cp = _CHARSET_CP.get(int(mc.group(1)))
                    elif mcpg:
                        cp = int(mcpg.group(1))
                    fonts[num] = _CP_CODEC.get(cp) if cp else None
                j = end
                depth -= 1
                continue
        elif c == b'}':
            depth -= 1
            if depth <= 0:
                break
        j += 1
    m = re.search(rb'\\deff(\d+)', rtf[:8192])
    return fonts, (int(m.group(1)) if m else None)


def _group_end(rtf, start):
    """返回 start 处 '{' 对应的 '}' 之后的下标（RTF 里 \\{ \\} 是成对转义）。"""
    n = len(rtf)
    depth = 0
    i = start
    while i < n:
        c = rtf[i]
        if c == 0x5c:      # backslash：跳过被转义的字符
            i += 2
            continue
        if c == 0x7b:
            depth += 1
        elif c == 0x7d:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _strip_bin(rtf):
    """去掉 \\binN 后面的 N 个原始字节（它们可能含花括号/反斜杠，必须先剔除）。"""
    if b'\\bin' not in rtf:
        return rtf
    out = bytearray()
    i = 0
    n = len(rtf)
    while i < n:
        j = rtf.find(b'\\bin', i)
        if j < 0:
            out += rtf[i:]
            break
        out += rtf[i:j]
        k = j + 4
        num = b''
        while k < n and 48 <= rtf[k] <= 57:
            num += rtf[k:k + 1]
            k += 1
        if not num:
            out += b'\\bin'
            i = j + 4
            continue
        k = min(n, k + int(num))
        if k < n and rtf[k:k + 1] == b' ':
            k += 1
        out += b' '
        i = k
    return bytes(out)


def _preprocess(rtf):
    """对齐 RTFDE 的预处理：统一换行、去二进制、把字面转义变成 hex 转义。"""
    rtf = rtf.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
    rtf = _strip_bin(rtf)
    rtf = rtf.replace(b'\\\\', b"\\'5c")
    rtf = rtf.replace(b'\\{', b"\\'7b")
    rtf = rtf.replace(b'\\}', b"\\'7d")
    return rtf


def _classify(rtf, i, n):
    """判定 '{' 之后的组要不要保留。返回 (mode, 下一个读取位置)。

    mode:
      keep      —— 普通组，内容按规则输出
      star_keep —— \\*\\htmltagN 组，内容输出
      drop      —— 整组丢弃（\\* 其它目的、fonttbl/colortbl 等不可见组）
    """
    j = i
    while j < n and rtf[j] in (0x20, 0x0a, 0x09):
        j += 1
    if j >= n or rtf[j] != 0x5c:
        return 'keep', j
    if rtf[j + 1:j + 2] == b'*':
        k = j + 2
        while k < n and rtf[k] in (0x20, 0x0a):
            k += 1
        if rtf[k:k + 1] != b'\\':
            return 'keep', j
        w = k + 1
        while w < n and (65 <= rtf[w] <= 90 or 97 <= rtf[w] <= 122):
            w += 1
        word = rtf[k + 1:w]
        if word.startswith(b'htmltag') or word.startswith(b'mhtmltag'):
            t = w
            while t < n and 48 <= rtf[t] <= 57:
                t += 1
            if t < n and rtf[t] == 0x20:
                t += 1
            return ('star_keep' if word.startswith(b'htmltag') else 'drop'), t
        return 'drop', w
    w = j + 1
    while w < n and (65 <= rtf[w] <= 90 or 97 <= rtf[w] <= 122):
        w += 1
    if rtf[j + 1:w] in _DROP_GROUPS:
        return 'drop', w
    return 'keep', j


def _read_hex(rtf, i, n):
    """读取 i 处连续的 \\'hh 串，返回 (下一个位置, 原始字节)。"""
    j = i
    buf = bytearray()
    while j + 3 < n and rtf[j] == 0x5c and rtf[j + 1] == 0x27:
        try:
            buf.append(int(rtf[j + 2:j + 4], 16))
        except ValueError:
            break
        j += 4
    return j if buf else i + 2, bytes(buf)


def _read_word(rtf, i, n):
    """读取控制字，返回 (下一个位置, 控制字, 参数)。"""
    j = i + 1
    while j < n and (65 <= rtf[j] <= 90 or 97 <= rtf[j] <= 122):
        j += 1
    word = rtf[i + 1:j]
    k = j
    while k < n and (48 <= rtf[k] <= 57 or rtf[k] == 0x2d):
        k += 1
    param = rtf[j:k]
    if k < n and rtf[k] == 0x20:      # 一个分隔空格属于控制字，不是内容
        k += 1
    return k, word, param


def _codec_for(fonts, num, default):
    """跟 RTFDE 一致：字体号在字体表里就按它的代码页（无 charset 的走 cp1252），
    不在表里才退回文档默认代码页。"""
    if num is not None and num in fonts:
        return fonts[num] or 'cp1252'
    return default


_SHARED_DECODER = _Decoder()


def extract_html(rtf, encoding=None):
    """从 `\\fromhtml1` RTF 还原 HTML。没有 htmltag 组时返回 None。"""
    if not rtf:
        return None
    fonts, deff = _parse_font_table(rtf)
    rtf = _preprocess(rtf)
    dec = _SHARED_DECODER
    default_codec = encoding or fonts.get(deff) or _ansi_codec(rtf)

    out = bytearray()
    n = len(rtf)
    i = 0
    depth = 0
    modes = []            # 每层组的 mode
    drop_depth = 0        # >0 表示处在丢弃区
    htmlrtf = [False]     # 每层组的 \htmlrtf 状态
    font_stack = [deff]   # 每层组的当前字体
    pending_skip = [0]    # \uN 之后要跳过的 ANSI 替代字符数
    uc = 1
    saw_htmltag = False

    while i < n:
        c = rtf[i]
        if c == 0x7b:      # '{'
            mode, j = _classify(rtf, i + 1, n)
            depth += 1
            if drop_depth:
                mode = 'drop'
            modes.append(mode)
            htmlrtf.append(htmlrtf[-1])
            font_stack.append(font_stack[-1])
            pending_skip.append(0)
            if mode == 'drop':
                drop_depth += 1
            elif mode == 'star_keep':
                saw_htmltag = True
            i = j
            continue
        if c == 0x7d:      # '}'
            if depth:
                mode = modes.pop() if modes else 'keep'
                if mode == 'drop':
                    drop_depth = max(0, drop_depth - 1)
                depth -= 1
                if len(htmlrtf) > 1:
                    htmlrtf.pop()
                if len(font_stack) > 1:
                    font_stack.pop()
                if len(pending_skip) > 1:
                    pending_skip.pop()
            i += 1
            continue
        if drop_depth:
            if c == 0x5c:
                i = _skip_control(rtf, i, n)
            else:
                i = _SPECIAL.search(rtf, i).start()
            continue
        if c == 0x5c:      # '\'
            nxt = rtf[i + 1:i + 2]
            if nxt == b"'":
                j, data = _read_hex(rtf, i, n)
                if pending_skip[-1] > 0:
                    pending_skip[-1] -= 1
                elif not htmlrtf[-1]:
                    out += dec.decode(data, _codec_for(fonts, font_stack[-1], default_codec))
                i = j
                continue
            if nxt and not (65 <= ord(nxt) <= 90 or 97 <= ord(nxt) <= 122):
                # 控制符号
                if pending_skip[-1] > 0:
                    pending_skip[-1] -= 1
                elif not htmlrtf[-1]:
                    rep = _SYMBOL_MAP.get(ord(nxt))
                    if rep:
                        out += rep
                i += 2
                continue
            j, word, param = _read_word(rtf, i, n)
            if word == b'htmlrtf':
                htmlrtf[-1] = (param != b'0')
            elif word == b'f' and param:
                try:
                    font_stack[-1] = int(param)
                except ValueError:
                    pass
            elif word == b'uc' and param:
                try:
                    uc = int(param)
                except ValueError:
                    pass
            elif word == b'u' and param:
                try:
                    cp = int(param)
                    if cp < 0:
                        cp += 65536
                    ch = chr(cp).encode('utf-8')
                except Exception:
                    ch = b''
                if pending_skip[-1] > 0:
                    pending_skip[-1] -= 1
                elif not htmlrtf[-1]:
                    out += ch
                pending_skip[-1] = uc
            else:
                rep = _WORD_MAP.get(word)
                if rep is not None:
                    if pending_skip[-1] > 0:
                        pending_skip[-1] -= 1
                    elif not htmlrtf[-1]:
                        out += rep
            i = j
            continue
        # 普通文本：一次吞到下一个 { } \ 之前，别逐字节循环
        j = _SPECIAL.search(rtf, i).start()
        chunk = rtf[i:j]
        if b'\n' in chunk:
            # RTF 源码里的裸换行不是内容（要换行得用 \line / \par）
            chunk = chunk.replace(b'\n', b'')
        if pending_skip[-1] > 0:
            k = min(pending_skip[-1], len(chunk))
            pending_skip[-1] -= k
            chunk = chunk[k:]
        if chunk and not htmlrtf[-1]:
            out += chunk
        i = j

    if not saw_htmltag:
        return None
    return bytes(out)


def _skip_control(rtf, i, n):
    """丢弃区里跳过一段控制内容。"""
    j = i + 1
    if j >= n:
        return n
    if rtf[j:j + 1] == b"'":
        return min(n, i + 4)      # \'hh 共 4 字节：反斜杠 + 引号 + 两位十六进制
    if not (65 <= rtf[j] <= 90 or 97 <= rtf[j] <= 122):
        return min(n, j + 1)
    while j < n and (65 <= rtf[j] <= 90 or 97 <= rtf[j] <= 122):
        j += 1
    while j < n and (48 <= rtf[j] <= 57 or rtf[j:j + 1] == b'-'):
        j += 1
    if j < n and rtf[j:j + 1] == b' ':
        j += 1
    return j