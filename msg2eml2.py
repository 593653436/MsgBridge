# -*- coding: utf-8 -*-
"""
msg2eml2.py — .msg → .eml（保真版）

与第一版的关键差别：不再自己啃 CFB/RTF，改用 extract_msg（参考实现）。
它能拿到：
  · htmlBody   —— 由 RTF 里的 {\\*\\htmltag} 还原出的原始 HTML（含样式）
  · 附件 cid   —— 每个内嵌图的 Content-ID，和 HTML 里的 cid: 引用一一对应
  · header     —— PR_TRANSPORT_MESSAGE_HEADERS（原始 Date/From/To/Message-ID）

产出结构（对齐 Outlook）：
  mixed[ related[ alternative[plain, html], inline* ], attachment* ]
内嵌图走 related + Content-ID，客户端才会画在正文里，而不是列成附件。

两处工程改动（2026-11-26）：
  1. 正文优先走 fastrtf 自己拆 RTF 包裹（毫秒级），extract_msg/RTFDE 只做兜底；
  2. RTFDE 的十六进制解码补成永不抛异常 —— 之前遇到 \\'a1\\'88 这种
     GBK 不认、只有 GB18030 才认的字节，整封邮件会直接报
     "'gbk' codec can't decode byte 0xa1" 而打不开。
"""
import os
import re
import sys
import hashlib
import mimetypes
import html as _html
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.application import MIMEApplication
from email.utils import formatdate, make_msgid
from email.header import Header, decode_header, make_header

import fastrtf
import rtf_lz

try:
    import extract_msg
except ImportError:
    sys.exit('需要先安装：python -m pip install extract-msg')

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

_DECODER = fastrtf._Decoder()
_HTML_SNIFF = (b'<html', b'<body', b'<div', b'<p ', b'<p>', b'<table', b'<span')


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
    return 'gbk' if s in ('gb2312', 'gbk', 'gb18030', 'cp936') else s


def decode_html(raw, hint=None):
    """htmlBody 是 bytes；先按声明/试解码，再统一转成 utf-8 友好的 str。

    hint 是 RTF 里 \\ansicpgN 对应的代码页，用来在 HTML 自己没声明 charset
    时优先按原邮件的编码解（繁体邮件是 big5，不能一律当 gbk）。
    """
    if not raw:
        return None
    head = raw[:4096].decode('latin-1', 'ignore')
    m = re.search(r'charset=["\']?([\w\-]+)', head, re.I)
    cands = []
    if m:
        cands.append(norm_charset(m.group(1)))
    if hint:
        cands.append(hint)
    cands += ['utf-8', 'gbk', 'big5']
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
    html = re.sub(r'(<meta[^>]+charset=)["\']?[\w\-]+', r'\1utf-8', html, flags=re.I)
    return html


# ---------- 兼容处理：单个属性坏掉不该毁掉整封邮件 ----------
def _patch_rtfde():
    """让 RTFDE 的 \\'hh 解码永不抛异常。

    根因：RTFDE 把连续的 \\'hh 拼成一段字节后按字体代码页严格解码。
    现实里的邮件常出现「单独一个 0xa0（不换行空格）」或「0xa1 0x88
    （GBK 不认、GB18030 认）」这类字节，严格解码会抛
    UnicodeDecodeError: 'gbk' codec can't decode byte 0xa1 ...
    整个 htmlBody 随之失败，双击就弹“转换失败”。
    """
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


