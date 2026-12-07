#!/usr/bin/env python3
"""Replace the 128x64 opening image (0/0/0.png) in an Arduboy FX flashcart."""
import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path


SCREEN = (128, 64)
PAGE = 256
IMAGE_END = 5 * PAGE
BLOCK = 65536
ACK = b"\r"
BUILDER = Path(__file__).resolve().parent / "vendor/mrblinky/flashcart-builder.py"

# Bootloader/application USB identities from Mr.Blinky's Arduboy Python Utilities.
USB_IDS = {
    (0x2341, 0x0036): (0x2341, 0x8036),
    (0x2A03, 0x0036): (0x2A03, 0x8036),
    (0x2341, 0x0037): (0x2341, 0x8037),
    (0x2A03, 0x0037): (0x2A03, 0x8037),
    (0x2341, 0x0237): (0x2341, 0x8237),
    (0x1B4F, 0x9205): (0x1B4F, 0x9206),
    (0x239A, 0x000E): (0x239A, 0x800E),
}
WIRING = {
    "auto": "chip select configured in the installed bootloader",
    "d0": "RX / Arduino D0 / ATmega32U4 PD2",
    "d2": "SDA / Arduino D2 / ATmega32U4 PD1",
    "mini": "Arduboy Mini / ATmega32U4 PE2",
    "custom": "custom wiring",
}


class ToolError(Exception):
    pass


def check_title_slot(data):
    if (len(data) < IMAGE_END or data[:8] != b"ARDUBOY\x00"
            or data[8:15] != b"\xff\xff\x00\x05\x00\x05\x00"):
        raise ToolError(
            "No standard list-0 loader title at the start of this cart. "
            "Check the flash wiring and the cart format."
        )


