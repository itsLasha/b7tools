"""Battery sources. Each *_thread() polls one kind of device and calls report().

  bt_thread        Windows Bluetooth battery property (any BT/BLE device Windows knows the level of)
  ble_thread       Apple proximity-pairing adverts (AirPods / Beats paired with this PC)
  logitech_thread  Logitech HID++ 2.0 (Unifying / Bolt / Lightspeed receivers, G headsets, direct devices)
  razer_thread     Razer wireless mice/keyboards (OpenRazer protocol)
  headset_thread   HyperX / SteelSeries / Corsair headsets (protocols from HeadsetControl)
  hid_thread       Any HID device that reports battery the standard way (Battery Strength / Battery System usages)
  x11se_thread     X11SE 2.4G receiver (1D57:FA60) vendor status report
"""
import asyncio
import ctypes
import json
import os
import re
import sys
import threading
import time
import uuid
from ctypes import byref, c_ubyte, c_uint32, c_ulong

import hid
from winrt.windows.devices.bluetooth.advertisement import (
    BluetoothLEAdvertisementWatcher, BluetoothLEScanningMode)

if getattr(sys, "frozen", False):      # packed .exe: keep data in %APPDATA%, not the temp unpack dir
    HERE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "b7tracker")
else:                                  # running from sources: <project>\data
    HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(HERE, exist_ok=True)
LOG = os.path.join(HERE, "mouse_reports.log")
KIND_ORDER = ["headphones", "mouse", "keyboard", "gamepad", "other"]

# ---------- Shared device registry ----------
devices = {}            # key -> dict(name, kind, level, charging, ts, ttl)
lock = threading.Lock()
_levels = {}            # key -> (level, rise_ts) for charging guess
hid_lock = threading.Lock()   # one source talks to HID devices at a time


def report(key, name, kind, level, charging=None, ttl=90):
    """charging=None means the source can't tell; then guess from a rising level."""
    now = time.time()
    level = int(max(0, min(100, level)))
    with lock:
        if charging is None:
            prev, rise = _levels.get(key, (None, 0))
            if prev is not None and level > prev:
                rise = now
            elif prev is not None and level < prev:
                rise = 0
            _levels[key] = (level, rise)
            charging = now - rise < 300
        old = devices.get(key)
        devices[key] = dict(name=name, kind=kind, level=level, charging=charging, ts=now, ttl=ttl)
        _track_rate(key, level, charging, now, old)


# ---------- Time-left estimate (learned from how fast the level changes) ----------
STATS = os.path.join(HERE, "stats.json")
_track = {}             # key -> dict(active, last, prev, mode, seg_level, seg_active)


