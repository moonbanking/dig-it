#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["esptool>=5,<6", "pyserial>=3.5"]
# ///
"""Install and set up an NM-CYD miner over its USB cable.

    python tools/nmcyd.py ports                      which USB port, which chip
    python tools/nmcyd.py backup                     save the whole flash first
    python tools/nmcyd.py flash                      install this firmware
    python tools/nmcyd.py wifi                       network, password not shown
    python tools/nmcyd.py configure wallet=... pool=host:port
    python tools/nmcyd.py status                     is it mining?

Once it is on the network, configure, settings and status also work without the
cable: add --host and the address at the top of its screen.

"settings" lists what can be configured, "restore FILE" puts a backup back.
Step by step, also for AI assistants: AGENTS.md.
"""
import argparse
import base64
import datetime
import getpass
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUPS = os.path.join(ROOT, "backups")
SECRETS = os.path.join(ROOT, "secrets.local.json")
DEFAULT_ENV = "NM-CYD"

# Flash layout of the factory image. NVS (0x9000-0xE000) is left out on
# purpose: the Wi-Fi network the miner already knows is kept there.
PIECES = [(0x1000, 0x8000), (0x8000, 0x9000), (0xE000, 0x10000), (0x10000, None)]
PARTITION_TABLE = (0x8000, 0xC00)
OLD_DATA = [(0x310000, 0xE0000), (0x3F0000, 0x10000)]  # settings and core dump areas

USB_CHIPS = {0x1A86: "CH340", 0x10C4: "CP210x", 0x0403: "FTDI", 0x303A: "Espressif"}

ZONES = {"eastern": -5, "central": -6, "mountain": -7, "pacific": -8, "alaska": -9, "hawaii": -10}
CURRENCIES = "usd gbp eur cad aud nzd chf jpy cny inr krw sgd hkd brl mxn sek nok"


class Problem(Exception):
    """Something the person or the assistant has to act on."""


# ------------------------------------------------------------- the settings --

def on_off(text):
    if text.lower() in ("on", "true", "yes", "1"):
        return True
    if text.lower() in ("off", "false", "no", "0"):
        return False
    raise ValueError("on or off")


def number(lo, hi):
    def parse(text):
        value = int(text)
        if not lo <= value <= hi:
            raise ValueError(f"{lo} to {hi}")
        return value
    parse.about = f"{lo} to {hi}"
    return parse


def text(longest):
    def parse(value):
        if len(value) > longest or not all(" " <= c <= "~" for c in value):
            raise ValueError(f"up to {longest} plain ASCII characters")
        return value
    parse.about = f"text, up to {longest} characters"
    return parse


def zone(value):
    if value.lower() in ZONES:
        return ZONES[value.lower()]
    if not re.fullmatch(r"[+-]?\d{1,2}", value):
        raise ValueError("one of " + ", ".join(ZONES) + ", or whole hours from UTC (-12 to 14)")
    return number(-12, 14)(value)


def miner_name(value):
    value = " ".join(value.split())  # as the firmware stores it
    if not value:
        raise ValueError("1 to 16 characters")
    return text(16)(value)


def currency(value):
    if value.lower() not in CURRENCIES.split():
        raise ValueError("one of " + CURRENCIES)
    return value.lower()


def led_color(value):
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        raise ValueError("a colour like #ff8800")
    return int(value.lstrip("#"), 16)


def led_mode(value):
    names = ["off", "status", "steady"]
    if value.lower() not in names:
        raise ValueError("off, status or steady")
    return names.index(value.lower())


BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def valid_segwit(address):
    if address.lower() != address and address.upper() != address:
        return False
    data = [BECH32.find(c) for c in address.lower()[3:]]
    if len(data) < 14 or -1 in data:
        return False
    chk = 1
    for v in [3, 3, 0, 2, 3] + data:  # "bc" expanded
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i, g in enumerate((0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)):
            chk ^= g if top >> i & 1 else 0
    version = data[0]
    if version > 16 or chk != (1 if version == 0 else 0x2BC830A3):
        return False
    bits = "".join(f"{v:05b}" for v in data[1:-6])
    size, spare = divmod(len(bits), 8)
    if spare > 4 or "1" in bits[len(bits) - spare:]:
        return False
    return size in (20, 32) if version == 0 else 2 <= size <= 40


