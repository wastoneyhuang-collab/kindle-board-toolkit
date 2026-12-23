# -*- coding: utf-8 -*-
"""画 Kindle 看板的「连不上」说明图（600x800，电子墨水友好）。

用法： py -3 render_poster.py [电脑IP] [输出png]
  py -3 render_poster.py 192.168.10.125 offline.png
不给 IP 就用占位文字，方便直接看排版。
"""
import sys

from PIL import Image, ImageDraw, ImageFont

W, H = 600, 800
BG = (255, 255, 255)
INK = (20, 20, 20)
GRAY = (110, 110, 110)
LIGHT = (60, 60, 60)

FONT_DIR = r"C:\Windows\Fonts"
REG = FONT_DIR + r"\msyh.ttc"
BOLD = FONT_DIR + r"\msyhbd.ttc"

IP = sys.argv[1].strip() if len(sys.argv) > 1 and sys.argv[1].strip() else "电脑IP"
OUT = sys.argv[2] if len(sys.argv) > 2 else "offline.png"
URL = "http://" + IP + ":8088"


def f(size, bold=False):
    return ImageFont.truetype(BOLD if bold else REG, size)


img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)

x = 36
# 标题
d.text((x, 14), "连不上看板", font=f(34, True), fill=INK)
d.line([(x, 76), (564, 76)], fill=INK, width=2)

# 服务器（真实地址，由地址同步程序写进来）
y = 92
d.text((x, y), "服务器", font=f(15), fill=GRAY)
y += 22
d.text((x, y), URL, font=f(21), fill=INK)
y += 30
d.text((x, y), "地址记在 kindleboard\\server.txt，双击「地址同步.bat」会重写",
       font=f(13), fill=GRAY)

# 可能的原因
y = 190
d.text((x, y), "可能是这些原因", font=f(21, True), fill=INK)
y += 36
for s in ("· 电脑关机了，或者睡着了",
          "· Kindle 和电脑不在同一个 WiFi",
          "· 电脑上的看板程序没在跑"):
    d.text((x + 4, y), s, font=f(19), fill=INK)
    y += 33

# 怎么连上
y += 14
d.text((x, y), "怎么连上", font=f(21, True), fill=INK)
y += 38
for n, s in (("1.", "看看电脑是不是开着"),
             ("2.", "Kindle 连回宿舍那个 WiFi")):
    d.text((x + 4, y), n, font=f(19), fill=INK)
    d.text((x + 34, y), s, font=f(19), fill=INK)
    y += 34

d.text((x + 4, y), "3.", font=f(19), fill=INK)
d.text((x + 34, y), "电脑上双击下面这个文件", font=f(19), fill=INK)
y += 26
d.text((x + 34, y), r"C:\Users\ASUS\.dsh\kindle\start-board.vbs", font=f(13), fill=GRAY)
y += 20
d.text((x + 34, y), "开机一般会自动跑，不用动它", font=f(13), fill=GRAY)
y += 30

# 地址同步
d.rectangle([x + 2, y - 8, 564, y + 82], outline=LIGHT, width=2)
d.text((x + 14, y), "4.", font=f(19), fill=INK)
d.text((x + 44, y), "还连不上，双击刷机文件夹里的「地址同步.bat」", font=f(18), fill=INK)
y += 28
d.text((x + 44, y), "插上数据线跑一下，它会找 Kindle 并写入电脑现在的地址",
       font=f(13), fill=GRAY)
y += 20
d.text((x + 44, y), "跑完回 Kindle 上重开一次看板（退出再进），它才念新地址",
       font=f(13), fill=GRAY)
y += 34

# 分隔线
y += 8
d.line([(x, y), (564, y)], fill=GRAY, width=1)
y += 14
d.text((x, y), "连上以后这页会自己换成看板，", font=f(19), fill=INK)
y += 30
d.text((x, y), "不用做别的。", font=f(19), fill=INK)

# 底部
d.text((x, 738), "连不上时，点一下屏幕就能退出看板（新版插件）", font=f(13), fill=GRAY)
d.text((x, 762), "还是退不出去，就长按电源键 40 秒强制重启，不会丢东西", font=f(13), fill=GRAY)

img.save(OUT, "PNG", optimize=True)
print("saved", OUT, img.size, URL)
