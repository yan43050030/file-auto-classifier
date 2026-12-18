# -*- coding: utf-8 -*-
"""生成 PDF 流水测试样例(数据全是编的)。要 reportlab 和 Pillow;生成好的 PDF 已入库,测试不跑这个脚本。

    python tests/fixtures/pdf/make_samples.py
"""
import io
import os

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

HERE = os.path.dirname(os.path.abspath(__file__))
pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
HEAD = ['交易日期', '交易时间', '收入金额', '支出金额', '余额', '对方户名', '对方账号', '摘要']
W = [62, 50, 58, 58, 66, 62, 112, 50]


def rows(n=30):
    out, bal = [], 10000.0
    for i in range(n):
        inc = f'{1000 + i * 10:.2f}' if i % 3 == 0 else ''
        exp = '' if inc else f'{200 + i:.2f}'
        bal += float(inc or 0) - float(exp or 0)
        out.append([f'2024-04-{i % 28 + 1:02d}', '10:00:00', inc, exp, f'{bal:.2f}',
                    f'对手{i % 5}', f'62220000000000{i % 5:02d}', '转账'])
    return out


def draw_table(c, data, y0, lines=True):
    x0 = 30
    c.setFont('STSong-Light', 8)
    y = y0
    for r in [HEAD] + data:
        x = x0
        for w, v in zip(W, r):
            c.drawString(x + 2, y + 4, v)
            if lines:
                c.rect(x, y, w, 16)
            x += w
        y -= 16
    return y


def text_pdf(name, lines=True, pages=2, per=15):
    data = rows(pages * per)
    c = canvas.Canvas(os.path.join(HERE, name), pagesize=A4)
    for p in range(pages):
        c.setFont('STSong-Light', 10)
        c.drawString(30, 800, f'某某银行 账户交易明细  户名:张三  账号:6222111122223333  第 {p + 1} 页')
        draw_table(c, data[p * per:(p + 1) * per], 770, lines)
        c.showPage()
    c.save()


def image_page(c):
    img = Image.new('L', (1200, 600), 255)
    d = ImageDraw.Draw(img)
    for i in range(12):
        d.line((20, 20 + i * 40, 1180, 20 + i * 40), fill=0, width=2)
        d.text((30, 30 + i * 40), f'2024-04-{i + 1:02d}  1000.00  ABC', fill=0)
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    buf.seek(0)
    from reportlab.lib.utils import ImageReader
    c.drawImage(ImageReader(buf), 30, 400, width=530, height=265)


def scanned_pdf(name, with_text_page=False):
    c = canvas.Canvas(os.path.join(HERE, name), pagesize=A4)
    if with_text_page:
        c.setFont('STSong-Light', 10)
        c.drawString(30, 800, '某某银行 账户交易明细  户名:张三  账号:6222111122223333')
        draw_table(c, rows(15), 770)
        c.showPage()
    c.setFont('Helvetica', 8)
    c.drawString(30, 820, 'p2')                 # 扫描页常有页眉的零星几个字
    image_page(c)
    c.showPage()
    c.save()


if __name__ == '__main__':
    text_pdf('流水_有框线.pdf')
    text_pdf('流水_无框线.pdf', lines=False)
    scanned_pdf('流水_扫描件.pdf')
    scanned_pdf('流水_文字页加扫描页.pdf', with_text_page=True)
    print('ok')