def valid_base58(address):
    n = 0
    for c in address:
        if c not in BASE58:
            return False
        n = n * 58 + BASE58.index(c)
    try:
        raw = n.to_bytes(25, "big")
    except OverflowError:
        return False
    digest = hashlib.sha256(hashlib.sha256(raw[:21]).digest()).digest()
    return raw[0] in (0, 5) and digest[:4] == raw[21:]


def wallet(value):
    """The checksum catches a mistyped (or misremembered) address."""
    ok = valid_segwit(value) if value.lower().startswith("bc1") else valid_base58(value)
    if not ok:
        raise ValueError("a valid Bitcoin mainnet address; this one's checksum is wrong. "
                         "Copy it again from the wallet, never type or guess it")
    return value


def pool_host(value):
    value = re.sub(r"^stratum\+tcp://|^tcp://", "", value.strip())
    if re.match(r"^[a-z+0-9]+://", value):
        raise ValueError("host:port of a plain Stratum pool (no TLS)")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,127}", value):
        raise ValueError("a host name or an IP address")
    if value == "localhost" or value.startswith("127."):
        raise ValueError("the address the pool's computer has on your network, such as 192.168.1.10; "
                         f"for the miner, {value} is the miner itself")
    return value


# name: (key in the config file, parser, what it is)
SETTINGS = {
    "wallet": ("btcString", wallet, "Bitcoin address that gets paid (some pools take address.workername: use worker=)"),
    "pool": ("poolString", pool_host, "your pool as host:port, for example 192.168.1.10:3333"),
    "pool_port": ("portNumber", number(1, 65535), "pool port, if not given with pool="),
    "pool_password": ("poolPassword", text(79), 'pool password, nearly always "x"'),
    "backup_pool": ("backupPoolString", pool_host, "used while the pool is down; host:port, or none"),
    "backup_pool_port": ("backupPortNumber", number(1, 65535), "backup pool port"),
    "backup_pool_password": ("backupPoolPassword", text(79), "backup pool password"),
    "name": ("minerName", miner_name, "name at the top left of the screen, up to 16 characters"),
    "timezone": ("gmtZone", zone, "eastern, central, mountain, pacific, alaska, hawaii, or the standard (winter) UTC offset"),
    "currency": ("currency", currency, CURRENCIES),
    "flip": ("flipDisplay", on_off, "turn the picture 180 degrees"),
    "invert": ("invertColors", on_off, "invert the colours, if they look like a photo negative"),
    "brightness": ("Brightness", number(0, 255), "backlight"),
    "screen_timeout": ("screenTimeout", number(0, 1440), "minutes until the screen goes dark, 0 = never"),
    "night_dim": ("nightDim", on_off, "dim from sunset to sunrise (needs latitude and longitude)"),
    "night_brightness": ("nightBrightness", number(1, 255), "backlight at night"),
    "night_fade": ("nightFade", number(1, 240), "minutes the dimming takes"),
    "latitude": ("latitude", float, "degrees, north positive"),
    "longitude": ("longitude", float, "degrees, east positive"),
    "led": ("ledMode", led_mode, "LED on the back: off, status or steady"),
    "led_color": ("ledColor", led_color, "for example #ff8800"),
    "led_brightness": ("ledBrightness", number(1, 255), "LED brightness"),
    "led_off_with_screen": ("ledScreenOff", on_off, "LED off while the screen is off"),
    "save_stats": ("saveStatsToNVS", on_off, "keep best difficulty and counters across restarts"),
    "mqtt": ("mqttEnabled", on_off, "publish to MQTT (Home Assistant)"),
    "mqtt_host": ("mqttHost", text(64), "MQTT broker"),
    "mqtt_port": ("mqttPort", number(1, 65535), "MQTT port"),
    "mqtt_user": ("mqttUser", text(64), "MQTT user"),
    "mqtt_topic": ("mqttTopic", text(64), "MQTT topic, empty = automatic"),
}
# Only from the hidden prompt or the secrets file, never on the command line,
# where the shell's history and an assistant's transcript would keep them.
SECRET_KEYS = {"web_password": "webPassword", "mqtt_password": "mqttPass"}


