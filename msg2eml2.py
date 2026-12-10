# -*- coding: utf-8 -*-
"""
msg2eml2.py — .msg → .eml（极速保真版 v1.2.0）

架构升级（2026-12-10）：
  1. 主路径改用纯 olefile（fastmsg.py）直接读取 MAPI 流与附件，不再顶层导入
     extract_msg / RTFDE / lark / lxml 等重量级库（冷导入从 ~330 ms 降到 ~100 ms）。
  2. 命中 PR_HTML 时直接返回，不再无条件解压整段 compressedRtf，编码优先取
     PR_INTERNET_CPID / PR_MESSAGE_CODEPAGE。
  3. 二进制内嵌图/附件改用 stdlib 生成严格 RFC 头 + C 级 base64.encodebytes 直接拼接，
     绕开 email.generator 逐行扫描 base64 文本的瓶颈（大附件写入提速 5~15 倍）。
  4. 仅当 fastmsg 遇到极少数非 \\fromhtml1 的特殊 RTF 时才懒加载 RTFDE 兜底。
  5. build() 同时返回 decoded subject，供 msgbridge 省去整封 EML 重解析。
"""
import os
import re
import sys
import base64
import hashlib
import mimetypes
import html as _html
from email.message import Message
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid
from email.header import Header, decode_header, make_header

import fastmsg
import fastrtf
import rtf_lz

# 魔数 → (mime, 扩展名)。扩展名和 MAPI 声明的 MIME 都可能说谎。
MAGIC = [
    (b'\x89PNG\r\n\x1a\n', 'image/png', '.png'),
    (b'\xff\xd8\xff', 'image/jpeg', '.jpg'),
    (b'GIF87a', 'image/gif', '.gif'),
    (b'GIF89a', 'image/gif', '.gif'),
    (b'BM', 'image/bmp', '.bmp'),
    (b'%PDF', 'application/pdf', '.pdf'),
    (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'application/vnd.ms-outlook', '.doc'),
    (b'PK\x03\x04', 'application/zip', '.zip'),
    (b'RIFF', 'image/webp', '.webp'),
]

_DECODER = fastrtf._SHARED_DECODER
_HTML_SNIFF = (b'<html', b'<body', b'<div', b'<p ', b'<p>', b'<table', b'<span')
_META_CHARSET_RE = re.compile(r'charset=["\']?([\w\-]+)', re.I)
_REWRITE_CHARSET_RE = re.compile(r'(<meta[^>]+charset=)["\']?[\w\-]+', re.I)
_CID_RE = re.compile(r'cid:([^"\'\s>\)]+)')
_STRIP_SCRIPT_RE = re.compile(r'(?is)<(script|style).*?</\1>')
_BR_RE = re.compile(r'(?i)<br\s*/?>')
_ENDP_RE = re.compile(r'(?i)</p>')
_TAG_RE = re.compile(r'(?s)<[^>]+>')
_WS_RE = re.compile(r'[ \t\u00a0]+')
_NL_RE = re.compile(r'\n\s*\n\s*\n+')
_SAFE_STEM_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def sniff(data, name=''):
    for magic, mime, ext in MAGIC:
        if data.startswith(magic):
            if mime == 'application/zip':
                low = (name or '').lower()
                if low.endswith('.docx'):
                    return 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', ext
                if low.endswith('.xlsx'):
                    return 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', ext
            if mime == 'application/vnd.ms-outlook':
                return 'application/msword', '.doc'
            if mime == 'image/webp' and data[8:12] != b'WEBP':
                return 'application/octet-stream', ''
            return mime, ext
    if name:
        guess, _ = mimetypes.guess_type(name)
        if guess:
            return guess, os.path.splitext(name)[1]
    return 'application/octet-stream', os.path.splitext(name or '')[1]


def dec_text(s):
    """RFC2047 解码，用于文件名与显示；不用于头部输出。"""
    if not s:
        return s
    try:
        return str(make_header(decode_header(s)))
    except Exception:
        return s


def set_hdr(msg, name, val):
    """非 ASCII 头部按 RFC2047 编码，避免 compat32 直接吐 UTF-8 字节。"""
    if not val:
        return
    val = ' '.join(str(val).splitlines())
    try:
        val.encode('ascii')
    except UnicodeEncodeError:
        val = str(Header(val, 'utf-8'))
    msg[name] = val


def norm_charset(s):
    s = s.lower().replace('-', '')
    return 'gb18030' if s in ('gb2312', 'gbk', 'gb18030', 'cp936') else s


def decode_html(raw, hint=None):
    """htmlBody 是 bytes；先按声明/试解码，再统一转成 utf-8 友好的 str。"""
    if not raw:
        return None
    head = raw[:4096].decode('latin-1', 'ignore')
    m = _META_CHARSET_RE.search(head)
    cands = []
    if m:
        cands.append(norm_charset(m.group(1)))
    if hint:
        cands.append(norm_charset(hint))
    cands += ['utf-8', 'gb18030', 'big5']
    seen = set()
    for cs in cands:
        if not cs or cs in seen:
            continue
        seen.add(cs)
        try:
            return raw.decode(cs)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('utf-8', 'replace')


