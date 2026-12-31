"""Notices Bluetooth devices that connect or disconnect while the player runs.

Headphones connect without the player being asked: from the setup page (another process), or by themselves when they are
switched on. The kernel keeps one entry per connection in /sys/class/bluetooth (`hci0:11`), so looking there is a directory
listing, cheap enough for every two seconds. bluetoothctl, which starts a process, is only asked when that list has changed.
"""
from __future__ import annotations

import fcntl
import os
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, FrozenSet

from .bluetooth_audio import BluetoothDevice, bluetooth_powered, connected_bluetooth_audio_device

LINKS_FOLDER = "/sys/class/bluetooth"
LOOK_SECONDS = 2.0
# After the connection the device still has to say that it plays sound, and BlueALSA has to open an output for it.
SOUND_WAIT_SECONDS = 20
KNOWN_AS_AUDIO_SECONDS = 4
# Installed with a sudo rule for exactly this program; see deploy/playbox-bluetooth-lead for why it is wanted.
LEAD_PROGRAM = "/usr/local/sbin/playbox-bluetooth-lead"
LEAD_TIMEOUT_SECONDS = 60.0
LEAD_RETRY_SECONDS = 4.0
LEAD_QUICK_TRIES = 4  # after this many in a row the headphones clearly want to lead: ask once a minute from then on
LEAD_REST_SECONDS = 60.0
LEAD_SETTLED_SECONDS = 20.0  # the Pi has led for this long: the next loss is a new one

# From the kernel's Bluetooth headers (hci_sock.h). Python has names for some of these, but not on every system.
AF_BLUETOOTH, BTPROTO_HCI = 31, 1
HCIGETCONNLIST = 0x800448D4
CONNECTION = struct.Struct("=H6sBBHI")  # handle, address, kind, started by the Pi, state, mode
MAX_CONNECTIONS = 10
CLASSIC, CONNECTED, LINK_MODE_LEADS = 0x01, 1, 0x0001

Links = FrozenSet[str]


@dataclass(frozen=True)
class BluetoothStatusResult:
    enabled: bool
    connected: bool
    name: str = ""
    links: Links = frozenset()


def read_links(folder: str = LINKS_FOLDER) -> Links:
    try:
        return frozenset(name for name in os.listdir(folder) if ":" in name)
    except OSError:
        return frozenset()


class BluetoothLinks:
    """The connections as last seen. `changed(now)` is True for the first look and whenever they are not what they were."""

    def __init__(self, read: Callable[[], Links] = read_links, look_seconds: float = LOOK_SECONDS) -> None:
        self.current: Links = frozenset()
        self._read = read
        self._look_seconds = look_seconds
        self._next_look: float | None = None

    def changed(self, now: float) -> bool:
        first = self._next_look is None
        if not first and now < self._next_look:
            return False
        self._next_look = now + self._look_seconds
        links = self._read()
        changed = first or links != self.current
        self.current = links
        return changed


def bluealsa_output_ready(address: str) -> bool:
    """Whether BlueALSA has a playback output for this device. True when there is no way to ask."""
    try:
        completed = subprocess.run(["bluealsa-aplay", "-L"], capture_output=True, check=False, text=True, timeout=5.0)
    except FileNotFoundError:
        return True
    except subprocess.TimeoutExpired:
        return False
    return f"DEV={address.upper()}," in completed.stdout.upper()


def ask_to_lead() -> int:
    try:
        return subprocess.run(
            ["sudo", "-n", LEAD_PROGRAM],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=LEAD_TIMEOUT_SECONDS,
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def pi_leads(open_socket: Callable[..., socket.socket] = socket.socket) -> bool | None:
    """Whether the Pi sets the timing of every classic connection. None when nothing is connected or it can not be read.

    This asks the kernel directly, as `hcitool con` does. It needs no root and starts no process.
    """
    request = bytearray(struct.pack("=HH", 0, MAX_CONNECTIONS) + bytes(CONNECTION.size * MAX_CONNECTIONS))
    try:
        with open_socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI) as handle:
            fcntl.ioctl(handle, HCIGETCONNLIST, request)
    except OSError:
        return None
    count = struct.unpack_from("=HH", request)[1]
    found = [CONNECTION.unpack_from(request, 4 + index * CONNECTION.size) for index in range(min(count, MAX_CONNECTIONS))]
    leads = [bool(mode & LINK_MODE_LEADS) for _handle, _address, kind, _out, state, mode in found if (kind, state) == (CLASSIC, CONNECTED)]
    return all(leads) if leads else None


def in_background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


class LeadKeeper:
    """Keeps the Pi in charge of the timing while headphones play, or the sound breaks up every few seconds.

    Headphones take the lead when the sound starts (measured: a moment before the first sound is sent, also when the Pi had
    the lead by then), so asking when they connect is too early. Taken back while the sound runs, the lead stays with the Pi.
    Each pause and Play can start it over, so the player looks every two seconds while it plays, which costs next to nothing,
    and runs the helper only when the lead is gone. Headphones that insist are left alone for a minute at a time.
    """

    def __init__(
        self,
        leads: Callable[[], bool | None] = pi_leads,
        ask: Callable[[], int] = ask_to_lead,
        installed: Callable[[], bool] = lambda: os.path.exists(LEAD_PROGRAM),
        start: Callable[[Callable[[], None]], None] = in_background,
    ) -> None:
        self._leads, self._ask, self._installed, self._start = leads, ask, installed, start
        self._next_look = self._next_ask = float("-inf")
        self._asked = 0
        self._led_since: float | None = None
        self._asking = self._told_missing = False

    def look(self, now: float) -> None:
        """Call this often while the sound goes to headphones."""
        if now < self._next_look:
            return
        self._next_look = now + LOOK_SECONDS
        leads = self._leads()
        if leads is None:
            return
        if leads:
            if self._led_since is None:
                self._led_since = now
            elif now - self._led_since >= LEAD_SETTLED_SECONDS:
                self._asked = 0
            return
        self._led_since = None
        if self._asking or now < self._next_ask:
            return
        if not self._installed():
            if not self._told_missing:
                print("The Bluetooth timing helper is not installed; sound on headphones may break up")
            self._told_missing = True
            return
        self._asked += 1
        self._next_ask = now + (LEAD_RETRY_SECONDS if self._asked < LEAD_QUICK_TRIES else LEAD_REST_SECONDS)
        self._asking = True
        self._start(self._ask_now)

    def _ask_now(self) -> None:
        try:
            if self._ask() == 0:
                print("The Pi took over the timing of the Bluetooth sound")
            else:
                print("The headphones kept the timing of the Bluetooth sound; it may break up")
        finally:
            self._asking = False


def bluetooth_status(
    links: Links = frozenset(),
    powered: Callable[[], bool] = bluetooth_powered,
    audio_device: Callable[[], BluetoothDevice | None] = connected_bluetooth_audio_device,
    ready: Callable[[str], bool] = bluealsa_output_ready,
    sleep: Callable[[float], None] = time.sleep,
) -> BluetoothStatusResult:
    """Which headphones or speaker can be played to right now. Slow (it waits for a new one): for a worker thread."""
    if not powered():
        return BluetoothStatusResult(False, False, links=links)
    for waited in range(SOUND_WAIT_SECONDS):
        device = audio_device()
        if device is not None and ready(device.address):
            return BluetoothStatusResult(True, True, device.name, links)
        if not links or (device is None and waited >= KNOWN_AS_AUDIO_SECONDS):
            break  # nothing is connected, or only something that plays no sound, such as a controller
        sleep(1.0)
    return BluetoothStatusResult(True, False, links=links)