def parse_settings(pairs):
    out, worker = {}, None
    for pair in pairs:
        name, eq, value = pair.partition("=")
        name = name.strip().lower().replace("-", "_")
        if name in SECRET_KEYS or name.startswith("wifi"):
            raise Problem(f"{name} is not accepted on the command line. Use the wifi command or --secrets.")
        if name == "worker" and eq:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,15}", value):
                raise Problem("worker: up to 15 letters, digits, - or _")
            worker = value
            continue
        if not eq or name not in SETTINGS:
            raise Problem(f'"{pair}" is not a setting. Run the settings command for the list; the form is name=value.')
        key, parse, _ = SETTINGS[name]
        if name in ("pool", "backup_pool"):
            if name == "backup_pool" and value.lower() in ("none", ""):
                out[key] = ""
                continue
            host, colon, port = value.rpartition(":")
            if colon and port.isdigit():
                value = host
                out["portNumber" if name == "pool" else "backupPortNumber"] = number(1, 65535)(port)
        try:
            out[key] = parse(value)
        except ValueError as e:
            raise Problem(f"{name}: must be {e}")
    if worker:
        if "btcString" not in out:
            raise Problem("worker= needs wallet= with it")
        out["btcString"] += "." + worker
    return out


def read_secrets(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        raise Problem(f"{path} does not exist. Copy tools/secrets.example.json to {SECRETS} and have the owner fill it in.")
    except ValueError:
        raise Problem(f"{path} is not valid JSON. The owner has to correct it (its text is not shown here).")
    known = {"wifi_ssid", "wifi_password", *SECRET_KEYS}
    unknown = [k for k in data if k not in known]
    if unknown:
        raise Problem(f"{path}: unknown entries {', '.join(unknown)}; known are {', '.join(sorted(known))}")
    data = {k: v for k, v in data.items() if v != "" or k == "wifi_password"}
    if any("CHANGE ME" in str(v) for v in data.values()):
        raise Problem(f"{path} still has a CHANGE ME in it. Fill it in, or make the entry empty.")
    if "wifi_ssid" not in data:
        data.pop("wifi_password", None)
    elif "wifi_password" not in data:
        raise Problem(f"{path}: wifi_ssid needs wifi_password with it (empty for an open network)")
    return data


# ------------------------------------------------------------ the USB cable --

def find_port(wanted):
    if wanted:
        return wanted
    from serial.tools import list_ports
    found = [p for p in list_ports.comports() if p.vid in USB_CHIPS]
    if not found:
        raise Problem("No miner on USB. Plug it in with a data cable (some only charge), directly and not through a hub. "
                      "Windows and older macOS may need the CH340 driver from wch-ic.com.")
    if len(found) > 1:
        raise Problem("Several USB serial devices, choose one with --port:\n" +
                      "\n".join(f"  {p.device}  {USB_CHIPS[p.vid]}  {p.description}" for p in found))
    return found[0].device


def port_problem(port, error):
    message = str(error)
    if "ermission" in message or "Access is denied" in message:
        if sys.platform.startswith("linux"):
            return Problem(f"No access to {port}. For now: sudo setfacl -m u:$USER:rw {port}   "
                           "For good: add the user to the group that owns it (ls -l shows it: dialout or uucp), then log in again.")
        return Problem(f"{port} is in use by another program: close serial monitors and web flashers.")
    if "usy" in message:
        return Problem(f"{port} is in use by another program: close serial monitors and web flashers.")
    return Problem(f"{port}: {message}")


class Miner:
    """The firmware's own configuration channel (src/serialConfig.cpp)."""

    def __init__(self, port):
        import serial
        self.port = port
        self.serial = serial.Serial()
        self.serial.port, self.serial.baudrate, self.serial.timeout = port, 115200, 0.2
        try:
            self.serial.open()
            # The two lines are wired to reset (RTS) and boot mode (DTR) and do
            # nothing while they are equal. In this order opening the port
            # doesn't restart the miner; lowering DTR first would.
            self.serial.rts = False
            self.serial.dtr = False
        except (serial.SerialException, OSError) as e:
            raise port_problem(port, e)
        self.pending = b""

    def close(self):
        self.serial.close()

    def lines(self, seconds):
        import serial
        end = time.time() + seconds
        while time.time() < end:
            try:
                self.pending += self.serial.read(self.serial.in_waiting or 1)
            except (serial.SerialException, OSError) as e:
                raise port_problem(self.port, e)
            while b"\n" in self.pending:
                line, self.pending = self.pending.split(b"\n", 1)
                yield line.decode("utf-8", "replace").strip()

    def ask(self, command, argument=None, seconds=8.0):
        """The reply, or None when there is none."""
        line = "CFG " + command
        if argument is not None:
            line += " " + json.dumps(argument, separators=(",", ":"))
        if len(line) > 1000:
            raise Problem("too long for one command")
        self.serial.write(b"\n" + line.encode() + b"\n")
        for got in self.lines(seconds):
            if got.startswith("@CFG "):
                try:
                    reply = json.loads(got[5:])
                except ValueError:
                    continue
                if reply.get("cmd") in (command, ""):
                    if not reply.get("ok"):
                        raise Problem(f"The miner refused {command}: {reply.get('error')}")
                    return reply
        return None

    def wait(self, seconds=30):
        """Opening the port can restart the board, so keep asking for a while."""
        end = time.time() + seconds
        while time.time() < end:
            info = self.ask("INFO", seconds=2)
            if info:
                return info
        raise Problem("The miner does not answer. It either runs another firmware (install this one with the flash command) "
                      "or did not start: see its log with the log command.")

    def must(self, command, argument=None):
        reply = self.ask(command, argument)
        if reply is None:
            raise Problem(f"No answer to {command}. Nothing says it was saved: run the command again.")
        return reply

    def save_settings(self, changes):
        """In portions that fit the miner's receive buffer."""
        part = {}
        for key, value in changes.items():
            if part and len(json.dumps({**part, key: value})) > 700:
                self.must("SET", part)
                part = {}
            part[key] = value
        if part:
            self.must("SET", part)

    def restart(self):
        self.must("RESTART")
        time.sleep(2)
        self.pending = b""
        self.serial.reset_input_buffer()


class NetworkMiner:
    """The same settings over the network (/api/settings), while it mines."""

    def __init__(self, host, secrets):
        self.host = host
        self.passwords = ["MineYourCoins"]  # until the owner changes it
        if secrets.get("web_password"):
            self.passwords.append(secrets["web_password"])

    def request(self, path, data=None):
        request = urllib.request.Request(f"http://{self.host}{path}", method="GET" if data is None else "POST")
        if data is not None:
            request.data = json.dumps(data).encode()
            request.add_header("Content-Type", "application/json")
        while True:
            login = base64.b64encode(f"admin:{self.passwords[0]}".encode()).decode()
            request.add_header("Authorization", "Basic " + login)
            try:
                with urllib.request.urlopen(request, timeout=10) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    self.passwords.pop(0)
                    if not self.passwords:
                        if not sys.stdin.isatty():
                            raise Problem("The settings page has a password of the owner's. They can run this command in their own "
                                          "terminal, which asks for it, or put it in the secrets file as web_password (--secrets).")
                        self.passwords.append(getpass.getpass("Password of the miner's settings page (not shown): "))
                    continue
                if e.code == 404:
                    raise Problem(f"{self.host} answers, but its firmware can't be configured over the network. "
                                  "Is it the miner? Update it with the flash command.")
                try:
                    reason = json.load(e)["error"]
                except (ValueError, KeyError):
                    reason = str(e)
                raise Problem(f"The miner refused it: {reason}")
            except (OSError, ValueError) as e:
                raise Problem(f"No answer from {self.host}: {e}. The address is at the top of the miner's screen.")

    def request_after_restart(self, path):
        for _ in range(12):
            time.sleep(2)
            try:
                return self.request(path)
            except Problem:
                pass
        return self.request(path)

    def follow_up(self, seconds=90):
        """Changes apply while it runs; flip and invert restart it."""
        end, status = time.time() + seconds, None
        time.sleep(4)
        while time.time() < end:
            try:
                status = self.request("/api/status")
                if status["pool"].get("authorized") and status["hashrate_khs"] > 100:
                    print_status(status)
                    return
            except Problem:
                pass  # restarting
            time.sleep(3)
        if status:
            print_status(status)
        raise Problem("Saved, but it is not mining. Check the pool's address and port, and the wallet address.")


def esptool(port, *args, capture=False, baud=460800):
    command = [sys.executable, "-m", "esptool", "--chip", "esp32", "--port", port, "--baud", str(baud), *map(str, args)]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.STDOUT if capture else None)
    if result.returncode:
        if capture:
            if "ermission" in result.stdout:
                raise port_problem(port, result.stdout)
            print(result.stdout[-1500:])
        raise Problem("esptool failed. Close other programs that use the port, try another cable or add --baud 115200; "
                      "if it can't connect, hold the BOOT button while it says Connecting.")
    return result.stdout or ""


