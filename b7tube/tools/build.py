"""Build b7tube:  python tools\\build.py   ->  release\\b7tube.exe + release\\b7tube-extension\\"""
import os
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICO = os.path.join(ROOT, "assets", "icon.ico")
WORK = os.path.join(ROOT, ".pyinstaller")       # temporary, removed after the build
RELEASE = os.path.join(ROOT, "release")


def icon_image(size):
    s = 256
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, s - 8, s - 8], radius=56, fill=(28, 28, 30))
    d.rounded_rectangle([44, 70, 212, 186], radius=34, fill=(245, 245, 247))
    d.polygon([(110, 100), (110, 156), (158, 128)], fill=(28, 28, 30))
    return img.resize((size, size), Image.LANCZOS)


def make_icons():
    os.makedirs(os.path.dirname(ICO), exist_ok=True)
    icon_image(256).save(ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    icons = os.path.join(ROOT, "extension", "icons")
    os.makedirs(icons, exist_ok=True)
    for n in (16, 48, 128):
        icon_image(n).save(os.path.join(icons, f"{n}.png"))


if __name__ == "__main__":
    make_icons()
    try:
        subprocess.check_call([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
            "--name", "b7tube", "--icon", ICO,
            "--distpath", RELEASE,
            "--workpath", os.path.join(WORK, "build"), "--specpath", WORK,
            "--hidden-import", "pystray._win32",
            "--exclude-module", "tkinter", "--exclude-module", "numpy",
            os.path.join(ROOT, "src", "b7tube.pyw"),
        ])
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    ext = os.path.join(RELEASE, "b7tube-extension")
    shutil.rmtree(ext, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "extension"), ext)
