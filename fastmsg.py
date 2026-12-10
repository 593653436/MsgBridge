# -*- coding: utf-8 -*-
"""
fastmsg.py — 基于纯 olefile 的轻量级 .msg (MS-OXMSG / CFB) 读取器。

为什么需要它
------------
extract_msg 顶层导入连带加载 RTFDE / lark / bs4 / lxml / tzlocal / ebcdic 等重库，
冷导入耗时 250~600 ms（老机更久），且 openMsg() 会把嵌套附件、命名属性与时区全部
实例化。MsgBridge 实际只需要少数 MAPI 流与附件二进制。

本模块只依赖极轻量的 olefile（导入 ~10 ms），按需读取流与属性：
  - __properties_version1.0 → 代码页 (PR_INTERNET_CPID / PR_MESSAGE_CODEPAGE) 与时间戳
  - __substg1.0_007D*       → PR_TRANSPORT_MESSAGE_HEADERS（原始邮件头）
  - __substg1.0_1013*       → PR_HTML（存在时直接返回，不再解压 RTF）
  - __substg1.0_10090102    → PR_RTF_COMPRESSED
  - __substg1.0_1000*       → PR_BODY（纯文本正文）
  - __attach_version1.0_#*  → 二进制附件与 Content-ID（跳过嵌套对象，不递归展开）
  - __recip_version1.0_#*   → 无原始邮件头时回退提取 To/Cc
"""
import struct
from datetime import datetime, timezone
from email.parser import HeaderParser

import olefile

# Windows Code Page -> Python codec
_CP_MAP = {
    874: 'cp874',
    932: 'cp932',
    936: 'gb18030',
    949: 'cp949',
    950: 'cp950',
    1250: 'cp1250',
    1251: 'cp1251',
    1252: 'cp1252',
    1253: 'cp1253',
    1254: 'cp1254',
    1255: 'cp1255',
    1256: 'cp1256',
    1257: 'cp1257',
    1258: 'cp1258',
    1361: 'cp1361',
    10000: 'mac_roman',
    20127: 'ascii',
    20936: 'gb18030',
    28591: 'iso-8859-1',
    54936: 'gb18030',
    65001: 'utf-8',
}

_FILETIME_EPOCH_DIFF = 116444736000000000  # 1601-01-01 -> 1970-01-01 (100ns ticks)


def _cp_to_codec(cp):
    if not cp:
        return None
    c = _CP_MAP.get(cp)
    if c:
        return c
    try:
        name = 'cp%d' % cp
        b'a'.decode(name)
        return name
    except LookupError:
        return None


def _filetime_to_dt(ft):
    if not ft or ft <= _FILETIME_EPOCH_DIFF:
        return None
    try:
        ts = (ft - _FILETIME_EPOCH_DIFF) / 10_000_000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_props_stream(data, header_size):
    """解析 __properties_version1.0 中的固定长度属性 -> {prop_tag: raw_8bytes}。"""
    out = {}
    n = len(data)
    off = header_size
    while off + 16 <= n:
        tag = struct.unpack_from('<I', data, off)[0]
        out[tag] = data[off + 8:off + 16]
        off += 16
    return out


