"""b7tracker - desktop battery widget: iOS-style overlay + tray tooltip for every wireless device found (see sources.py)."""
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import tkinter as tk
import winreg

import pystray
from PIL import Image, ImageDraw, ImageFont, ImageTk

from sources import HERE, all_known, start_all, time_left, visible_devices

SETTINGS = os.path.join(HERE, "settings.json")

FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
# Segoe Fluent Icons on Windows 11, Segoe MDL2 Assets (same glyph codes) on Windows 10
FONT_ICONS = next((p for p in (os.path.join(FONTS, "SegoeIcons.ttf"), os.path.join(FONTS, "segmdl2.ttf"))
                   if os.path.exists(p)), os.path.join(FONTS, "segmdl2.ttf"))
FONT_TEXT = next((p for p in (os.path.join(FONTS, "seguisb.ttf"), os.path.join(FONTS, "segoeui.ttf"))
                  if os.path.exists(p)), os.path.join(FONTS, "arial.ttf"))

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "b7tracker"


def autostart_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0] == autostart_command()
    except OSError:
        return False


def set_autostart(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
GLYPHS = {"headphones": "\uE7F6", "mouse": "\uE962", "keyboard": "\uE765",
          "gamepad": "\uE7FC", "other": "\uE702"}


def fmt_hours(h):
    m = int(round(h * 60))
    if m < 60:
        return f"{max(m, 1)}м"
    return f"{m // 60}ч" if m >= 600 else f"{m // 60}ч {m % 60:02d}м"


def left_text(key, d):
    if d["charging"] and d["level"] >= 100:
        return "⚡ заряжено"
    h = time_left(key, d["level"], d["charging"])
    if d["charging"]:
        return f"⚡ до 100%: {fmt_hours(h)}" if h is not None else "⚡"
    return f"~{fmt_hours(h)}" if h is not None else "(считаю…)"


# ---------- Drawing ----------
def light_theme():
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 1
    except OSError:
        return False


def palette(light):
    if light:
        return dict(bg=(246, 246, 248), track=(0, 0, 0, 28), fg=(29, 29, 31), dim=(142, 142, 147))
    return dict(bg=(28, 28, 30), track=(255, 255, 255, 36), fg=(245, 245, 247), dim=(142, 142, 147))


GREEN, YELLOW, RED = (52, 199, 89), (255, 204, 0), (255, 59, 48)


def ring_color(level, charging):
    if charging or level > 40:
        return GREEN
    return YELLOW if level > 20 else RED


def bolt(draw, cx, cy, h, fill):
    w = h * 0.62
    pts = [(cx + w * 0.10, cy - h / 2), (cx - w / 2, cy + h * 0.06), (cx - w * 0.02, cy + h * 0.06),
           (cx - w * 0.10, cy + h / 2), (cx + w / 2, cy - h * 0.06), (cx + w * 0.02, cy - h * 0.06)]
    draw.polygon(pts, fill=fill)


def render_card(items, pal, scale):
    """iOS-style 'Batteries' card: rings with device glyphs, percentage under each."""
    ss = 4                                   # supersampling for smooth edges
    k = scale * ss
    ring, gap, pad, label = 30, 10, 8, 12
    W = pad * 2 + ring * len(items) + gap * (len(items) - 1)
    H = pad + ring + 4 + label + pad - 3
    img = Image.new("RGBA", (int(W * k), int(H * k)), pal["bg"] + (255,))
    d = ImageDraw.Draw(img, "RGBA")
    f_icon = ImageFont.truetype(FONT_ICONS, int(13 * k))
    f_text = ImageFont.truetype(FONT_TEXT, int(9 * k))
    stroke = 3 * k
    for i, (glyph, level, charging) in enumerate(items):
        x0, y0 = (pad + i * (ring + gap)) * k, pad * k
        box = [x0 + stroke / 2, y0 + stroke / 2, x0 + ring * k - stroke / 2, y0 + ring * k - stroke / 2]
        d.ellipse(box, outline=pal["track"], width=int(stroke))
        col = ring_color(level, charging)
        if level >= 100:
            d.ellipse(box, outline=col, width=int(stroke))
        elif level > 0:
            d.arc(box, -90, -90 + 360 * level / 100, fill=col, width=int(stroke))
        cx, cy = x0 + ring * k / 2, y0 + ring * k / 2
        d.text((cx, cy), glyph, font=f_icon, anchor="mm", fill=pal["fg"])
        if charging:
            bx, by, r = x0 + ring * k - 4 * k, y0 + 4 * k, 5.5 * k
            d.ellipse([bx - r, by - r, bx + r, by + r], fill=pal["bg"])
            bolt(d, bx, by, 8 * k, GREEN)
        d.text((cx, (pad + ring + 4 + label / 2) * k), f"{level}%", font=f_text, anchor="mm", fill=pal["fg"])
    return img.resize((int(W * scale), int(H * scale)), Image.LANCZOS)


def tray_image():
    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT_ICONS, 50)
    d.text((s / 2, s / 2 + 2), GLYPHS["headphones"], font=f, anchor="mm", fill=(255, 255, 255))
    return img