def describe_chip(port, baud):
    out = esptool(port, "flash-id", capture=True, baud=baud)
    size = re.search(r"flash size:\s*(\d+)MB", out)
    chip = re.search(r"Chip type:\s*(.+)", out)
    return (chip.group(1).strip() if chip else "ESP32"), int(size.group(1)) if size else 0


# ------------------------------------------------------------- the commands --

def cmd_ports(args):
    from serial.tools import list_ports
    found = [p for p in list_ports.comports() if p.vid is not None]
    for p in found:
        print(f"{p.device}  {USB_CHIPS.get(p.vid, 'other')}  {p.description}")
    port = find_port(args.port)
    chip, size = describe_chip(port, args.baud)
    print(f"\n{port}: {chip}, {size} MB flash")
    if size != 4:
        print("The NM-CYD has 4 MB. Make sure this is the right board.")
    try:
        miner = Miner(port)
        info = miner.wait(25)
        miner.close()
        print(f"Runs this firmware: {info['build']} {info['firmware']}")
    except Problem:
        print("Does not run this firmware (yet). Next: backup, then flash.")


def cmd_backup(args):
    port = find_port(args.port)
    chip, size = describe_chip(port, args.baud)
    os.makedirs(BACKUPS, exist_ok=True)
    os.chmod(BACKUPS, 0o700)
    path = args.file or os.path.join(BACKUPS, f"miner-{datetime.datetime.now():%Y-%m-%d-%H%M%S}.bin")
    if os.path.exists(path):
        raise Problem(f"{path} exists already")
    print(f"Reading {size} MB from {chip}: takes about two minutes...")
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    try:
        esptool(port, "read-flash", "0", hex(size << 20), path, baud=args.baud)
        if os.path.getsize(path) != size << 20:
            raise Problem("The backup is incomplete.")
    except Problem:
        os.remove(path)
        raise
    print(f"\nSaved: {path}\nIt contains the owner's Wi-Fi password: keep it private, don't upload it.")


