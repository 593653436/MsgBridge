# -*- coding: utf-8 -*-
"""生成 MsgBridge 自己的图标（不涉及任何第三方素材）。

构图：深蓝圆角方块 + 白色信封 + 右下角折角，暗示「邮件 → 转化 → 新文件」。
先在 1024 画布上画，再逐尺寸 LANCZOS 缩放，保证 16px 也干净。
"""
import os
import sys
from PIL import Image, ImageDraw

S = 1024
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

BG_TOP = (46, 108, 240)      # #2E6CF0
BG_BOTTOM = (24, 58, 179)    # #183AB3
WHITE = (255, 255, 255)
FOLD = (205, 222, 255)


def vertical_gradient(size, top, bottom):
    img = Image.new('RGB', (1, size))
    px = img.load()
    for y in range(size):
        t = y / max(1, size - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return img.resize((size, size))


def rounded_mask(size, radius):
    m = Image.new('L', (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def build():
    base = vertical_gradient(S, BG_TOP, BG_BOTTOM).convert('RGBA')
    base.putalpha(rounded_mask(S, int(S * 0.22)))

    d = ImageDraw.Draw(base)

    # 信封主体
    left, top, right, bottom = int(S * 0.17), int(S * 0.26), int(S * 0.83), int(S * 0.72)
    r = int(S * 0.05)
    d.rounded_rectangle([left, top, right, bottom], radius=r, fill=WHITE)

    # 信封折口（用背景色挖出 V 形，小尺寸下仍然读得出是信封）
    flap_w = int(S * 0.055)
    d.line([(left + r * 0.4, top + flap_w), (S // 2, int(S * 0.55))], fill=BG_BOTTOM + (255,), width=flap_w)
    d.line([(right - r * 0.4, top + flap_w), (S // 2, int(S * 0.55))], fill=BG_BOTTOM + (255,), width=flap_w)

    # 右下折角：一小块更浅的白，暗示「文件」
    fw = int(S * 0.20)
    fold = [(right, bottom - fw), (right, bottom), (right - fw, bottom)]
    d.polygon(fold, fill=FOLD)

    # 细描边，避免浅色背景上糊掉
    d.rounded_rectangle([left, top, right, bottom], radius=r,
                        outline=BG_BOTTOM + (255,), width=int(S * 0.012))

    return base


def main():
    master = build()
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = []
    for s in sizes:
        f = master.resize((s, s), Image.LANCZOS)
        frames.append(f)
        f.save(os.path.join(OUT_DIR, 'preview_%d.png' % s))

    ico = os.path.join(OUT_DIR, 'app.ico')
    master.resize((256, 256), Image.LANCZOS).save(
        ico, format='ICO', sizes=[(s, s) for s in sizes])
    print('已生成 %s（%d 个尺寸：%s）' % (ico, len(sizes), ', '.join(str(s) for s in sizes)))
    print('预览图 preview_*.png')

    # 拼一张对照图，方便肉眼检查小尺寸
    strip = Image.new('RGBA', (sum(sizes) + 10 * len(sizes), 256), (245, 246, 250, 255))
    x = 5
    for f in frames:
        strip.paste(f, (x, (256 - f.size[1]) // 2), f)
        x += f.size[0] + 10
    strip.save(os.path.join(OUT_DIR, 'preview_strip.png'))
    print('对照条 preview_strip.png')


if __name__ == '__main__':
    main()