class FastMsg(object):
    """轻量只读 .msg 视图，支持上下文管理。"""

    def __init__(self, path):
        self.ole = olefile.OleFileIO(path)
        self._streams = set()
        self._attach_dirs = set()
        self._recip_dirs = set()
        for entry in self.ole.listdir(streams=True, storages=False):
            t = tuple(entry)
            self._streams.add(t)
            top = entry[0]
            if top.startswith('__attach_version1.0_#'):
                self._attach_dirs.add(top)
            elif top.startswith('__recip_version1.0_#'):
                self._recip_dirs.add(top)

        self._props = {}
        raw_props = self.read_stream(('__properties_version1.0',))
        if raw_props and len(raw_props) >= 32:
            self._props = _parse_props_stream(raw_props, 32)

        self.internet_cpid = self._prop_u32(0x3FDE0003)
        self.message_cp = self._prop_u32(0x3FFD0003)
        self.internet_codec = _cp_to_codec(self.internet_cpid) or _cp_to_codec(self.message_cp)
        self.string_codec = _cp_to_codec(self.message_cp) or self.internet_codec or 'cp1252'
        self._header_parsed = False
        self._header_obj = None

    def close(self):
        try:
            self.ole.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def _prop_u32(self, tag):
        v = self._props.get(tag)
        if not v:
            return None
        return struct.unpack_from('<I', v, 0)[0]

    def _prop_u64(self, tag):
        v = self._props.get(tag)
        if not v:
            return None
        return struct.unpack_from('<Q', v, 0)[0]

    def read_stream(self, path_tuple):
        if path_tuple not in self._streams:
            return None
        with self.ole.openstream(list(path_tuple)) as f:
            return f.read()

    def _decode_str8(self, raw):
        if not raw:
            return ''
        for enc in (self.string_codec, 'gb18030', 'utf-8', 'cp1252'):
            if not enc:
                continue
            try:
                return raw.decode(enc).rstrip('\x00')
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode('cp1252', 'replace').rstrip('\x00')

    def read_str(self, prop_hex, prefix=()):
        p_uni = prefix + ('__substg1.0_%s001F' % prop_hex,)
        if p_uni in self._streams:
            raw = self.read_stream(p_uni)
            if raw is not None:
                return raw.decode('utf-16-le', 'replace').rstrip('\x00')
        p_ansi = prefix + ('__substg1.0_%s001E' % prop_hex,)
        if p_ansi in self._streams:
            raw = self.read_stream(p_ansi)
            if raw is not None:
                return self._decode_str8(raw)
        return None

    def read_bin(self, prop_hex, prefix=()):
        p = prefix + ('__substg1.0_%s0102' % prop_hex,)
        if p in self._streams:
            return self.read_stream(p)
        return None

    @property
    def header(self):
        if not self._header_parsed:
            self._header_parsed = True
            raw = self.read_str('007D')
            if raw:
                try:
                    self._header_obj = HeaderParser().parsestr(raw)
                except Exception:
                    self._header_obj = None
        return self._header_obj

    @property
    def subject(self):
        return self.read_str('0037') or ''

    @property
    def message_id(self):
        return self.read_str('1035')

    @property
    def date(self):
        ft = self._prop_u64(0x0E060040) or self._prop_u64(0x00390040)
        return _filetime_to_dt(ft)

    @property
    def sender(self):
        name = (self.read_str('0C1A') or '').strip()
        email = (self.read_str('5D01') or self.read_str('0C1F') or '').strip()
        if email and '@' in email:
            if name and name.lower() != email.lower():
                return '%s <%s>' % (name, email)
            return email
        return name or email

    def _recip_list(self, want_type):
        res = []
        for d in sorted(self._recip_dirs):
            raw_p = self.read_stream((d, '__properties_version1.0'))
            rtype = None
            if raw_p and len(raw_p) >= 8:
                props = _parse_props_stream(raw_p, 8)
                v = props.get(0x0C150003)
                if v:
                    rtype = struct.unpack_from('<I', v, 0)[0]
            if rtype != want_type:
                continue
            name = (self.read_str('3001', (d,)) or '').strip()
            addr = (self.read_str('39FE', (d,)) or self.read_str('3003', (d,)) or '').strip()
            if addr and '@' in addr:
                if name and name.lower() != addr.lower():
                    res.append('%s <%s>' % (name, addr))
                else:
                    res.append(addr)
            elif name:
                res.append(name)
        return ', '.join(res)

    @property
    def to(self):
        v = self._recip_list(1)
        return v if v else (self.read_str('0E04') or '')

    @property
    def cc(self):
        v = self._recip_list(2)
        return v if v else (self.read_str('0E03') or '')

    @property
    def pr_html(self):
        raw = self.read_bin('1013')
        if raw:
            return raw
        s = self.read_str('1013')
        if s:
            return s.encode('utf-8')
        return None

    @property
    def compressed_rtf(self):
        return self.read_bin('1009')

    @property
    def plain_body(self):
        return self.read_str('1000')

    def iter_attachments(self):
        """按附件目录序号产出 (name, cid, data_bytes)。跳过非二进制嵌套对象。"""
        for d in sorted(self._attach_dirs):
            p_bin = (d, '__substg1.0_37010102')
            if p_bin not in self._streams:
                continue
            data = self.read_stream(p_bin)
            if not data:
                continue
            cid = (self.read_str('3712', (d,)) or '').strip().strip('<>')
            name = (self.read_str('3707', (d,))
                    or self.read_str('3704', (d,))
                    or self.read_str('3001', (d,))
                    or 'attachment')
            yield name, cid, data