def monochrome(args):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ToolError("Install Pillow with: python -m pip install Pillow") from exc

    try:
        with Image.open(args.png) as source:
            if source.format != "PNG":
                raise ToolError("The input image must be a PNG.")
            rgba = source.convert("RGBA")
    except Image.DecompressionBombError as exc:
        raise ToolError("The PNG is too large to process.") from exc
    gray = Image.alpha_composite(Image.new("RGBA", rgba.size, "black"), rgba).convert("L")
    resize = Image.Resampling.NEAREST if args.nearest else Image.Resampling.LANCZOS
    if args.fit == "crop":
        gray = ImageOps.fit(gray, SCREEN, method=resize)
    elif args.fit == "stretch":
        gray = gray.resize(SCREEN, resize)
    else:
        ratio = min(128 / gray.width, 64 / gray.height)
        size = (max(1, round(gray.width * ratio)), max(1, round(gray.height * ratio)))
        scaled = gray.resize(size, resize)
        gray = Image.new("L", SCREEN)
        gray.paste(scaled, ((128 - scaled.width) // 2, (64 - scaled.height) // 2))
    if args.invert:
        gray = ImageOps.invert(gray)
    if args.dither:
        return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    return gray.point([255 if i >= args.threshold else 0 for i in range(256)], mode="1")


def encode_title(image):
    """Run Mr.Blinky's original builder in a temporary, title-only cart."""
    if not BUILDER.is_file():
        raise ToolError("The bundled flashcart-builder.py is missing. Extract the whole ZIP.")
    with tempfile.TemporaryDirectory(prefix="arduboy-title-") as directory:
        work = Path(directory)
        image.save(work / "title.png")
        (work / "screen.csv").write_text(
            "List;Title;Title screen;Hex file\n0;Loader;title.png;\n", encoding="ascii"
        )
        run = subprocess.run(
            [sys.executable, str(BUILDER), "screen.csv"],
            cwd=work, capture_output=True, timeout=15, check=False,
        )
        output = work / "screen-image.bin"
        if run.returncode or not output.is_file():
            raise ToolError("Mr.Blinky's builder failed. " +
                            (run.stderr or run.stdout).decode(errors="replace").strip())
        rendered = output.read_bytes()
    check_title_slot(rendered)
    if len(rendered) not in (IMAGE_END, IMAGE_END + PAGE):
        raise ToolError(f"Unexpected title-cart size from the builder: {len(rendered)} bytes.")
    return rendered[PAGE:IMAGE_END]


def usb_location(port):
    # A composite sketch can report an interface suffix that the bootloader lacks.
    return (port.location or "").split(":", 1)[0]


def find_usb_port(serial, comports, requested):
    ports = list(comports())
    if requested:
        match = next((p for p in ports if p.device.casefold() == requested.casefold()), None)
        if match is None or (match.vid, match.pid) not in USB_IDS.values():
            return requested
    else:
        matches = [p for p in ports if (p.vid, p.pid) in USB_IDS
                   or (p.vid, p.pid) in USB_IDS.values()]
        if not matches:
            raise ToolError("Arduboy USB port not found. Open its FX menu and try again. "
                            "For a custom USB ID, specify its port with --port.")
        if len(matches) != 1:
            raise ToolError("Multiple Arduboy-compatible ports: "
                            + ", ".join(p.device for p in matches)
                            + ". Disconnect the others or choose one with --port.")
        match = matches[0]
        if (match.vid, match.pid) in USB_IDS:
            return match.device

    # Use the 1200-baud reset from the upstream utility for known sketch USB IDs.
    expected = {boot for boot, sketch in USB_IDS.items() if sketch == (match.vid, match.pid)}
    existing = {p.device for p in ports if (p.vid, p.pid) in expected}
    print(f"Entering the bootloader from {match.device}…", flush=True)
    with serial.Serial(match.device, 1200, timeout=2) as reset_port:
        reset_port.dtr = False
    location = usb_location(match)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        candidates = [p for p in comports() if (p.vid, p.pid) in expected
                      and p.device not in existing]
        if location:
            same_location = [p for p in candidates if usb_location(p) == location]
            if len(same_location) == 1:
                return same_location[0].device
            if len(same_location) > 1:
                break
            candidates = [p for p in candidates if not usb_location(p)]
        if len(candidates) == 1:
            return candidates[0].device
        if len(candidates) > 1:
            break
        time.sleep(0.1)
    raise ToolError("Could not identify the bootloader port after reset. "
                    "Open the FX menu and pass its current port with --port.")


class CathyUSB:
    """Cathy3K cart commands used in Mr.Blinky's flashcart writer and backup."""
    def __init__(self, serial_port):
        self.port = serial_port
        self.stream_safe = True
        self.buttons_disabled = False

    def exchange(self, packet, size):
        self.stream_safe = False
        if self.port.write(packet) != len(packet):
            raise ToolError("The USB command was only partially sent.")
        response = self.port.read(size)
        if len(response) != size:
            raise ToolError(
                f"USB timed out on command {packet[:1]!r} ({len(response)}/{size} bytes)."
            )
        self.stream_safe = True
        return response

    def expect_ack(self, packet):
        if self.exchange(packet, 1) != ACK:
            raise ToolError(f"Bootloader did not acknowledge command {packet[:1]!r}.")

    def identify(self, wiring):
        if self.exchange(b"S", 7) != b"ARDUBOY":
            raise ToolError("USB port did not identify as an Arduboy Cathy3K bootloader.")
        version = self.exchange(b"V", 2)
        if not version.isdigit() or int(version) < 13:
            raise ToolError("This bootloader does not report support for FX cart access.")
        jedec = self.exchange(b"j", 3)
        if (jedec != self.exchange(b"j", 3)
                or jedec[0] in (0x00, 0xFF) or not 16 <= jedec[2] <= 32):
            raise ToolError(f"No stable flash JEDEC ID. Check the SPI wiring and CS ({wiring}).")
        return jedec

    def hold_buttons(self):
        # Some Cathy3K variants omit LED/menu control (the RTC builds).
        response = self.exchange(b"x\xc0", 1)
        if response == ACK:
            self.buttons_disabled = True
        elif response == b"?":
            if self.port.read(1) != b"?":
                raise ToolError("Unexpected bootloader response to unsupported menu control.")
        else:
            raise ToolError("Unexpected bootloader response while disabling menu controls.")

    def release_buttons(self):
        if self.stream_safe and self.buttons_disabled:
            self.expect_ack(b"x\x40")

    def read_block(self):
        self.expect_ack(b"A\x00\x00")
        return self.exchange(b"g\x00\x00C", BLOCK)

    def write_block(self, data):
        if len(data) != BLOCK:
            raise ToolError("The USB write requires exactly one 64 KiB block.")
        self.expect_ack(b"A\x00\x00")
        self.expect_ack(b"B\x00\x00C" + data)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def save_backup(path, jedec, data):
    backup = {
        "format": "arduboy-title-block-v1", "offset": 0, "jedec": jedec.hex(),
        "sha256": sha256(data), "block": base64.b64encode(data).decode("ascii"),
    }
    with path.open("x", encoding="ascii") as output:
        json.dump(backup, output)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())


def read_backup(path):
    try:
        payload = json.loads(path.read_text(encoding="ascii"))
        if payload["format"] != "arduboy-title-block-v1" or payload["offset"] != 0:
            raise ValueError("unknown backup format")
        data = base64.b64decode(payload["block"], validate=True)
        jedec = bytes.fromhex(payload["jedec"])
        if len(data) != BLOCK or len(jedec) != 3 or sha256(data) != payload["sha256"]:
            raise ValueError("block size, JEDEC ID, or checksum is invalid")
        return jedec, data
    except (KeyError, TypeError, ValueError) as exc:
        raise ToolError(f"Invalid backup {path}: {exc}") from exc


def run_usb(args, wiring):
    if args.restore:
        backup_jedec, target = read_backup(args.restore)
    else:
        title = encode_title(monochrome(args))

    try:
        import serial
        from serial.tools.list_ports import comports
        if not hasattr(serial, "Serial"):
            raise ImportError("pySerial not installed")
    except ImportError as exc:
        raise ToolError("Install pySerial with: python -m pip install pyserial") from exc

    port = find_usb_port(serial, comports, args.port)
    options = {"exclusive": True} if os.name == "posix" else {}
    with serial.Serial(port, 57600, timeout=15, write_timeout=20, **options) as connection:
        cart = CathyUSB(connection)
        print(f"{port} • wiring: {wiring}", flush=True)
        jedec = cart.identify(wiring)
        print(f"Flash JEDEC ID: {jedec.hex(' ').upper()}", flush=True)
        try:
            cart.hold_buttons()
            original = cart.read_block()
            if args.restore:
                if jedec != backup_jedec:
                    raise ToolError("The backup JEDEC ID differs from the connected flash.")
            else:
                check_title_slot(original)
                target = original[:PAGE] + title + original[IMAGE_END:]
            if target == original:
                print("The flash already contains the requested data.")
                return
            if original != cart.read_block():
                raise ToolError("Repeated reads of the flash differ. Check the connection.")
            if args.dry_run:
                print(f"Dry run: would {'restore' if args.restore else 'update'} one 64 KiB block.")
                return

            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            path = args.backup or Path(f"arduboy-block0-{stamp}.json")
            save_backup(path, jedec, original)
            print(f"Saved the original block to {path.resolve()}", flush=True)
            try:
                print("Writing the first 64 KiB block…", flush=True)
                cart.write_block(target)
                if cart.read_block() != target:
                    raise ToolError("Block readback did not match the intended bytes.")
            except (OSError, ToolError, KeyboardInterrupt):
                print(f"Write may be incomplete. Keep {path.resolve()} for --restore.",
                      file=sys.stderr)
                raise
            print("Verified the entire first block. Reset the Arduboy to see the screen.")
        finally:
            try:
                cart.release_buttons()
            except (OSError, ToolError) as exc:
                print(f"Menu controls could not be released. Reset the Arduboy. {exc}",
                      file=sys.stderr)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    usb = commands.add_parser(
        "usb", prog=parser.prog, description=__doc__,
        epilog="For offline work, use preview PNG OUTPUT or file CART PNG OUTPUT.",
    )
    usb.add_argument("png", type=Path, nargs="?", help="replacement PNG")
    usb.add_argument("--port", help="override automatic port detection (e.g. COM5)")
    usb.add_argument("--wiring", choices=WIRING, default="auto",
                     help="CS profile for diagnostics. The bootloader controls the pins.")
    usb.add_argument("--cs-pin", help="physical CS label for --wiring custom")
    usb.add_argument("--backup", type=Path, help="path for the original-block backup")
    usb.add_argument("--dry-run", action="store_true", help="inspect without writing flash")
    usb.add_argument("--restore", type=Path, help="restore a backup to the same physical cart")
    preview = commands.add_parser("preview", help="preview the exact display pixels")
    preview.add_argument("png", type=Path)
    preview.add_argument("output", type=Path)
    patch = commands.add_parser("file", help="copy an FX cart image with the opening screen changed")
    patch.add_argument("cart", type=Path, help="original flashcart .bin")
    patch.add_argument("png", type=Path, help="replacement PNG")
    patch.add_argument("output", type=Path, help="new .bin, leaving the original file intact")
    for command in (usb, preview, patch):
        command.add_argument("--fit", choices=("contain", "crop", "stretch"), default="contain")
        levels = command.add_mutually_exclusive_group()
        levels.add_argument("--threshold", type=int, choices=range(1, 256),
                            metavar="1–255", default=128)
        levels.add_argument("--dither", action="store_true")
        command.add_argument("--invert", action="store_true")
        command.add_argument("--nearest", action="store_true", help="resize pixel art without smoothing")

    if not argv or argv[0] not in ("usb", "preview", "file"):
        argv.insert(0, "usb")
    args = parser.parse_args(argv)
    try:
        if args.mode == "usb":
            if bool(args.png) == bool(args.restore):
                usb.error("provide a PNG path or use --restore BACKUP")
            if bool(args.cs_pin) != (args.wiring == "custom"):
                usb.error("--cs-pin is required with --wiring custom and only applies to that profile")
            wiring = WIRING[args.wiring] if not args.cs_pin else f"custom CS {args.cs_pin}"
            run_usb(args, wiring)
        elif args.mode == "preview":
            image = monochrome(args)
            with args.output.open("xb") as output:
                image.save(output, format="PNG")
            print(f"Saved {args.output}")
        else:
            original = args.cart.read_bytes()
            check_title_slot(original)
            title = encode_title(monochrome(args))
            with args.output.open("xb") as output:
                output.write(original[:PAGE] + title + original[IMAGE_END:])
            print(f"Saved {args.output}. Only bytes 0x000100–0x0004FF can differ.")
    except (ToolError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