def newest_image(env):
    found = glob.glob(os.path.join(ROOT, "firmware", "*", env + "_factory.bin"))
    if not found:
        raise Problem(f"No {env}_factory.bin in firmware/. Build it (pio run -e {env}) or download it "
                      "from the project's releases and give it with --image.")
    return max(found, key=os.path.getmtime)


def cmd_flash(args):
    path = args.image or newest_image(args.env)
    with open(path, "rb") as f:
        image = f.read()
    if len(image) < 0x20000 or image[0x1000] != 0xE9 or image[0x8000:0x8002] != b"\xaa\x50" or image[0x10000] != 0xE9:
        raise Problem(f"{path} is not a factory image (it needs the boot loader and the partition table in it).")
    if not args.no_backup and not glob.glob(os.path.join(BACKUPS, "*.bin")):
        raise Problem("No backup in backups/ yet. Run the backup command first, it is the only way back to the "
                      "original firmware. (--no-backup if the owner already has one, or does not want it.)")
    port = find_port(args.port)
    chip, size = describe_chip(port, args.baud)
    if size < 4:
        raise Problem(f"{chip} with {size} MB flash: this firmware needs 4 MB.")
    print(f"Image: {path}\nBoard: {chip}, {size} MB, on {port}\n")

    with tempfile.TemporaryDirectory() as tmp:
        table = os.path.join(tmp, "table.bin")
        start, length = PARTITION_TABLE
        esptool(port, "read-flash", hex(start), hex(length), table, capture=True, baud=args.baud)
        with open(table, "rb") as f:
            same_layout = f.read() == image[start:start + length]
        if args.erase:
            print("Erasing everything, the saved Wi-Fi network and settings too...")
            esptool(port, "erase-flash", capture=True, baud=args.baud)
        elif not same_layout:
            print("Coming from another firmware: clearing its data (the saved Wi-Fi network is kept)...")
            for start, length in OLD_DATA:
                esptool(port, "erase-region", hex(start), hex(length), capture=True, baud=args.baud)
        else:
            print("Update: settings and Wi-Fi network are kept.")
        pieces = []
        for start, end in PIECES:
            piece = os.path.join(tmp, f"{start:x}.bin")
            with open(piece, "wb") as f:
                f.write(image[start:end])
            pieces += [hex(start), piece]
        esptool(port, "write-flash", *pieces, baud=args.baud)

    print("\nWritten and verified. Starting (the first start prepares the settings storage)...")
    miner = Miner(port)
    info = miner.wait(60)
    miner.close()
    print_info(info)
    print("Next: " + next_step(info))


