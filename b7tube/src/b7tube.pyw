"""b7tube - controls the browser's Picture-in-Picture window as a YouTube overlay.

The video keeps playing in the browser itself (your account, no second stream); b7tube only finds the
PiP window and sets its opacity, size and position, keeps it on top, and hides/shows it on a hotkey.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import threading
import time
import winreg

import pystray
from PIL import Image, ImageDraw

if getattr(sys, "frozen", False):
    DATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "b7tube")
else:
    DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(DATA, exist_ok=True)
SETTINGS = os.path.join(DATA, "settings.json")

DEFAULTS = {
    "opacity": 0.85,
    "clickthrough": False,
    "rect": None,                       # [x, y, w, h] of the PiP window, remembered between sessions
    "hotkeys": {
        "toggle": "ctrl+up",
        "opacity_up": "ctrl+alt+up",
        "opacity_down": "ctrl+alt+down",
        "bigger": "ctrl+alt+=",
        "smaller": "ctrl+alt+-",
        "clickthrough": "ctrl+alt+t",
    },
}
PIP_TITLES = ("картинка в картинке", "picture in picture", "picture-in-picture")
BROWSERS = ("chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "browser.exe", "vivaldi.exe", "firefox.exe")
SIZES = [("Маленький", 320), ("Средний", 480), ("Большой", 640), ("Огромный", 854)]

u = ctypes.windll.user32
k32 = ctypes.windll.kernel32
GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x80000, 0x20
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
HWND_TOPMOST = wt.HWND(-1)
u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
u.GetWindowLongW.restype = ctypes.c_long
u.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]


# ---------- settings ----------
def load_settings():
    s = json.loads(json.dumps(DEFAULTS))
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            saved = json.load(f)
        s.update({k: v for k, v in saved.items() if k != "hotkeys"})
        s["hotkeys"].update(saved.get("hotkeys", {}))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    try:
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ---------- PiP window ----------
def process_name(pid):
    h = k32.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(512), wt.DWORD(512)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        k32.CloseHandle(h)


def find_pip():
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if not u.IsWindowVisible(h):
            return True
        n = u.GetWindowTextLengthW(h)
        if not n or n > 64:
            return True
        b = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(h, b, n + 1)
        if b.value.lower() in PIP_TITLES:
            pid = wt.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if process_name(pid.value) in BROWSERS:
                found.append(h)
                return False
        return True

    u.EnumWindows(cb, 0)
    return found[0] if found else None


def get_rect(h):
    r = wt.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


def work_area():
    r = wt.RECT()
    u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)    # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


# ---------- hotkeys ----------
MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
KEYS = {"up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "=": 0xBB, "plus": 0xBB, "-": 0xBD,
        "minus": 0xBD, "space": 0x20, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}
KEYS.update({f"f{i}": 0x6F + i for i in range(1, 13)})


def parse_hotkey(text):
    mods, vk = 0, None
    for part in text.lower().replace(" ", "").split("+"):
        part = part or "="          # "ctrl+alt++" -> plus key
        if part in MODS:
            mods |= MODS[part]
        elif part in KEYS:
            vk = KEYS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
    return (mods, vk) if vk else None


ARROWS = {"up": "↑", "down": "↓", "left": "←", "right": "→"}


def hotkey_label(text):
    return "+".join(ARROWS.get(p, p.capitalize()) for p in text.lower().split("+"))


# ---------- app ----------
class App:
    def __init__(self):
        self.s = load_settings()
        self.lock = threading.RLock()
        self.hwnd = None
        self.hidden = False
        self.last_rect = None
        self.rect_changed_at = 0
        self.failed_hotkeys = []
        self.tray = pystray.Icon("b7tube", make_icon(), "b7tube", menu=self.build_menu())

    # --- applying state to the PiP window ---
    def apply(self):
        h = self.hwnd
        if not h or not u.IsWindow(h):
            return
        ex = u.GetWindowLongW(h, GWL_EXSTYLE) | WS_EX_LAYERED
        if self.hidden or self.s["clickthrough"]:
            ex |= WS_EX_TRANSPARENT
        else:
            ex &= ~WS_EX_TRANSPARENT
        u.SetWindowLongW(h, GWL_EXSTYLE, ex)
        alpha = 0 if self.hidden else int(round(max(0.1, min(1.0, self.s["opacity"])) * 255))
        u.SetLayeredWindowAttributes(h, 0, alpha, 2)        # LWA_ALPHA
        u.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def resize(self, width):
        h = self.hwnd
        if not h:
            return
        x, y, w, hh = get_rect(h)
        ratio = hh / w if w else 9 / 16
        nw, nh = int(width), int(width * ratio)
        l, t, r, b = work_area()
        right, bottom = x + w, y + hh                       # keep the bottom-right corner in place
        nx, ny = max(l, min(right - nw, r - nw)), max(t, min(bottom - nh, b - nh))
        u.SetWindowPos(h, HWND_TOPMOST, nx, ny, nw, nh, SWP_NOACTIVATE)

    # --- actions (hotkeys / tray) ---
    def toggle(self):
        with self.lock:
            self.hidden = not self.hidden
            self.apply()
            self.update_title()

    def set_opacity(self, v):
        with self.lock:
            self.s["opacity"] = round(max(0.1, min(1.0, v)), 2)
            self.hidden = False
            save_settings(self.s)
            self.apply()
            self.update_title()

    def step_opacity(self, d):
        self.set_opacity(self.s["opacity"] + d)

    def step_size(self, factor):
        with self.lock:
            if self.hwnd:
                self.resize(max(200, get_rect(self.hwnd)[2] * factor))

    def set_size(self, width):
        with self.lock:
            self.resize(width)

    def toggle_clickthrough(self):
        with self.lock:
            self.s["clickthrough"] = not self.s["clickthrough"]
            save_settings(self.s)
            self.apply()
            self.update_title()

    # --- background loops ---
    def watch_loop(self):
        while True:
            try:
                with self.lock:
                    h = self.hwnd
                    if h and not (u.IsWindow(h) and u.IsWindowVisible(h)):
                        h = None
                    if h is None:
                        h = find_pip()
                        if h:                               # new PiP window: restore our look and place
                            self.hwnd, self.hidden = h, False
                            rect = self.s.get("rect")
                            if rect:
                                u.SetWindowPos(h, HWND_TOPMOST, *rect, SWP_NOACTIVATE)
                            self.apply()
                            self.last_rect = get_rect(h)
                            self.update_title()
                        elif self.hwnd:
                            self.hwnd = None
                            self.update_title()
                    else:
                        rect = get_rect(h)                  # user moved / resized it: remember (debounced)
                        if rect != self.last_rect:
                            self.last_rect, self.rect_changed_at = rect, time.time()
                        elif self.rect_changed_at and time.time() - self.rect_changed_at > 1.5:
                            self.rect_changed_at = 0
                            if not self.hidden:
                                self.s["rect"] = rect
                                save_settings(self.s)
            except Exception:
                pass
            time.sleep(0.7 if self.hwnd else 1.5)

    def hotkey_loop(self):
        actions = {
            "toggle": (self.toggle, True),
            "opacity_up": (lambda: self.step_opacity(0.1), False),
            "opacity_down": (lambda: self.step_opacity(-0.1), False),
            "bigger": (lambda: self.step_size(1.15), False),
            "smaller": (lambda: self.step_size(1 / 1.15), False),
            "clickthrough": (self.toggle_clickthrough, True),
        }
        ids = {}
        for i, (name, (fn, norepeat)) in enumerate(actions.items(), 1):
            hk = parse_hotkey(self.s["hotkeys"].get(name, ""))
            if hk and u.RegisterHotKey(None, i, hk[0] | (0x4000 if norepeat else 0), hk[1]):
                ids[i] = fn
            else:
                self.failed_hotkeys.append(self.s["hotkeys"].get(name, name))
        self.update_title()
        msg = wt.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in ids:     # WM_HOTKEY
                try:
                    ids[msg.wParam]()
                except Exception:
                    pass

    # --- tray ---
    def update_title(self):
        hk = hotkey_label(self.s["hotkeys"]["toggle"])
        if not self.hwnd:
            state = "PiP не открыт — Alt+P в Chrome"
        elif self.hidden:
            state = f"скрыт · {hk} — показать"
        else:
            state = f"видно {int(self.s['opacity'] * 100)}% · {hk} — скрыть"
        tip = "b7tube\n" + state
        if self.s["clickthrough"]:
            tip += "\nсквозные клики вкл"
        if self.failed_hotkeys:
            tip += "\nзанят хоткей: " + ", ".join(self.failed_hotkeys)
        tip = tip[:127]
        if self.tray.title != tip:
            self.tray.title = tip

    def build_menu(self):
        M, I = pystray.Menu, pystray.MenuItem
        hk = lambda n: hotkey_label(self.s["hotkeys"][n])
        opac = [I(f"{p}%", (lambda v: lambda: self.set_opacity(v))(p / 100),
                  checked=(lambda v: lambda _: abs(self.s["opacity"] - v) < 0.01)(p / 100), radio=True)
                for p in (100, 90, 80, 70, 60, 50, 40, 30, 20)]
        sizes = [I(f"{name} ({w}px)", (lambda v: lambda: self.set_size(v))(w), enabled=lambda _: bool(self.hwnd))
                 for name, w in SIZES]
        return M(
            I(lambda _: "Показать" if self.hidden else "Скрыть", self.toggle, default=True,
              enabled=lambda _: bool(self.hwnd)),
            I("Прозрачность", M(*opac)),
            I("Размер", M(*sizes)),
            I(f"Сквозные клики ({hk('clickthrough')})", self.toggle_clickthrough,
              checked=lambda _: self.s["clickthrough"]),
            M.SEPARATOR,
            I("Хоткеи", M(
                I(f"{hk('toggle')} — скрыть / показать", None, enabled=False),
                I(f"{hk('opacity_up')} / {hk('opacity_down')} — прозрачность", None, enabled=False),
                I(f"{hk('bigger')} / {hk('smaller')} — размер", None, enabled=False),
                I(f"{hk('clickthrough')} — сквозные клики", None, enabled=False),
                I("Alt+P в Chrome — открыть видео (расширение)", None, enabled=False),
                I("Изменить: data\\settings.json", lambda: os.startfile(SETTINGS) if os.path.exists(SETTINGS)
                  else (save_settings(self.s), os.startfile(SETTINGS))),
            )),
            I("Запускать вместе с Windows", lambda: set_autostart(not autostart_enabled()),
              checked=lambda _: autostart_enabled()),
            I("Выход", self.quit),
        )

    def quit(self):
        with self.lock:
            if self.hwnd and u.IsWindow(self.hwnd):         # give the browser its window back untouched
                ex = u.GetWindowLongW(self.hwnd, GWL_EXSTYLE) & ~WS_EX_TRANSPARENT
                u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex)
                u.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2)
        self.tray.stop()

    def run(self):
        threading.Thread(target=self.watch_loop, daemon=True).start()
        threading.Thread(target=self.hotkey_loop, daemon=True).start()
        self.tray.run()


def make_icon():
    s = 64
    img = Image.new("RGBA", (s * 4, s * 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 40, 248, 216], radius=52, fill=(255, 255, 255, 235))
    d.polygon([(104, 84), (104, 172), (180, 128)], fill=(28, 28, 30))
    return img.resize((s, s), Image.LANCZOS)


# ---------- autostart ----------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, "b7tube")[0] == autostart_command()
    except OSError:
        return False


def set_autostart(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "b7tube", 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, "b7tube")
            except OSError:
                pass


if __name__ == "__main__":
    _mutex = k32.CreateMutexW(None, False, "Local\\b7tubeSingleInstance")
    if k32.GetLastError() == 183:
        sys.exit(0)
    App().run()