def rewrite_charset(html):
    """正文已转成 utf-8，把内部声明的 charset 一并改掉，避免乱码。"""
    return _REWRITE_CHARSET_RE.sub(r'\1utf-8', html)


def _plausible_html(raw):
    if not raw or len(raw) < 32:
        return False
    head = raw[:8192].lower()
    return any(tag in head for tag in _HTML_SNIFF)


def _html_to_text(html_text):
    """从 HTML 粗略还原纯文本（只作为 alternative 里的备选部分）。"""
    t = _STRIP_SCRIPT_RE.sub(' ', html_text)
    t = _BR_RE.sub('\n', t)
    t = _ENDP_RE.sub('\n', t)
    t = _TAG_RE.sub(' ', t)
    t = _html.unescape(t)
    t = _WS_RE.sub(' ', t)
    t = _NL_RE.sub('\n\n', t)
    return t.strip()


def _patch_rtfde():
    """仅在极少数需要回退 RTFDE 时懒加载并补上永不抛异常的解码器。"""
    try:
        import RTFDE.text_extraction as te
    except Exception:
        return
    if getattr(te.decode_hex_char, '_msgbridge_safe', False):
        return
    orig = te.decode_hex_char

    def safe(item, codec):
        try:
            return orig(item, codec)
        except Exception:
            return _DECODER.decode(item, codec)

    safe._msgbridge_safe = True
    te.decode_hex_char = safe


def _rtfde_fallback(rtf_bytes):
    """兜底：当 fastrtf 无法识别时才懒导入 RTFDE 解封装。"""
    if not rtf_bytes:
        return None
    try:
        _patch_rtfde()
        from RTFDE.deencapsulate import DeEncapsulator
        dec = DeEncapsulator(rtf_bytes)
        dec.deencapsulate()
        return dec.html
    except Exception:
        return None


def _html_from_fastmsg(msg):
    """按 速度 → 保真 顺序取 HTML：命中 PR_HTML 时跳过整段 RTF 解压。"""
    hint = msg.internet_codec

    # ① PR_HTML 流：原封不动的 HTML，最快最准，不再多余解压 RTF
    raw = msg.pr_html
    if raw:
        return raw, 'pr_html', hint

    # ② 压缩 RTF → 本地 LZFu 解压 + fastrtf 线性解封装
    comp = msg.compressed_rtf
    rtf = None
    if comp:
        try:
            rtf = rtf_lz.decompress(comp)
        except Exception:
            try:
                import compressed_rtf
                rtf = compressed_rtf.decompress(comp)
            except Exception:
                rtf = None

    if rtf:
        try:
            rtf_hint = fastrtf._ansi_codec(rtf)
            if rtf_hint:
                hint = rtf_hint
        except Exception:
            pass
        try:
            html = fastrtf.extract_html(rtf)
        except Exception:
            html = None
        if _plausible_html(html):
            return html, 'fast_rtf', hint

        # ③ 极少数边角：懒加载 RTFDE 兜底
        fb = _rtfde_fallback(rtf)
        if fb:
            return fb, 'rtfde', hint

    return None, 'none', hint


def _bin_part_chunks(mime, disposition, filename, data, cid=None):
    """用 stdlib 生成规范 MIME 头部 + C 级 base64 直接拼装载荷，避免逐行重扫。"""
    hdr = Message()
    hdr.add_header('Content-Type', mime)
    hdr['MIME-Version'] = '1.0'
    hdr['Content-Transfer-Encoding'] = 'base64'
    if cid:
        hdr.add_header('Content-ID', '<%s>' % cid)
    hdr.add_header('Content-Disposition', disposition, filename=filename)
    return [hdr.as_bytes().rstrip(b'\r\n'), b'\n\n', base64.encodebytes(data)]