def next_step(info):
    if not info["configured"]:
        if info["wifi"]["saved"]:
            return "configure wallet=... pool=host:port (it already knows a Wi-Fi network)"
        return "configure wallet=... pool=host:port, and the Wi-Fi network with the wifi command or --secrets"
    if not info["wifi"]["saved"]:
        return "the Wi-Fi network, with the wifi command or configure --secrets"
    return "status"


def print_info(info):
    wifi = info["wifi"]
    print(f"Firmware {info['build']} {info['firmware']}, settings {'saved' if info['configured'] else 'not made yet'}")
    if wifi["connected"]:
        print(f"Wi-Fi: connected to {wifi['ssid']}, address {wifi['ip']}, signal {wifi['rssi']} dBm")
    else:
        print(f"Wi-Fi: {'saved: ' + wifi['ssid'] + ', not connected' if wifi['saved'] else 'none saved'}")


def follow_up(miner, seconds=100):
    """After a restart: waits until it mines, or says what is missing."""
    miner.wait(30)
    print("Restarted. Waiting for the Wi-Fi and the pool...")
    end = time.time() + seconds
    info, status = None, None
    while time.time() < end:
        info = miner.wait(30)
        if not (info["configured"] and info["wifi"]["saved"]):
            print_info(info)
            print("Next: " + next_step(info))
            return
        if info["mode"] == "running" and info["wifi"]["connected"]:
            status = miner.must("STATUS")["status"]
            if status["pool"].get("authorized") and status["hashrate_khs"] > 100:
                print_status(status)
                return
        time.sleep(3)
    print_info(info)
    if not info["wifi"]["connected"]:
        raise Problem("It can't join the Wi-Fi network. The name or the password is wrong, or it is a 5 GHz network: "
                      "this chip only does 2.4 GHz. Set it again with the wifi command.")
    print_status(status or miner.must("STATUS")["status"])
    raise Problem("On the Wi-Fi, but the pool has not accepted it. Check the pool's address and port, that this "
                  "network can reach it, and the wallet address.")


HIDDEN = set(SECRET_KEYS.values()) | {"poolPassword", "backupPoolPassword"}


def show_changes(before, changes):
    for key, value in changes.items():
        if key in HIDDEN:
            print(f"  {key}: (new password)")
        elif before.get(key) != value:
            print(f"  {key}: {before.get(key)!r} -> {value!r}")
        else:
            print(f"  {key}: {value!r} (as it was)")


def check_saved(after, changes):
    for key, value in changes.items():
        same = abs(after[key] - value) < 1e-3 if isinstance(value, float) else after.get(key) == value
        if key not in HIDDEN and not same:
            raise Problem(f"{key} reads back as {after.get(key)!r}")