def _load_rates():
    try:
        with open(STATS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


rates = _load_rates()   # key -> {"drain": %/h, "charge": %/h}


def _save_rates():
    try:
        with open(STATS, "w") as f:
            json.dump(rates, f)
    except OSError:
        pass


def _track_rate(key, level, charging, now, old):
    """Measure %/hour between level steps, counting only time the device was actually online."""
    t = _track.setdefault(key, dict(active=0.0, last=now, prev=None, mode=None, seg_level=None, seg_active=0.0))
    if old and now - t["last"] < 180:           # bigger gap = device was off, don't count it
        t["active"] += now - t["last"]
    t["last"] = now
    mode = "charge" if charging else "drain"
    if mode != t["mode"]:
        t.update(mode=mode, seg_level=None, prev=level)
        return
    prev, t["prev"] = t["prev"], level
    if prev is None or level == prev:
        return
    moved = (level > prev) == (mode == "charge")
    if not moved:                                # wrong direction (e.g. unknown charger) -> restart
        t["seg_level"] = None
        return
    if t["seg_level"] is None:                   # first step boundary: start measuring from here
        t["seg_level"], t["seg_active"] = level, t["active"]
        return
    delta = abs(level - t["seg_level"])
    hours = (t["active"] - t["seg_active"]) / 3600
    if delta >= 2 and hours > 0.05:
        rates.setdefault(key, {})[mode] = delta / hours
        _save_rates()


def time_left(key, level, charging):
    """Hours until empty (or full when charging); None while not learned yet."""
    r = rates.get(key, {}).get("charge" if charging else "drain")
    if not r:
        return None
    return ((100 - level) if charging else level) / r


def visible_devices(hidden):
    now = time.time()
    with lock:
        live = [(k, dict(d)) for k, d in devices.items() if now - d["ts"] < d["ttl"]]
    # same device seen by two sources: prefer the specific one over the generic BT / HID ones
    rank = lambda k: 0 if k.startswith(("bt:", "hid:")) else 1
    by_name = {}
    for k, d in live:
        n = d["name"].lower()
        cur = by_name.get(n)
        if cur is None or rank(k) > rank(cur[0]):
            by_name[n] = (k, d)
    out = [(k, d) for k, d in by_name.values() if k not in hidden]
    out.sort(key=lambda kd: (KIND_ORDER.index(kd[1]["kind"]), kd[1]["name"]))
    return out


def all_known():
    with lock:
        return sorted(((k, d["name"]) for k, d in devices.items()), key=lambda x: x[1])


KIND_WORDS = (
    ("headphones", ("pods", "buds", "headset", "headphone", "phone", "beats", "wh-", "wf-", "jbl", "earbud",
                    "наушник", "kraken", "blackshark", "barracuda", "cloud", "arctis", "nova", "virtuoso",
                    "void", "hs80", "hs70", "astro", "g733", "g935", "g933", "g535", "g435", "inzone", "audio")),
    ("mouse", ("mouse", "мыш", "viper", "deathadder", "basilisk", "naga", "orochi", "pulsefire", "rival",
               "aerox", "prime", "g pro", "g305", "g502", "g703", "g903", "mx master", "mx anywhere",
               "trackball", "superlight", "lamzu", "pulsar", "zowie", "vxe", "atk")),
    ("keyboard", ("keyboard", "клав", "blackwidow", "huntsman", "alloy", "apex", "k70", "k100", "k65",
                  "keychron", "wooting", "mx keys", "aula", "epomaker", "royal kludge", "monsgeek", "akko")),
    ("gamepad", ("controller", "gamepad", "xbox", "dualsense", "dualshock", "joy-con", "8bitdo")),
)


def guess_kind(name, cod=None):
    if cod:
        major, minor = (cod >> 8) & 0x1F, (cod >> 2) & 0x3F
        if major == 0x04:
            return "headphones"
        if major == 0x05:
            hi, lo = minor >> 4, minor & 0x0F
            if lo in (1, 2):
                return "gamepad"
            if hi == 2:
                return "mouse"
            if hi in (1, 3):
                return "keyboard"
    n = name.lower()
    for kind, words in KIND_WORDS:
        if any(w in n for w in words):
            return kind
    return "other"


def hid_name(info):
    p = (info.get("product_string") or "").strip()
    m = (info.get("manufacturer_string") or "").strip()
    if not p:
        return f"{info['vendor_id']:04X}:{info['product_id']:04X}"
    return p if not m or m.lower() in p.lower() else f"{m} {p}"


def open_path(path):
    dev = hid.device()
    dev.open_path(path)
    return dev


def read_match(dev, pred, timeout=1.0):
    end = time.time() + timeout
    while time.time() < end:
        r = dev.read(256, 100)
        if r and pred(r):
            return r
    return None


def drain(dev):
    while dev.read(256, 10):
        pass


def voltage_to_percent(mv):
    """Typical Li-ion curve (as used by Solaar)."""
    table = [(4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60), (3811, 50),
             (3778, 40), (3751, 30), (3717, 20), (3671, 10), (3646, 5), (3579, 2), (3500, 0)]
    if mv >= table[0][0]:
        return 100
    for (v1, p1), (v2, p2) in zip(table, table[1:]):
        if mv >= v2:
            return p2 + (p1 - p2) * (mv - v2) / (v1 - v2)
    return 0


# ---------- Windows PnP properties (cfgmgr32) ----------
cfg = ctypes.WinDLL("cfgmgr32")


class GUID(ctypes.Structure):
    _fields_ = [("d1", c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", c_ubyte * 8)]


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", c_uint32)]


def pkey(guid, pid):
    return DEVPROPKEY(GUID.from_buffer_copy(uuid.UUID(guid).bytes_le), pid)


PK_NAME = pkey("a45c254e-df1c-4efd-8020-67d146a850e0", 14)
PK_BATTERY = pkey("104EA319-6EE2-4701-BD47-8DDBF425BBE5", 2)
PK_CONNECTED = pkey("83DA6326-97A6-4088-9453-A1923F573B29", 15)
PK_COD = pkey("2BD67D8B-8BEB-48D5-87E0-6CDA3428040A", 10)
PK_COD_ALT = pkey("2BD67D8B-8BEB-48D5-87E0-6CDA3428040A", 4)


def device_ids(enumerator):
    n = c_ulong()
    if cfg.CM_Get_Device_ID_List_SizeW(byref(n), enumerator, 1):
        return []
    buf = ctypes.create_unicode_buffer(n.value)
    if cfg.CM_Get_Device_ID_ListW(enumerator, buf, n, 1):
        return []
    return [s for s in buf[:n.value].split("\0") if s]


def prop(inst, key):
    dn = c_uint32()
    if cfg.CM_Locate_DevNodeW(byref(dn), inst, 0):
        return None
    t, size = c_uint32(), c_ulong(0)
    cfg.CM_Get_DevNode_PropertyW(dn, byref(key), byref(t), None, byref(size), 0)
    if not size.value:
        return None
    b = (c_ubyte * size.value)()
    if cfg.CM_Get_DevNode_PropertyW(dn, byref(key), byref(t), b, byref(size), 0):
        return None
    raw = bytes(b)
    if t.value == 0x03:
        return raw[0]
    if t.value == 0x11:
        return raw[0] != 0
    if t.value == 0x07:
        return int.from_bytes(raw[:4], "little")
    if t.value == 0x12:
        return raw.decode("utf-16-le").rstrip("\0")
    return raw


RE_DEV = re.compile(r"^BTH(?:ENUM|LE)\\DEV_([0-9A-F]{12})\\", re.I)
RE_APPLE = re.compile(r"VID&0001004C_PID&([0-9A-F]{4})\\.*&([0-9A-F]{12})_C", re.I)
apple_paired = {}       # model id -> friendly name


def bt_thread():
    while True:
        try:
            ids = device_ids("BTHENUM") + device_ids("BTHLE")
            apple_macs = {}
            for i in ids:
                m = RE_APPLE.search(i)
                if m:
                    apple_macs[m.group(2).upper()] = int(m.group(1), 16)
            for i in ids:
                m = RE_DEV.match(i)
                if not m:
                    continue
                mac = m.group(1).upper()
                name = prop(i, PK_NAME) or mac
                if mac in apple_macs:
                    apple_paired[apple_macs[mac]] = name
                    continue  # handled by the Apple advert source
                if not prop(i, PK_CONNECTED):
                    continue
                level = prop(i, PK_BATTERY)
                if not isinstance(level, int):
                    continue
                cod = prop(i, PK_COD) or prop(i, PK_COD_ALT)
                report("bt:" + mac, name, guess_kind(name, cod if isinstance(cod, int) else None), level)
        except Exception:
            pass
        time.sleep(30)


# ---------- Apple proximity-pairing adverts ----------
# models with one battery (no separate left/right/case)
APPLE_SINGLE = {0x200A, 0x201F, 0x2009, 0x2017, 0x200C, 0x2005, 0x2010, 0x2003, 0x2006}


def on_adv(_watcher, args):
    for m in args.advertisement.manufacturer_data:
        if m.company_id != 0x004C:
            continue
        d = bytes(m.data)
        if len(d) < 8 or d[0] != 0x07 or args.raw_signal_strength_in_dbm < -75:
            continue
        model = d[3] | (d[4] << 8)
        name = apple_paired.get(model)
        if not name:
            continue  # someone else's AirPods nearby
        a, b, case = d[6] & 0x0F, d[6] >> 4, d[7] & 0x0F
        key = f"apple:{model:04x}"
        if model in APPLE_SINGLE:
            if a <= 10:
                report(key, name, "headphones", a * 10, bool(d[7] & 0x10))
            continue
        buds = [x * 10 for x in (a, b) if x <= 10]
        if buds:
            report(key, name, "headphones", min(buds), bool(d[7] & 0x30))
        if case <= 10:
            report(key + ":case", name + " (кейс)", "headphones", case * 10, bool(d[7] & 0x40))


def ble_thread():
    async def run():
        w = BluetoothLEAdvertisementWatcher()
        w.scanning_mode = BluetoothLEScanningMode.ACTIVE
        w.add_received(on_adv)
        w.start()
        while True:
            await asyncio.sleep(3600)
    asyncio.run(run())


# ---------- Logitech HID++ 2.0 ----------
LOGI_KINDS = {0: "keyboard", 2: "keyboard", 3: "mouse", 4: "mouse", 5: "mouse", 8: "headphones"}


def hidpp(dev, idx, feat, func, params=b"", timeout=0.6):
    fs = (func << 4) | 0x0A
    dev.write((bytes([0x11, idx, feat, fs]) + params).ljust(20, b"\0"))
    r = read_match(dev, lambda r: len(r) >= 5 and r[1] == idx and (
        (r[2] == feat and r[3] == fs) or (r[2] in (0x8F, 0xFF) and r[3] == feat and r[4] == fs)), timeout)
    if r is None or r[2] in (0x8F, 0xFF) and r[2] != feat:
        return None
    return bytes(r)


def logi_poll(dev, idx, cache, fallback_name):
    def feature(fid):
        if fid not in cache:
            r = hidpp(dev, idx, 0, 0, fid.to_bytes(2, "big"))
            if r is None:
                return None
            cache[fid] = r[4] or None
        return cache[fid]

    if "name" not in cache:
        if hidpp(dev, idx, 0, 1) is None:       # ping: device asleep / not paired in this slot
            return
        fi = feature(0x0005)
        name, kind = fallback_name, None
        if fi:
            r = hidpp(dev, idx, fi, 0)
            if r:
                n, raw = r[4], b""
                while len(raw) < n:
                    r2 = hidpp(dev, idx, fi, 1, bytes([len(raw)]))
                    if not r2:
                        break
                    raw += r2[4:20]
                name = raw[:n].decode("utf-8", "ignore").strip() or fallback_name
            t = hidpp(dev, idx, fi, 2)
            kind = LOGI_KINDS.get(t[4]) if t else None
        cache["name"] = name
        cache["kind"] = kind or guess_kind(name)

    key, name, kind = f"logi:{cache['name']}", cache["name"], cache["kind"]
    fi = feature(0x1004)                         # Unified Battery
    if fi:
        r = hidpp(dev, idx, fi, 1)
        if r:
            return report(key, name, kind, r[4], r[6] in (1, 2), ttl=150)
    fi = feature(0x1000)                         # Battery level status
    if fi:
        r = hidpp(dev, idx, fi, 0)
        if r:
            return report(key, name, kind, r[4], r[6] in (1, 2), ttl=150)
    fi = feature(0x1001)                         # Battery voltage
    if fi:
        r = hidpp(dev, idx, fi, 0)
        if r:
            mv = (r[4] << 8) | r[5]
            return report(key, name, kind, voltage_to_percent(mv), bool(r[6] & 0x80), ttl=150)
    fi = feature(0x1F20)                         # ADC measurement (G headsets)
    if fi:
        r = hidpp(dev, idx, fi, 0)
        if r:
            mv = (r[4] << 8) | r[5]
            if mv:
                return report(key, name, kind, voltage_to_percent(mv), r[6] == 3, ttl=150)


def logitech_thread():
    caches = {}
    while True:
        try:
            for info in hid.enumerate(0x046D):
                if (info["usage_page"], info["usage"]) not in ((0xFF00, 0x0002), (0xFF43, 0x0202)):
                    continue
                with hid_lock:
                    try:
                        dev = open_path(info["path"])
                    except OSError:
                        continue
                    try:
                        drain(dev)
                        receiver = "receiver" in (info["product_string"] or "").lower()
                        for idx in (range(1, 7) if receiver else (0xFF,)):
                            c = caches.setdefault((info["path"], idx), {})
                            try:
                                logi_poll(dev, idx, c, hid_name(info))
                            except OSError:
                                caches.pop((info["path"], idx), None)
                    finally:
                        dev.close()
        except Exception:
            pass
        time.sleep(60)


# ---------- Razer (OpenRazer protocol, 90-byte feature report) ----------
def razer_cmd(dev, tid, cls, cmd, size):
    rep = bytearray(90)
    rep[1], rep[5], rep[6], rep[7] = tid, size, cls, cmd
    crc = 0
    for b in rep[2:88]:
        crc ^= b
    rep[88] = crc
    dev.send_feature_report(bytes([0]) + bytes(rep))
    for _ in range(10):
        time.sleep(0.03)
        r = bytes(dev.get_feature_report(0, 91))
        r = r[1:] if len(r) == 91 else r
        if len(r) < 90 or r[6] != cls or r[7] != cmd:
            return None
        if r[0] == 0x01:            # busy
            continue
        return r if r[0] == 0x02 else None
    return None


def razer_thread():
    working = {}            # (vid,pid,serial) -> (path, tid)
    while True:
        try:
            infos = hid.enumerate(0x1532)
            for info in infos:
                dev_id = (info["product_id"], info["serial_number"])
                cand = [working[dev_id]] if dev_id in working else \
                    [(i["path"], t) for i in infos if (i["product_id"], i["serial_number"]) == dev_id
                     for t in (0x1F, 0x3F, 0xFF, 0x08)]
                for path, tid in cand:
                    with hid_lock:
                        try:
                            dev = open_path(path)
                        except OSError:
                            continue
                        try:
                            r = razer_cmd(dev, tid, 0x07, 0x80, 0x02)
                            if r is None:
                                continue
                            c = razer_cmd(dev, tid, 0x07, 0x84, 0x02)
                        except OSError:
                            continue
                        finally:
                            dev.close()
                    working[dev_id] = (path, tid)
                    name = hid_name(info)
                    report(f"razer:{info['product_id']:04x}", name, guess_kind(name),
                           r[9] * 100 / 255, bool(c and c[9]), ttl=150)
                    break
                else:
                    working.pop(dev_id, None)
        except Exception:
            pass
        time.sleep(60)


# ---------- Headsets: HyperX / SteelSeries / Corsair (from HeadsetControl) ----------
def _hyperx_alpha(dev):
    q = lambda c: read_match(dev, lambda r: r[:3] == [0x21, 0xBB, c] and len(r) > 3, 2) if \
        dev.write([0x21, 0xBB, c] + [0] * 28) else None
    conn = q(0x03)
    if conn and conn[3] == 0x01:
        return None
    chg = q(0x0C)
    lvl = q(0x0B)
    return (lvl[3], bool(chg and chg[3] == 1)) if lvl else None


def _hyperx_cloud2(dev):
    def q(c):
        dev.write([0x06, 0xFF, 0xBB, c] + [0] * 48)
        return read_match(dev, lambda r: r[:4] == [0x06, 0xFF, 0xBB, c] and len(r) >= 8)
    lvl, chg = q(0x02), q(0x03)
    return (lvl[7], bool(chg and chg[4] == 1)) if lvl else None


def _hyperx_cloud2_kingston(dev):
    def q(c):
        dev.read(64, 50)
        dev.write([0x06, 0x00, 0x02, 0x00, 0x9A, 0x00, 0x00, 0x68, 0x4A, 0x8E, 0x0A, 0, 0, 0, 0xBB, c, 0] + [0] * 45)
        return read_match(dev, lambda r: len(r) >= 8 and r[0] == 0x0B and r[2] == 0xBB and r[3] == c)
    lvl, chg = q(0x02), q(0x03)
    return (lvl[7], bool(chg and chg[4] == 1)) if lvl else None


def _hyperx_flight(dev):
    dev.write([0x21, 0xFF, 0x05] + [0] * 17)
    r = read_match(dev, lambda r: len(r) in (15, 20), 2)
    if not r:
        return None
    mv = (r[3] << 8) | r[4]
    if mv > 0x100B:
        return (100, True)
    if mv <= 3648:
        p = 0.00125 * mv
    elif mv > 3975:
        p = 100
    else:
        v = mv
        p = 0.00000002547505 * v ** 4 - 0.0003900299 * v ** 3 + 2.238321 * v ** 2 - 5706.256 * v + 5452299.0
    return (round(p), False)


SS_NOVA7_DISCRETE = {0x2202, 0x2206, 0x220A, 0x223A, 0x227A, 0x22A4}


def _ss_nova7(dev, pid):
    dev.write([0x00, 0xB0])
    r = read_match(dev, lambda r: len(r) >= 4)
    if not r or r[3] == 0x00:
        return None
    lvl = r[2] * 25 if pid in SS_NOVA7_DISCRETE else r[2]
    return (lvl, r[3] in (0x01, 0x02))


def _ss_nova5(dev, _pid):
    dev.write([0x00, 0xB0])
    r = read_match(dev, lambda r: len(r) >= 16)
    if not r or r[1] == 0x02:
        return None
    return (r[3], r[4] == 0x01)


def _ss_nova_pro(dev):
    dev.write([0x06, 0xB0])
    r = read_match(dev, lambda r: len(r) >= 16)
    if not r or r[15] == 0x01:
        return None
    return (r[6] * 100 / 8, r[15] == 0x02)


def _ss_arctis7(dev):
    dev.write([0x06, 0x18])
    r = read_match(dev, lambda r: len(r) >= 3)
    return (r[2], None) if r else None


def _ss_arctis1(dev):
    dev.write([0x06, 0x12])
    r = read_match(dev, lambda r: len(r) >= 4)
    if not r or r[2] == 0x01:
        return None
    return (r[3], None)


def _ss_arctis9(dev):
    dev.write([0x00, 0x20])
    r = read_match(dev, lambda r: len(r) >= 5)
    if not r:
        return None
    return ((r[3] - 0x64) * 100 / (0x9A - 0x64), r[4] == 0x01)


def _corsair(dev):
    dev.write([0xC9, 0x64])
    r = read_match(dev, lambda r: len(r) >= 5)
    if not r or r[4] == 0:
        return None
    return (r[2] & 0x7F, r[4] in (4, 5))


SS = 0x1038
HEADSETS = [
    # vid, pids, (usage_page, usage) or None, interface or None, handler(dev, pid)
    (0x03F0, {0x098D}, None, None, lambda d, p: _hyperx_alpha(d)),
    (0x03F0, {0x0696, 0x018B}, (0xFF90, 0x0303), 0, lambda d, p: _hyperx_cloud2(d)),
    (0x0951, {0x1718}, None, None, lambda d, p: _hyperx_cloud2_kingston(d)),
    (0x0951, {0x16C4, 0x1723}, None, None, lambda d, p: _hyperx_flight(d)),
    (SS, {0x2202, 0x22A1, 0x227E, 0x2206, 0x2258, 0x229E, 0x22AD, 0x223A, 0x22A9, 0x227A, 0x22A4, 0x22A5,
          0x220A, 0x22A7, 0x2298}, (0xFFC0, 0x0001), 3, _ss_nova7),
    (SS, {0x2232, 0x2253}, (0xFFC0, 0x0001), 3, _ss_nova5),
    (SS, {0x12E0, 0x12E5}, None, 4, lambda d, p: _ss_nova_pro(d)),
    (SS, {0x1260, 0x12AD, 0x1252, 0x1280}, None, 5, lambda d, p: _ss_arctis7(d)),
    (SS, {0x12B3, 0x12B6, 0x12D7, 0x12D5}, (0xFF43, 0x0202), 3, lambda d, p: _ss_arctis1(d)),
    (SS, {0x12C2}, None, 0, lambda d, p: _ss_arctis9(d)),
    (0x1B1C, {0x1B1C, 0x1B27, 0x0A14, 0x0A16, 0x0A17, 0x0A1D, 0x0A1A, 0x1B2A, 0x1B23, 0x1B29, 0x0A55, 0x0A51,
              0x0A52, 0x0A38, 0x0A4F, 0x0A2B, 0x0A75, 0x0A56}, (0xFFC5, 0x0001), 3, lambda d, p: _corsair(d)),
]


def headset_thread():
    while True:
        try:
            infos = hid.enumerate()
            for vid, pids, usage, iface, handler in HEADSETS:
                mine = [i for i in infos if i["vendor_id"] == vid and i["product_id"] in pids]
                if not mine:
                    continue
                pick = [i for i in mine if (usage is None or (i["usage_page"], i["usage"]) == usage)
                        and (iface is None or i["interface_number"] == iface)]
                if usage is None and iface is None:
                    pick = [i for i in mine if i["usage_page"] >= 0xFF00] or mine
                for info in pick:
                    with hid_lock:
                        try:
                            dev = open_path(info["path"])
                        except OSError:
                            continue
                        try:
                            drain(dev)
                            res = handler(dev, info["product_id"])
                        except OSError:
                            res = None
                        finally:
                            dev.close()
                    if res:
                        name = hid_name(info)
                        report(f"headset:{vid:04x}:{info['product_id']:04x}", name, "headphones",
                               res[0], res[1], ttl=150)
                        break
        except Exception:
            pass
        time.sleep(60)


# ---------- Generic HID: Battery Strength (0x06:0x20) / Battery System page (0x85) ----------
U_BATT_STRENGTH, U_REL_SOC, U_ABS_SOC, U_CHARGING = 0x00060020, 0x00850064, 0x00850065, 0x00850044


def parse_descriptor(desc):
    """Return {(kind, report_id): [(usage, bit_offset, bit_size, logical_max), ...]} for battery usages."""
    out = {}
    g = dict(page=0, size=0, count=0, rid=0, lmax=0)
    stack, usages, umin, offsets = [], [], None, {}
    i = 0
    while i < len(desc):
        b = desc[i]
        if b == 0xFE:
            i += 3 + (desc[i + 1] if i + 1 < len(desc) else 0)
            continue
        sz = (0, 1, 2, 4)[b & 3]
        typ, tag = (b >> 2) & 3, b >> 4
        val = int.from_bytes(bytes(desc[i + 1:i + 1 + sz]), "little")
        i += 1 + sz
        if typ == 1:
            if tag == 0:
                g["page"] = val
            elif tag == 2:
                g["lmax"] = val
            elif tag == 7:
                g["size"] = val
            elif tag == 8:
                g["rid"] = val
            elif tag == 9:
                g["count"] = val
            elif tag == 10:
                stack.append(dict(g))
            elif tag == 11 and stack:
                g = stack.pop()
        elif typ == 2:
            full = val if sz == 4 else (g["page"] << 16) | val
            if tag == 0:
                usages.append(full)
            elif tag == 1:
                umin = full
            elif tag == 2 and umin is not None:
                usages.extend(range(umin, min(full, umin + 256) + 1))
                umin = None
        elif typ == 0:
            if tag in (8, 9, 11):
                kind = {8: "in", 9: "out", 11: "feat"}[tag]
                key = (kind, g["rid"])
                off = offsets.get(key, 0)
                const = val & 1
                if kind != "out" and not const:
                    for n in range(g["count"]):
                        u = usages[min(n, len(usages) - 1)] if usages else None
                        if u in (U_BATT_STRENGTH, U_REL_SOC, U_ABS_SOC, U_CHARGING):
                            out.setdefault(key, []).append((u, off + n * g["size"], g["size"], g["lmax"]))
                offsets[key] = off + g["size"] * g["count"]
            usages, umin = [], None
    return out


def extract(data, bit, size):
    v = int.from_bytes(bytes(data), "little")
    return (v >> bit) & ((1 << size) - 1)


SKIP_GENERIC = {0x046D, 0x1532, 0x05AC}      # handled by specific sources


def hid_thread():
    cache = {}          # path -> parsed descriptor (or {})
    while True:
        try:
            infos = hid.enumerate()
            for info in infos:
                if info["vendor_id"] in SKIP_GENERIC or (info["vendor_id"], info["product_id"]) == (0x1D57, 0xFA60):
                    continue
                path = info["path"]
                if path in cache and not cache[path]:
                    continue
                with hid_lock:
                    try:
                        dev = open_path(path)
                    except OSError:
                        cache[path] = {}
                        continue
                    try:
                        if path not in cache:
                            try:
                                cache[path] = parse_descriptor(dev.get_report_descriptor())
                            except (OSError, ValueError, IndexError):
                                cache[path] = {}
                        found = cache[path]
                        if not found:
                            continue
                        level, charging = None, None
                        for (kind, rid), fields in found.items():
                            if kind == "feat":
                                nbytes = max(o + s for _u, o, s, _m in fields) // 8 + 1
                                data = bytes(dev.get_feature_report(rid, nbytes + 1))[1:]
                            else:
                                r = read_match(dev, lambda r: rid == 0 or r[0] == rid, 3)
                                if not r:
                                    continue
                                data = bytes(r[1:] if rid else r)
                            for u, off, size, lmax in fields:
                                v = extract(data, off, size)
                                if u == U_CHARGING:
                                    charging = bool(v)
                                elif lmax and lmax != 100:
                                    level = v * 100 / lmax
                                else:
                                    level = v
                    except OSError:
                        continue
                    finally:
                        dev.close()
                if level is not None and 0 < level <= 100:
                    name = hid_name(info)
                    kinds = {(i["usage_page"], i["usage"]) for i in infos
                             if (i["vendor_id"], i["product_id"]) == (info["vendor_id"], info["product_id"])}
                    kind = ("mouse" if (1, 2) in kinds else "keyboard" if (1, 6) in kinds else
                            "gamepad" if (1, 4) in kinds or (1, 5) in kinds else guess_kind(name))
                    report(f"hid:{info['vendor_id']:04x}:{info['product_id']:04x}", name, kind,
                           level, charging, ttl=150)
        except Exception:
            pass
        time.sleep(60)


# ---------- X11SE 2.4G receiver: vendor report 0x03 on usage page 0x0A ----------
def x11se_thread():
    while True:
        try:
            info = next(d for d in hid.enumerate(0x1D57, 0xFA60) if d["usage_page"] == 0x0A)
            dev = open_path(info["path"])
            last_raw = None
            while True:
                r = dev.read(64, 5000)
                if not (r and r[0] == 0x03 and len(r) >= 5):
                    continue
                raw = bytes(r[:5])
                if raw != last_raw:
                    with open(LOG, "a") as f:
                        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {raw.hex()}\n")
                    last_raw = raw
                # charging flag in this report is unknown yet -> guessed from a rising level
                report("x11se", "X11SE Mouse", "mouse", r[4])
        except Exception:
            time.sleep(5)


ALL_THREADS = (bt_thread, ble_thread, logitech_thread, razer_thread, headset_thread, hid_thread, x11se_thread)


def start_all():
    for target in ALL_THREADS:
        threading.Thread(target=target, daemon=True).start()