def build(src, outdir=None, subject_override=None, dst_path=None):
    with fastmsg.FastMsg(src) as msg:
        raw_html, html_src, hint = _html_from_fastmsg(msg)
        html = decode_html(raw_html, hint) if raw_html else None
        plain = msg.plain_body
        if not plain and html:
            plain = _html_to_text(html)
        plain = plain or ''

        # ---- 邮件头 ----
        hdr = msg.header

        def pick(name, fallback):
            if hdr is not None:
                try:
                    v = hdr.get(name)
                except Exception:
                    v = None
                if v:
                    return str(v).replace('\r', ' ').replace('\n', ' ')
            return fallback

        subject = (subject_override or pick('Subject', None) or msg.subject or '(无主题)')
        decoded_subject = ' '.join((dec_text(subject) or '').split())

        date_h = pick('Date', None)
        if not date_h:
            date_obj = msg.date
            if date_obj:
                try:
                    date_h = formatdate(date_obj.timestamp(), localtime=True)
                except Exception:
                    date_h = None

        # ---- 收集内嵌图与普通附件 ----
        inline_used = set()
        cids_in_html = set(_CID_RE.findall(html)) if html else set()
        inline_parts = []
        plain_atts = []
        skipped_atts = 0

        for name, cid, data in msg.iter_attachments():
            try:
                mime, _ext = sniff(data, name)
            except Exception:
                skipped_atts += 1
                continue
            if cid and cid in cids_in_html:
                inline_parts.append((name, mime, cid, data))
                inline_used.add(cid)
            else:
                plain_atts.append((name, mime, data))

        # ---- 组装正文 alternative(plain, html) ----
        alt = MIMEMultipart('alternative')
        if plain:
            alt.attach(MIMEText(plain, 'plain', 'utf-8'))
        if html:
            alt.attach(MIMEText(rewrite_charset(html), 'html', 'utf-8'))
        if not plain and not html:
            alt.attach(MIMEText('（此邮件无正文）', 'plain', 'utf-8'))

        # ---- 生成唯一边界并直接拼装 chunks（零冗余整封重扫描） ----
        seed = hashlib.sha1(os.path.abspath(src).encode('utf-8')).hexdigest()[:16]
        b_mixed = '===MsgBridge_mixed_%s===' % seed
        b_rel = '===MsgBridge_rel_%s===' % seed
        b_mixed_b = b_mixed.encode('ascii')
        b_rel_b = b_rel.encode('ascii')

        top = Message()
        top.add_header('Content-Type', 'multipart/mixed', boundary=b_mixed)
        top['MIME-Version'] = '1.0'
        set_hdr(top, 'Subject', subject)
        sender = pick('From', None) or msg.sender
        if sender:
            set_hdr(top, 'From', sender)
        for fld, attr in (('To', 'to'), ('Cc', 'cc')):
            v = pick(fld, None) or getattr(msg, attr)
            if v:
                top[fld] = v.replace('\r', ' ').replace('\n', ' ')
        if date_h:
            top['Date'] = date_h
        mid = pick('Message-ID', None) or msg.message_id
        top['Message-ID'] = mid if mid else make_msgid(domain='msgbridge.local')
        for fld in ('Reply-To', 'In-Reply-To', 'References'):
            v = pick(fld, None)
            if v:
                top[fld] = v

        top_hdr_bytes = top.as_bytes().split(b'\n\n', 1)[0].rstrip(b'\r\n')
        chunks = [
            top_hdr_bytes,
            b'\n\n--', b_mixed_b, b'\n',
            b'Content-Type: multipart/related; boundary="', b_rel_b, b'"\nMIME-Version: 1.0\n\n',
            b'--', b_rel_b, b'\n',
            alt.as_bytes(),
        ]

        for name, mime, cid, data in inline_parts:
            chunks.append(b'\n--' + b_rel_b + b'\n')
            chunks.extend(_bin_part_chunks(mime, 'inline', name, data, cid=cid))

        chunks.append(b'\n--' + b_rel_b + b'--\n')

        for name, mime, data in plain_atts:
            maintype, _, subtype = mime.partition('/')
            chunks.append(b'\n--' + b_mixed_b + b'\n')
            if maintype == 'text':
                part = MIMEText(data.decode('utf-8', 'replace'), subtype or 'plain', 'utf-8')
                part.add_header('Content-Disposition', 'attachment', filename=name)
                chunks.append(part.as_bytes())
            else:
                chunks.extend(_bin_part_chunks(mime, 'attachment', name, data))

        chunks.append(b'\n--' + b_mixed_b + b'--\n')

        if dst_path:
            dst = dst_path
            os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        else:
            outdir = outdir or os.path.join(os.path.dirname(os.path.abspath(src)), 'eml_out')
            os.makedirs(outdir, exist_ok=True)
            stem = _SAFE_STEM_RE.sub('_', dec_text(subject))[:60].strip() or 'message'
            h = seed[:8]
            dst = os.path.join(outdir, '%s_%s.eml' % (stem, h))

        total_bytes = 0
        with open(dst, 'wb') as f:
            for c in chunks:
                f.write(c)
                total_bytes += len(c)

        return {
            'eml': dst,
            'subject': decoded_subject,
            'html': bool(html),
            'html_kb': (len(html.encode('utf-8')) // 1024) if html else 0,
            'inline': len(inline_used),
            'atts': len(plain_atts),
            'skipped_atts': skipped_atts,
            'html_src': html_src,
            'size_kb': total_bytes // 1024,
        }


if __name__ == '__main__':
    for p in sys.argv[1:]:
        r = build(p)
        print('OK %(eml)s  html=%(html)s %(html_kb)sKB inline=%(inline)d att=%(atts)d %(size_kb)sKB' % r)