def cmd_configure(args):
    changes = parse_settings(args.setting)
    secrets = read_secrets(args.secrets) if args.secrets else {}
    changes.update({SECRET_KEYS[k]: v for k, v in secrets.items() if k in SECRET_KEYS})
    if not changes and "wifi_ssid" not in secrets:
        raise Problem("Nothing to change. Example: configure name=\"Dig It\" timezone=central")

    if args.host:
        if "wifi_ssid" in secrets:
            raise Problem("The Wi-Fi network can only be changed over USB: a mistake would cut the miner off. "
                          "Take wifi_ssid out of the secrets file, or plug it in and leave out --host.")
        network = NetworkMiner(args.host, secrets)
        before = network.request("/api/settings")["settings"]
        show_changes(before, changes)
        network.request("/api/settings", changes)
        check_saved(network.request_after_restart("/api/settings")["settings"], changes)
        print("Saved. Waiting for the pool...")
        network.follow_up()
        return

    miner = Miner(find_port(args.port))
    info = miner.wait()
    before = miner.must("GET")["settings"]
    if not info["configured"] and not {"btcString", "poolString"} <= changes.keys():
        raise Problem("First set-up: both are needed, wallet= (who gets paid) and pool= (your own pool, such as 192.168.1.10:3333).")
    show_changes(before, changes)
    miner.save_settings(changes)
    check_saved(miner.must("GET")["settings"], changes)
    if "wifi_ssid" in secrets:
        miner.must("WIFI", {"ssid": secrets["wifi_ssid"], "password": secrets["wifi_password"]})
        print("  Wi-Fi network: saved")
    print("Saved.")
    miner.restart()
    follow_up(miner)
    miner.close()
    if args.secrets:
        print(f"\nThe passwords are in the miner now: {args.secrets} can be deleted.")


def cmd_wifi(args):
    if not sys.stdin.isatty():
        raise Problem("This command asks for the password, so the owner has to run it in a terminal of their own:\n"
                      "  python tools/nmcyd.py wifi\nor put it in secrets.local.json and use configure --secrets (see AGENTS.md).")
    miner = Miner(find_port(args.port))
    info = miner.wait()
    known = info["wifi"]["ssid"]
    ssid = input(f"Wi-Fi name (2.4 GHz){f' [{known}]' if known else ''}: ") or known
    miner.must("WIFI", {"ssid": ssid, "password": getpass.getpass("Password (not shown): ")})
    if args.web_password:
        first = getpass.getpass("New password for the miner's settings page (not shown): ")
        if first != getpass.getpass("Again: "):
            raise Problem("The two are not the same. The Wi-Fi network was saved, this password was not.")
        miner.must("SET", {"webPassword": first})
    print("Saved.")
    miner.restart()
    follow_up(miner)
    miner.close()


def print_status(s):
    pool, wifi = s["pool"], s["wifi"]
    print(f"""
State:     {s['state']}, up {s['uptime_s'] // 3600} h {s['uptime_s'] % 3600 // 60} min
Hash rate: {s['hashrate_khs']} KH/s now, {s['hashrate_avg_khs']} on average
Pool:      {pool['address']}:{pool['port']}, {'accepted the wallet' if pool.get('authorized') else 'NOT connected'}{' (backup)' if pool['backup'] else ''}
Shares:    {s['shares_accepted']} accepted, {s['shares_rejected']} rejected
Wi-Fi:     {wifi['ssid']}, {wifi['rssi']} dBm
Clock:     {s['clock'].get('time', 'not set yet')} {s['clock'].get('date', '')}
Memory:    {s['free_heap'] // 1024} KB free, {s.get('min_free_heap', 0) // 1024} KB at the lowest
Web page:  http://{wifi['ip']}/  (settings: http://{wifi['ip']}/settings, user admin)""")


def cmd_status(args):
    if args.host:
        try:
            with urllib.request.urlopen(f"http://{args.host}/api/status", timeout=8) as r:
                status = json.load(r)
        except (OSError, ValueError) as e:
            raise Problem(f"No answer from {args.host}: {e}")
    else:
        miner = Miner(find_port(args.port))
        info = miner.wait()
        status = None if info["mode"] == "setup" else miner.must("STATUS")["status"]
        default_password = miner.must("GET").get("defaultWebPassword")
        miner.close()
        if status is None:
            print_info(info)
            print("Next: " + next_step(info) if not (info["configured"] and info["wifi"]["saved"])
                  else "Still connecting to the Wi-Fi.")
            return
    if args.json:
        print(json.dumps(status, indent=2))
        return
    print_status(status)
    if not args.host and default_password:
        print("The settings page still has the default password MineYourCoins: change it there, "
              "with wifi --web-password, or with web_password in the secrets file.")