def _safe(obj, name, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _plausible_html(raw):
    if not raw or len(raw) < 32:
        return False
    head = raw[:8192].lower()
    return any(tag in head for tag in _HTML_SNIFF)


def _rtf_from_msg(msg):
    """取解压后的正文 RTF；优先用本地快速解压（快 4 倍），失败再退回库实现。"""
    compressed = _safe(msg, 'compressedRtf')
    if compressed:
        try:
            return rtf_lz.decompress(compressed)
        except Exception:
            pass
    try:
        return msg.rtfBody
    except Exception:
        return None


def _html_from_msg(msg):
    """按 保真 → 速度 的顺序取 HTML 正文。"""
    # ① PR_HTML 流：原封不动的 HTML，最快也最准
    try:
        raw = msg.getStream('__substg1.0_10130102')
    except Exception:
        raw = None
    rtf = _rtf_from_msg(msg)
    hint = None
    if rtf:
        try:
            hint = fastrtf._ansi_codec(rtf)
        except Exception:
            hint = None

    if raw:
        return raw, 'pr_html', hint

    # ② 自己拆 RTF 外衣（快 40~100 倍；输出与 RTFDE 逐字节一致）
    if rtf:
        try:
            html = fastrtf.extract_html(rtf)
        except Exception:
            html = None
        if _plausible_html(html):
            return html, 'fast_rtf', hint

    # ③ 兜底：extract_msg 自己的实现（RTFDE，慢但覆盖边角）
    _patch_rtfde()
    try:
        return msg.htmlBody, 'rtfde', hint
    except Exception:
        return None, 'none', hint


def _plain_from_msg(msg, html_text):
    """取纯文本正文；避免为了纯文本再跑一遍慢速 RTF 解封装。"""
    try:
        raw = msg.getStringStream('__substg1.0_1000')
    except Exception:
        raw = None
    if raw:
        try:
            return extract_msg.utils.inputToString(raw, 'utf-8') or ''
        except Exception:
            pass
    if html_text:
        return _html_to_text(html_text)
    try:
        return msg.body or ''
    except Exception:
        return ''


def _html_to_text(html_text):
    """从 HTML 粗略还原纯文本（只作为 alternative 里的备选部分）。"""
    t = re.sub(r'(?is)<(script|style).*?</\1>', ' ', html_text)
    t = re.sub(r'(?i)<br\s*/?>', '\n', t)
    t = re.sub(r'(?i)</p>', '\n', t)
    t = re.sub(r'(?s)<[^>]+>', ' ', t)
    t = _html.unescape(t)
    t = re.sub(r'[ \t\u00a0]+', ' ', t)
    t = re.sub(r'\n\s*\n\s*\n+', '\n\n', t)
    return t.strip()


def build(src, outdir=None, subject_override=None):
    msg = extract_msg.openMsg(src)
    try:
        raw_html, html_src, hint = _html_from_msg(msg)
        html = decode_html(raw_html, hint) if raw_html else None
        plain = _plain_from_msg(msg, html)

        # ---- 头 ----
        hdr = _safe(msg, 'header')

        def pick(name, fallback):
            if hdr is not None:
                try:
                    v = hdr.get(name)
                except Exception:
                    v = None
                if v:
                    return str(v).replace('\r', ' ').replace('\n', ' ')
            return fallback

        date_obj = _safe(msg, 'date')
        subject = (subject_override or pick('Subject', _safe(msg, 'subject'))
                   or '(无主题)')
        date_h = pick('Date', None)
        if not date_h and date_obj:
            try:
                date_h = formatdate(date_obj.timestamp(), localtime=True)
            except Exception:
                date_h = None

        outer = MIMEMultipart('mixed')

        # ---- 正文：related(alternative(plain, html) + inline) ----
        inline_used = set()
        cids_in_html = set()
        if html:
            cids_in_html = set(re.findall(r'cid:([^"\'\s>\)]+)', html))

        rel = MIMEMultipart('related')
        alt = MIMEMultipart('alternative')
        if plain:
            alt.attach(MIMEText(plain, 'plain', 'utf-8'))
        if html:
            alt.attach(MIMEText(rewrite_charset(html), 'html', 'utf-8'))
        if not plain and not html:
            alt.attach(MIMEText('（此邮件无正文）', 'plain', 'utf-8'))
        rel.attach(alt)

        plain_atts = []
        skipped_atts = 0
        for att in (_safe(msg, 'attachments', None) or []):
            try:
                data = att.data
                if not isinstance(data, (bytes, bytearray)):
                    continue
                data = bytes(data)
                cid = (_safe(att, 'cid', '') or '').strip().strip('<>')
                name = (_safe(att, 'longFilename') or _safe(att, 'shortFilename')
                        or 'attachment')
                mime, ext = sniff(data, name)
            except Exception:
                skipped_atts += 1
                continue
            if cid and cid in cids_in_html:
                part = MIMEImage(data, _subtype=mime.split('/', 1)[1]) if mime.startswith('image/') \
                    else MIMEApplication(data, _subtype=mime.split('/', 1)[1])
                part.add_header('Content-ID', '<%s>' % cid)
                part.add_header('Content-Disposition', 'inline', filename=name)
                rel.attach(part)
                inline_used.add(cid)
            else:
                plain_atts.append((name, mime, data))

        outer.attach(rel)
        for name, mime, data in plain_atts:
            maintype, _, subtype = mime.partition('/')
            if maintype == 'text':
                part = MIMEText(data.decode('utf-8', 'replace'), subtype or 'plain', 'utf-8')
            elif maintype == 'image':
                part = MIMEImage(data, _subtype=subtype or 'octet-stream')
            else:
                part = MIMEApplication(data, _subtype=subtype or 'octet-stream')
            part.add_header('Content-Disposition', 'attachment', filename=name)
            outer.attach(part)

        # ---- 头落实 ----
        set_hdr(outer, 'Subject', subject)
        sender = pick('From', None) or str(_safe(msg, 'sender', '') or '')
        if sender:
            set_hdr(outer, 'From', sender)
        for fld, attr in (('To', 'to'), ('Cc', 'cc')):
            v = pick(fld, None) or str(_safe(msg, attr, '') or '')
            if v:
                outer[fld] = v.replace('\r', ' ').replace('\n', ' ')
        if date_h:
            outer['Date'] = date_h
        mid = pick('Message-ID', None) or _safe(msg, 'messageId')
        outer['Message-ID'] = mid if mid else make_msgid(domain='msgbridge.local')
        for fld in ('Reply-To', 'In-Reply-To', 'References'):
            v = pick(fld, None)
            if v:
                outer[fld] = v

        outdir = outdir or os.path.join(os.path.dirname(os.path.abspath(src)), 'eml_out')
        os.makedirs(outdir, exist_ok=True)
        stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', '_', dec_text(subject))[:60].strip() or 'message'
        h = hashlib.sha1(os.path.abspath(src).encode('utf-8')).hexdigest()[:8]
        dst = os.path.join(outdir, '%s_%s.eml' % (stem, h))
        with open(dst, 'wb') as f:
            f.write(outer.as_bytes())

        info = {
            'eml': dst,
            'html': bool(html),
            'html_kb': (len(html.encode('utf-8')) // 1024) if html else 0,
            'inline': len(inline_used),
            'atts': len(plain_atts),
            'skipped_atts': skipped_atts,
            'html_src': html_src,
            'size_kb': os.path.getsize(dst) // 1024,
        }
        return info
    finally:
        try:
            msg.close()
        except Exception:
            pass


if __name__ == '__main__':
    for p in sys.argv[1:]:
        r = build(p)
        print('OK %(eml)s  html=%(html)s %(html_kb)sKB inline=%(inline)d att=%(atts)d %(size_kb)sKB' % r)