# -*- coding: utf-8 -*-
"""从 exe 里导出多尺寸 .ico（PE 资源 RT_GROUP_ICON → ICONDIR）。"""
import ctypes
import struct
import sys
from ctypes import wintypes as w

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
RT_ICON, RT_GROUP_ICON = 3, 14
LOAD_LIBRARY_AS_DATAFILE = 0x0002
LOAD_LIBRARY_AS_IMAGE_RESOURCE = 0x0020

k32.LoadLibraryExW.restype = w.HMODULE
k32.LoadLibraryExW.argtypes = [w.LPCWSTR, w.HANDLE, w.DWORD]
k32.FindResourceW.restype = w.HANDLE
k32.FindResourceW.argtypes = [w.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
k32.LoadResource.restype = w.HANDLE
k32.LoadResource.argtypes = [w.HMODULE, w.HANDLE]
k32.LockResource.restype = ctypes.c_void_p
k32.LockResource.argtypes = [w.HANDLE]
k32.SizeofResource.restype = w.DWORD
k32.SizeofResource.argtypes = [w.HMODULE, w.HANDLE]
k32.FreeLibrary.argtypes = [w.HMODULE]

MAX_RES = 4 * 1024 * 1024


def res_bytes(hmod, typ, rid):
    hr = k32.FindResourceW(hmod, ctypes.c_void_p(rid), ctypes.c_void_p(typ))
    if not hr:
        return None
    hs = k32.LoadResource(hmod, hr)
    if not hs:
        return None
    size = k32.SizeofResource(hmod, hr)
    if not size or size > MAX_RES:
        return None
    p = k32.LockResource(hs)
    if not p:
        return None
    return ctypes.string_at(p, size)


def parse_group(blob):
    if len(blob) < 6:
        return []
    rsv, typ, count = struct.unpack_from('<HHH', blob, 0)
    if typ != 1 or count == 0 or count > 64:
        return []
    if 6 + 14 * count > len(blob):
        return []
    out = []
    for i in range(count):
        wd, ht, cc, _r, planes, bits, size, nid = struct.unpack_from('<BBBBHHIH', blob, 6 + 14 * i)
        out.append({'w': wd or 256, 'h': ht or 256, 'cc': cc, 'planes': planes,
                    'bits': bits, 'size': size, 'id': nid})
    return out


def extract(exe, out_ico):
    hmod = k32.LoadLibraryExW(exe, None,
                              LOAD_LIBRARY_AS_DATAFILE | LOAD_LIBRARY_AS_IMAGE_RESOURCE)
    if not hmod:
        raise SystemExit('打不开 %s (err=%s)' % (exe, ctypes.get_last_error()))
    try:
        best = None
        for gid in range(1, 601):
            blob = res_bytes(hmod, RT_GROUP_ICON, gid)
            if not blob:
                continue
            ents = parse_group(blob)
            if not ents:
                continue
            score = max(e['w'] * e['h'] for e in ents)
            if best is None or score > best[0]:
                best = (score, gid, ents)
        if not best:
            raise SystemExit('这个 exe 里找不到图标组')
        score, gid, ents = best
        print('选中图标组 id=%s，%d 个尺寸：%s' % (
            gid, len(ents), ', '.join('%dx%d/%db' % (e['w'], e['h'], e['bits']) for e in ents)))

        picked = []
        for e in ents:
            data = res_bytes(hmod, RT_ICON, e['id'])
            if data:
                picked.append((e, data))
        if not picked:
            raise SystemExit('图标位图读不出来')
        picked.sort(key=lambda x: x[0]['w'] * x[0]['h'])

        head = struct.pack('<HHH', 0, 1, len(picked))
        offset = 6 + 16 * len(picked)
        entries = b''
        body = b''
        for e, data in picked:
            entries += struct.pack('<BBBBHHII',
                                   e['w'] if e['w'] < 256 else 0,
                                   e['h'] if e['h'] < 256 else 0,
                                   e['cc'], 0, e['planes'], e['bits'],
                                   len(data), offset + len(body))
            body += data
        with open(out_ico, 'wb') as f:
            f.write(head + entries + body)
        print('已写出 %s（%.1f KB）' % (out_ico, (len(head) + len(entries) + len(body)) / 1024))
        for e, data in picked:
            kind = 'PNG' if data[:8] == bytes.fromhex('89504e470d0a1a0a') else 'DIB'
            print('   %3dx%-3d %s %d bytes' % (e['w'], e['h'], kind, len(data)))
    finally:
        k32.FreeLibrary(hmod)


if __name__ == '__main__':
    src = sys.argv[1] if len(sys.argv) > 1 else r'C:\Foxmail\Foxmail.exe'
    dst = sys.argv[2] if len(sys.argv) > 2 else r'C:\Users\ssh\DSH\msgbridge\foxmail.ico'
    extract(src, dst)