def cmd_settings(args):
    current = {}
    if args.host:
        secrets = read_secrets(args.secrets) if args.secrets else {}
        current = NetworkMiner(args.host, secrets).request("/api/settings")["settings"]
    elif args.current:
        miner = Miner(find_port(args.port))
        miner.wait()
        current = miner.must("GET")["settings"]
        miner.close()
    for name, (key, parse, about) in SETTINGS.items():
        limits = getattr(parse, "about", "on or off" if parse is on_off else "")
        print(f"{name:22}{about}{f' ({limits})' if limits else ''}")
        if current:
            print(f"{'':22}= {current.get(key)!r}")
    print("\nPasswords (wifi command, or --secrets file): wifi_ssid, wifi_password, " + ", ".join(SECRET_KEYS))


def cmd_log(args):
    miner = Miner(find_port(args.port))
    if args.restart:
        miner.serial.rts = True
        time.sleep(0.1)
        miner.serial.rts = False
    for line in miner.lines(args.seconds):
        if line:
            print(line, flush=True)
    miner.close()


def cmd_restore(args):
    size = os.path.getsize(args.file)
    with open(args.file, "rb") as f:
        f.seek(0x1000)
        ok = f.read(1) == b"\xe9"
    if size not in (4 << 20, 8 << 20, 16 << 20) or not ok:
        raise Problem(f"{args.file} is not a whole-flash backup")
    port = find_port(args.port)
    if describe_chip(port, args.baud)[1] << 20 != size:
        raise Problem("The backup is not as large as this board's flash: it comes from another board.")
    esptool(port, "write-flash", "0", args.file, baud=args.baud)
    print("\nRestored: firmware, settings and Wi-Fi network are as they were in the backup.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--port", help="USB port, when there are several")
    common.add_argument("--baud", type=int, default=460800, help="speed of backup and flash (default 460800)")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    def add(name, function, about):
        p = sub.add_parser(name, parents=[common], help=about, description=about)
        p.set_defaults(run=function)
        return p

    add("ports", cmd_ports, "find the miner and say what it is")
    add("backup", cmd_backup, "save the whole flash to backups/").add_argument("file", nargs="?")
    p = add("flash", cmd_flash, "install or update the firmware; keeps the Wi-Fi network, and on updates the settings")
    p.add_argument("--env", default=DEFAULT_ENV, help="build to install: NM-CYD (default) or NM-CYD-ST7789")
    p.add_argument("--image", help="a _factory.bin instead of the newest one in firmware/")
    p.add_argument("--erase", action="store_true", help="erase the whole flash first")
    p.add_argument("--no-backup", action="store_true", help="go ahead without a backup")
    p = add("configure", cmd_configure, "change settings: name=value ...; restarts and checks that it mines")
    p.add_argument("setting", nargs="*")
    p.add_argument("--secrets", help="JSON file with wifi_ssid, wifi_password, web_password, mqtt_password")
    p.add_argument("--host", help="over the network instead of USB, without interrupting it")
    p = add("wifi", cmd_wifi, "ask for the Wi-Fi network; the password is not shown")
    p.add_argument("--web-password", action="store_true", help="also set the settings page's password")
    p = add("status", cmd_status, "is it mining?")
    p.add_argument("--host", help="ask over the network instead of USB")
    p.add_argument("--json", action="store_true")
    p = add("settings", cmd_settings, "list the settings")
    p.add_argument("--current", action="store_true", help="with the miner's values")
    p.add_argument("--host", help="with the values of the miner at this address")
    p.add_argument("--secrets", help="JSON file with the settings page's web_password")
    p = add("log", cmd_log, "print the miner's log")
    p.add_argument("seconds", nargs="?", type=float, default=20)
    p.add_argument("--restart", action="store_true")
    add("restore", cmd_restore, "write a backup back").add_argument("file")

    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # in order with esptool's output, also in a pipe
    try:
        args.run(args)
    except Problem as e:
        print(f"\nERROR: {e}", file=sys.stderr)
        return 1
    except ImportError as e:
        print(f"\nERROR: {e}. Install the requirements: pip install \"esptool>=5,<6\" pyserial", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:  # output cut short by head or a pager
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
