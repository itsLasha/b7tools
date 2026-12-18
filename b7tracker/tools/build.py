"""Build b7tracker.exe:  python tools\\build.py   ->  release\\b7tracker.exe"""
import os
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICO = os.path.join(ROOT, "assets", "icon.ico")
WORK = os.path.join(ROOT, ".pyinstaller")       # temporary, removed after the build


def make_icon():
    s = 256
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, s - 8, s - 8], radius=56, fill=(28, 28, 30))
    d.arc([40, 40, s - 40, s - 40], 0, 360, fill=(255, 255, 255, 40), width=18)
    d.arc([40, 40, s - 40, s - 40], -90, 200, fill=(52, 199, 89), width=18)
    fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    f = ImageFont.truetype(os.path.join(fonts, "SegoeIcons.ttf"), 96)
    d.text((s / 2, s / 2 + 4), "\uE7F6", font=f, anchor="mm", fill=(245, 245, 247))
    os.makedirs(os.path.dirname(ICO), exist_ok=True)
    img.save(ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    make_icon()
    try:
        subprocess.check_call([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
            "--name", "b7tracker", "--icon", ICO,
            "--distpath", os.path.join(ROOT, "release"),
            "--workpath", os.path.join(WORK, "build"), "--specpath", WORK,
            "--paths", os.path.join(ROOT, "src"),
            "--collect-all", "winrt",
            "--hidden-import", "pystray._win32",
            os.path.join(ROOT, "src", "b7tracker.pyw"),
        ])
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