# ---------- Settings ----------
def load_settings():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(s):
    try:
        with open(SETTINGS, "w") as f:
            json.dump(s, f)
    except OSError:
        pass


# ---------- Monitors ----------
PRESETS = {"tl": "↖ Слева сверху", "tc": "↑ Сверху по центру", "tr": "↗ Справа сверху",
           "bl": "↙ Слева снизу", "bc": "↓ Снизу по центру", "br": "↘ Справа снизу"}


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


_u32 = ctypes.windll.user32
_u32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
_u32.MonitorFromPoint.restype = ctypes.c_void_p
_u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]


def work_area_at(x, y):
    """Work area (screen minus taskbar) of the monitor nearest to the point, in physical pixels."""
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    _u32.GetMonitorInfoW(_u32.MonitorFromPoint(wt.POINT(int(x), int(y)), 2), ctypes.byref(mi))
    r = mi.rcWork
    return r.left, r.top, r.right, r.bottom


# ---------- UI ----------
class App:
    def __init__(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except OSError:
            pass
        self.settings = load_settings()
        self.settings.setdefault("hidden", [])
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", self.settings.get("topmost", True))
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.label = tk.Label(self.root, bd=0, highlightthickness=0)
        self.label.pack()
        for w in (self.root, self.label):
            w.bind("<ButtonPress-1>", self.start_drag)
            w.bind("<B1-Motion>", self.drag)
            w.bind("<ButtonRelease-1>", self.end_drag)
            w.bind("<Button-3>", self.menu)
        self.pending = []           # actions queued from the tray thread
        self.last_key = None
        self.visible = False
        self.size = (0, 0)
        self.known = []
        self.moving = False         # "move with mouse" mode: highlighted, draggable, locks on release
        self.migrate_position()
        q = lambda *a: lambda: self.pending.append(a)
        preset = lambda c: pystray.MenuItem(
            PRESETS[c], q("preset", c), radio=True,
            checked=lambda _: self.settings["position"].get("mode") == "preset"
            and self.settings["position"].get("corner") == c)
        self.tray = pystray.Icon("b7tracker", tray_image(), "b7tracker", menu=pystray.Menu(
            pystray.MenuItem("Показать на экране", lambda: self.pending.append(("toggle",)),
                             checked=lambda _: self.settings.get("overlay", True), default=True),
            pystray.MenuItem("Положение", pystray.Menu(
                pystray.MenuItem("Переместить мышкой", q("move")),
                pystray.MenuItem("Закрепить на месте", q("lock"), checked=lambda _: self.settings.get("locked")),
                pystray.Menu.SEPARATOR,
                *[preset(c) for c in PRESETS],
            )),
            pystray.MenuItem("Устройства", pystray.Menu(self.device_items)),
            pystray.MenuItem("Запускать вместе с Windows", lambda: set_autostart(not autostart_enabled()),
                             checked=lambda _: autostart_enabled()),
            pystray.MenuItem("Выход", lambda: self.pending.append(("quit",))),
        ))
        self.tray.run_detached()
        self.tick()

    def device_items(self):
        if not self.known:
            return [pystray.MenuItem("Пока ничего не найдено", None, enabled=False)]
        return [pystray.MenuItem(name, (lambda k: lambda: self.pending.append(("hide", k)))(key),
                                 checked=(lambda k: lambda _: k not in self.settings["hidden"])(key))
                for key, name in self.known]

    # window position
    def migrate_position(self):
        old = self.settings.pop("anchor", None)          # older versions: [right, top]
        if "position" not in self.settings:
            self.settings["position"] = ({"mode": "free", "x": old[0], "y": old[1], "corner": "tr"} if old
                                         else {"mode": "preset", "corner": "tr"})

    def target_xy(self, w, h):
        pos = self.settings["position"]
        if pos.get("mode") == "free":
            ax, ay, c = pos["x"], pos["y"], pos.get("corner", "tr")
            l, t, r, b = work_area_at(ax, ay)
            x = ax - w if "r" in c else ax
            y = ay - h if "b" in c else ay
            return max(l, min(x, r - w)), max(t, min(y, b - h))
        mon = pos.get("mon", (0, 0))
        l, t, r, b = work_area_at(*mon)
        m, c = int(12 * self.scale), pos.get("corner", "tr")
        x = l + m if c[1] == "l" else r - w - m if c[1] == "r" else (l + r - w) // 2
        y = t + m if c[0] == "t" else b - h - m
        return x, y

    def place(self):
        w, h = self.size
        if w:
            x, y = self.target_xy(w, h)
            self.root.geometry(f"{w}x{h}+{x}+{y}")

    def set_preset(self, corner):
        cx, cy = self.root.winfo_x() + self.size[0] // 2, self.root.winfo_y() + self.size[1] // 2
        self.settings["position"] = {"mode": "preset", "corner": corner, "mon": [cx, cy]}
        self.settings["overlay"] = True
        self.set_moving(False)
        save_settings(self.settings)
        self.place()
        self.tray.update_menu()

    def set_moving(self, on):
        self.moving = on
        self.label.configure(highlightthickness=2 if on else 0, highlightbackground="#0a84ff",
                             highlightcolor="#0a84ff", cursor="fleur" if on else "")
        if on:
            self.settings["overlay"] = True
        self.root.update_idletasks()
        self.size = (self.root.winfo_reqwidth(), self.root.winfo_reqheight())
        self.place()

    def round_corners(self):
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            pref = ctypes.c_int(2)      # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
        except OSError:
            pass

    def can_drag(self):
        return self.moving or not self.settings.get("locked")

    def start_drag(self, e):
        self.dx, self.dy, self.dragged = e.x, e.y, False

    def drag(self, e):
        if self.can_drag():
            self.dragged = True
            self.root.geometry(f"+{e.x_root - self.dx}+{e.y_root - self.dy}")

    def end_drag(self, _e):
        if not self.can_drag() or not getattr(self, "dragged", False):
            return
        # remember the corner nearest to where it was dropped, so it grows away from the screen edge
        x, y, (w, h) = self.root.winfo_x(), self.root.winfo_y(), self.size
        cx, cy = x + w // 2, y + h // 2
        l, t, r, b = work_area_at(cx, cy)
        right, bottom = cx > (l + r) // 2, cy > (t + b) // 2
        self.settings["position"] = {"mode": "free", "x": x + w if right else x, "y": y + h if bottom else y,
                                     "corner": ("b" if bottom else "t") + ("r" if right else "l")}
        if self.moving:                     # "move with mouse" ends with pinning it here
            self.settings["locked"] = True
            self.set_moving(False)
        save_settings(self.settings)
        self.tray.update_menu()

    def menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        top = bool(self.root.attributes("-topmost"))
        locked = bool(self.settings.get("locked"))
        m.add_command(label="Переместить мышкой", command=lambda: self.set_moving(True))
        m.add_command(label="Открепить" if locked else "Закрепить на месте", command=self.toggle_lock)
        m.add_separator()
        m.add_command(label="Не поверх окон" if top else "Поверх окон", command=lambda: self.set_topmost(not top))
        m.add_command(label="Скрыть с экрана", command=lambda: self.set_overlay(False))
        m.add_separator()
        m.add_command(label="Выход", command=self.quit)
        m.tk_popup(e.x_root, e.y_root)

    def toggle_lock(self):
        self.settings["locked"] = not self.settings.get("locked")
        save_settings(self.settings)
        self.tray.update_menu()

    def set_topmost(self, v):
        self.root.attributes("-topmost", v)
        self.settings["topmost"] = v
        save_settings(self.settings)

    def set_overlay(self, v):
        self.settings["overlay"] = v
        save_settings(self.settings)
        self.tray.update_menu()

    def toggle_hidden(self, key):
        h = self.settings["hidden"]
        h.remove(key) if key in h else h.append(key)
        save_settings(self.settings)
        self.tray.update_menu()
        self.last_key = None

    def quit(self):
        self.tray.stop()
        self.root.destroy()

    # loop
    def tick(self):
        while self.pending:
            act = self.pending.pop(0)
            if act[0] == "toggle":
                self.set_overlay(not self.settings.get("overlay", True))
            elif act[0] == "hide":
                self.toggle_hidden(act[1])
            elif act[0] == "preset":
                self.set_preset(act[1])
            elif act[0] == "move":
                self.set_moving(True)
            elif act[0] == "lock":
                self.toggle_lock()
            elif act[0] == "quit":
                return self.quit()

        known = all_known()
        if known != self.known:
            self.known = known
            self.tray.update_menu()

        devs = visible_devices(set(self.settings["hidden"]))
        lines = []
        for k, d in devs:
            name = d["name"] if len(d["name"]) <= 18 else d["name"][:17] + "…"
            lines.append(f"{name} - {d['level']}% {left_text(k, d)}")
        tip = "\n".join(lines) or "Нет устройств с батареей"
        if len(tip) > 127:
            tip = tip[:126] + "…"
        if self.tray.title != tip:
            self.tray.title = tip

        show = self.settings.get("overlay", True) and bool(devs)
        light = light_theme()
        key = (tuple((GLYPHS[d["kind"]], d["level"], d["charging"]) for _k, d in devs), light)
        if show and key != self.last_key:
            img = render_card(list(key[0]), palette(light), self.scale)
            self.photo = ImageTk.PhotoImage(img)
            self.label.configure(image=self.photo, bg="#%02x%02x%02x" % palette(light)["bg"])
            self.root.update_idletasks()
            self.size = (self.root.winfo_reqwidth(), self.root.winfo_reqheight())
            self.place()
            self.last_key = key
        if show != self.visible:
            if show:
                self.root.deiconify()
                self.root.update_idletasks()
                self.round_corners()
            else:
                self.root.withdraw()
            self.visible = show
        self.root.after(1000, self.tick)


if __name__ == "__main__":
    # one instance only: a second launch just exits
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\b7trackerSingleInstance")
    if ctypes.windll.kernel32.GetLastError() == 183:     # ERROR_ALREADY_EXISTS
        sys.exit(0)
    start_all()
    App().root.mainloop()
