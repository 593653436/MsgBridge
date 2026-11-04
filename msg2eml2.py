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
"""
import os
import re
import sys
import hashlib
import mimetypes
from email.message import EmailMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.application import MIMEApplication
from email.utils import formatdate, make_msgid
from email.header import Header, decode_header, make_header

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


def decode_html(raw):
    """htmlBody 是 bytes；先按声明/试解码，再统一转成 utf-8 友好的 str。"""
    if not raw:
        return None
    head = raw[:2048].decode('latin-1', 'ignore')
    m = re.search(r'charset=["\']?([\w\-]+)', head, re.I)
    cands = []
    if m:
        cands.append(norm_charset(m.group(1)))
    cands += ['utf-8', 'gbk']
    for cs in cands:
        try:
            return raw.decode(cs)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('utf-8', 'replace')


def rewrite_charset(html):
    """正文已转成 utf-8，把内部声明的 charset 一并改掉，避免乱码。"""
    html = re.sub(r'(<meta[^>]+charset=)["\']?[\w\-]+', r'\1utf-8', html, flags=re.I)
    return html


def build(src, outdir=None, subject_override=None):
    msg = extract_msg.openMsg(src)
    try:
        html = decode_html(msg.htmlBody)
        plain = msg.body or ''

        # ---- 头 ----
        hdr = msg.header if isinstance(getattr(msg, 'header', None), object) else None
        def pick(name, fallback):
            if hdr is not None:
                v = hdr.get(name)
                if v:
                    return str(v).replace('\r', ' ').replace('\n', ' ')
            return fallback

        subject = subject_override or pick('Subject', msg.subject) or '(无主题)'
        date_h = pick('Date', None)
        date_h = date_h or (formatdate(msg.date.timestamp(), localtime=True) if msg.date else None)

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
        for att in msg.attachments:
            data = att.data
            if not isinstance(data, (bytes, bytearray)):
                continue
            data = bytes(data)
            cid = (att.cid or '').strip().strip('<>')
            name = att.longFilename or att.shortFilename or 'attachment'
            mime, ext = sniff(data, name)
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
        sender = pick('From', None) or (str(msg.sender) if msg.sender else '')
        if sender:
            set_hdr(outer, 'From', sender)
        for fld, attr in (('To', 'to'), ('Cc', 'cc')):
            v = pick(fld, None) or (str(getattr(msg, attr, '') or ''))
            if v:
                outer[fld] = v.replace('\r', ' ').replace('\n', ' ')
        if date_h:
            outer['Date'] = date_h
        mid = pick('Message-ID', None) or getattr(msg, 'messageId', None)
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
            'size_kb': os.path.getsize(dst) // 1024,
        }
        return info
    finally:
        msg.close()


if __name__ == '__main__':
    for p in sys.argv[1:]:
        r = build(p, outdir=sys.argv[0] and r'C:\Users\ssh\DSH\msgcheck\eml2')
        print('OK %(eml)s  html=%(html)s %(html_kb)sKB inline=%(inline)d att=%(atts)d %(size_kb)sKB' % r)
