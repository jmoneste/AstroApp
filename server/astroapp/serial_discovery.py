"""Read-only identification for supported astronomy serial protocols."""
import fcntl
import os
from pathlib import Path
import re
import select
import termios
import time
import tty

SUPPORTED = {"EQMod Mount", "LX200 OnStep", "MyFocuserPro2", "TerransPowerBoxGoV2", "WandererBox Pro V3"}


def read_reply(fd, pattern, seconds):
    deadline = time.monotonic() + seconds
    data = b""
    while (remaining := deadline - time.monotonic()) > 0:
        if not select.select([fd], [], [], remaining)[0]:
            break
        chunk = os.read(fd, 256)
        if not chunk:
            break
        data = (data + chunk)[-1024:]
        if re.search(pattern, data, re.IGNORECASE):
            return True
    return False


def query(fd, command, pattern):
    termios.tcflush(fd, termios.TCIFLUSH)
    if os.write(fd, command) != len(command):
        return False
    return read_reply(fd, pattern, .55)


def identify(port):
    # INDI uses the same service account. Inspect its open descriptors as
    # advisory locks alone cannot detect a driver that opened the port first.
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            if process.stat().st_uid != os.geteuid():
                continue
            for descriptor in (process / "fd").iterdir():
                try:
                    if os.readlink(descriptor) == port:
                        raise BlockingIOError(f"{port} is already in use")
                except FileNotFoundError:
                    continue
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return probe(port)


def probe(port):
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.ioctl(fd, termios.TIOCEXCL)
        original = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            for baud in (19200, 9600, 115200, 57600, 38400):
                attributes = termios.tcgetattr(fd)
                attributes[4] = attributes[5] = getattr(termios, f"B{baud}")
                attributes[2] |= termios.CLOCAL | termios.CREAD
                attributes[2] &= ~termios.HUPCL
                termios.tcsetattr(fd, termios.TCSANOW, attributes)
                if baud == 19200 and read_reply(fd, rb"ZXWBProV3A[0-9]+A", 1.8):
                    return "WandererBox Pro V3", baud
                if baud == 9600:
                    # The powerbox can miss the first command after the USB
                    # serial port opens. Only accept its protocol signature.
                    if any(query(fd,b">VR#",rb"\*TPGNNN#") for _ in range(3)):
                        return "TerransPowerBoxGoV2", baud
                if baud in (9600,115200):
                    # Sky-Watcher motor-controller version is read-only.
                    # Confirm both axes to distinguish a real EQMod endpoint.
                    version = rb"=[0-9A-F]{6}\r"
                    if query(fd,b":e1\r",version) and query(fd,b":e2\r",version):
                        return "EQMod Mount", baud
                if query(fd, b":GVP#", rb"On-?Step(?:X)?[^#\r\n]*#"):
                    return "LX200 OnStep", baud
                if (query(fd, b":03#", rb"F[0-9]{1,6}#")
                        and query(fd, b":00#", rb"P-?[0-9]{1,10}#")):
                    return "MyFocuserPro2", baud
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, original)
            fcntl.ioctl(fd, termios.TIOCNXCL)
    finally:
        os.close(fd)
    return None
