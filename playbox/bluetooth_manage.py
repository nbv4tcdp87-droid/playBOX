"""The setup page's Bluetooth tab: what is paired, forgetting a device, and a pairing mode that scans and pairs.

Everything here talks to `bluetoothctl` through the same injectable runner as `bluetooth_audio` (a callable taking the
argument list and a timeout and returning a `CommandResult`), and everything the web server needs comes back as plain
dicts and lists that `json.dumps` accepts. Nothing raises for the ordinary problems (no bluetoothctl, Bluetooth off, a
device that vanished): those come back as an empty list, `ok: False` or a state of "error" with a sentence the page can
show as it is.

Device kinds, as strings: "audio", "controller", "keyboard", "mouse", "phone", "other" (labels in KIND_LABELS).
`PairingMode` is the one stateful part: a background scan the page starts, watches with `status()` and ends by pairing one
of the devices it found. While it is open it keeps a Bluetooth agent alive (`BluetoothAgent`): some controllers (Bluetooth
LE gamepads, for one) start the security procedure themselves, and with no default agent registered at that moment BlueZ
refuses ("No agent available"), the controller shows up as an unencrypted input device and drops it half a minute later.
"""
from __future__ import annotations

import atexit
import logging
import math
import re
import subprocess
import threading
import time
import weakref
from collections import deque
from typing import Any, Callable, Container, Deque, Dict, List, Optional, Sequence, Tuple

from .bluetooth_audio import (
    CLASSIC_ROUND,
    DEVICE_LINE_PATTERN,
    KIND_AUDIO,
    KIND_CONTROLLER,
    LOW_ENERGY_ROUND,
    MAC_ADDRESS_PATTERN,
    TRANSPORT_CLASSIC,
    BluetoothActionResult,
    BluetoothctlRunner,
    BluetoothDevice,
    BluetoothScanner,
    CommandResult,
    audio_device_info,
    audio_device_name,
    bluetooth_device_removed,
    connect_over_classic,
    connected_info,
    controller_device_info,
    controller_device_name,
    enrich_device_names,
    merged_devices,
    name_from_info,
    named_devices,
    pair_bluetooth_device,
    parse_bluetooth_devices,
    remove_bluetooth_device,
    run_bluetoothctl,
    scan_for_devices,
    set_bluetooth_power,
    strip_ansi,
)

log = logging.getLogger(__name__)

# KIND_AUDIO and KIND_CONTROLLER are the ones bluetooth_audio already uses; these four are only for the Bluetooth tab.
KIND_KEYBOARD = "keyboard"
KIND_MOUSE = "mouse"
KIND_PHONE = "phone"
KIND_OTHER = "other"
KIND_LABELS: Dict[str, str] = {
    KIND_AUDIO: "Speaker or headphones",
    KIND_CONTROLLER: "Game controller",
    KIND_KEYBOARD: "Keyboard",
    KIND_MOUSE: "Mouse",
    KIND_PHONE: "Phone or tablet",
    KIND_OTHER: "Other device",
}

STATE_IDLE = "idle"
STATE_SCANNING = "scanning"
STATE_DONE = "done"
STATE_ERROR = "error"

DEFAULT_SCAN_SECONDS = 75
MIN_SCAN_SECONDS = 5
MAX_SCAN_SECONDS = 120
# The rounds of a search, over and over until the time is up; the list on the page grows after each. Low-energy devices (most new
# controllers) are found in seconds. Classic ones (headphones, speakers) need whole searches, and often more than one. Rounds of 5 s
# that looked for both, which this used to do, never got as far as the classic ones: see bluetooth_audio.py.
DEFAULT_ROUNDS = (LOW_ENERGY_ROUND, CLASSIC_ROUND, CLASSIC_ROUND)
# Looking again for one listed device that BlueZ has forgotten.
AGAIN_CONTROLLER_ROUNDS = (LOW_ENERGY_ROUND, CLASSIC_ROUND)
AGAIN_OTHER_ROUNDS = (CLASSIC_ROUND, CLASSIC_ROUND, CLASSIC_ROUND)
# The first try to pair headphones is cut off here: one that works takes a few seconds, and there is a second, cleaner try.
FIRST_AUDIO_PAIR_SECONDS = 15.0
# How long pair() waits for a scan round that was told to stop (and for the `info` calls after it) before it pairs anyway.
ROUND_JOIN_SECONDS = 9.0

# Exit codes run_bluetoothctl gives when there is nothing to talk to: not installed (127) or no answer in time (124).
UNREACHABLE_CODES = (124, 127)
# What `bluetoothctl show` says when there is no adapter or bluetoothd is not running.
UNAVAILABLE_MARKERS = ("no default controller", "not installed", "waiting to connect to bluetoothd")
COMMAND_ERROR_MARKERS = ("invalid", "unknown", "usage:")

# The pairing agent: how long it outlives the search window and a pairing (the controller may finish bonding after the
# command returned), the longest it may ever run, and how long pair() waits for it to become the default agent.
AGENT_GRACE_SECONDS = 20.0
AGENT_HARD_LIMIT_SECONDS = 180.0
AGENT_READY_SECONDS = 3.0
AGENT_POLL_SECONDS = 0.5
# A controller finishes bonding a second or two AFTER `connect` returns (the real 8BitDo asked our agent to accept the
# pairing about 2 s later). The bond is looked for this long before giving up, so a slow bond is not mistaken for a failed one.
BOND_WAIT_SECONDS = 12.0
BOND_POLL_SECONDS = 1.0
# Polls in a row that find the device neither bonded nor connected: nothing is happening, so waiting longer is pointless.
BOND_IDLE_POLLS = 3
AGENT_OUTPUT_LINES = 12  # what the ring buffer of the agent's output keeps, for the log
AGENT_STOP_WAIT_SECONDS = 2.0
# Written to the agent's stdin at start. `--agent` already registers it, but registering is asynchronous, so a
# `default-agent` sent too early fails with "No agent is registered": the reader answers "Agent registered" with another.
AGENT_SETUP_COMMANDS = ("agent NoInputNoOutput", "default-agent", "pairable on")

STRICT_MAC_PATTERN = re.compile(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}")

# `Icon:` lines BlueZ prints, in the order they are tried. "audio-" covers audio-card, audio-headset, audio-headphones.
ICON_KINDS = (
    ("audio-", KIND_AUDIO),
    ("input-gaming", KIND_CONTROLLER),
    ("input-joystick", KIND_CONTROLLER),
    ("input-keyboard", KIND_KEYBOARD),
    ("input-mouse", KIND_MOUSE),
    ("phone", KIND_PHONE),
)
# A drawing tablet is a pointing device but not a mouse, and CONTROLLER_NOT_MARKERS already says it is not a controller.
OTHER_ICONS = ("input-tablet",)

# Bluetooth "Class of Device" (the `Class: 0x...` line): bits 8-12 are the major class, bits 2-7 the minor class.
MAJOR_COMPUTER = 1
MAJOR_PHONE = 2
MAJOR_AUDIO_VIDEO = 4
MAJOR_PERIPHERAL = 5
# Computer minor classes that are really handheld devices: handheld PC/PDA, palm, tablet.
HANDHELD_COMPUTER_MINORS = (4, 5, 7)
# Audio/video minor classes that are not something you listen with: set-top box, VCR, cameras, displays, gaming.
NOT_AUDIO_MINORS = (9, 11, 12, 13, 14, 15, 16, 18)
PERIPHERAL_KEYBOARD_BIT = 0x40
PERIPHERAL_POINTER_BIT = 0x80
PERIPHERAL_JOYSTICK, PERIPHERAL_GAMEPAD, PERIPHERAL_REMOTE = 0x04, 0x08, 0x0C

KEYBOARD_NAME_MARKERS = ("keyboard",)
MOUSE_NAME_MARKERS = ("mouse", "trackpad", "trackball", "touchpad")
PHONE_NAME_MARKERS = ("iphone", "ipad", "android", "galaxy", "pixel", "phone", "tablet", "oneplus", "xiaomi", "redmi")


# ---- addresses and small parsers -----------------------------------------------------------------------------------


def normalize_address(value: Any) -> str:
    """The upper-case MAC address, or "" for anything that is not one. The value comes from a web form."""
    if not isinstance(value, str) or not MAC_ADDRESS_PATTERN.match(value):
        return ""
    upper = value.upper()
    # fullmatch, not match: the existing pattern ends in `$`, which also accepts a trailing newline, and 17 characters
    # of ':' alone would pass it too.
    return upper if STRICT_MAC_PATTERN.fullmatch(upper) else ""


def _info_field(info: str, key: str) -> str:
    prefix = key.lower() + ":"
    for line in info.splitlines():
        stripped = strip_ansi(line).strip()
        if stripped.lower().startswith(prefix):
            return stripped[len(prefix):].strip()
    return ""


def _info_flag(info: str, key: str) -> Optional[bool]:
    """True/False for a `Key: yes|no` line of `bluetoothctl info`, None when the line is not there."""
    value = _info_field(info, key).lower()
    if value in ("yes", "no"):
        return value == "yes"
    return None


def _class_of_device(info: str) -> Optional[int]:
    text = _info_field(info, "Class")
    try:
        return int(text.split()[0], 16) if text else None
    except (ValueError, IndexError):
        return None


def _unreachable(result: CommandResult) -> bool:
    return result.returncode in UNREACHABLE_CODES


def _first_line(output: str, limit: int = 90) -> str:
    for line in output.splitlines():
        line = strip_ansi(line).strip()
        if line:
            return line[:limit]
    return ""


# ---- what kind of device is this? ----------------------------------------------------------------------------------


def device_kind(info_text: str, name: str = "") -> str:
    """Classify a device from its `bluetoothctl info` text and name.

    Order of trust: the Icon line (BlueZ derives it from the device's own class or appearance), then the Class of
    Device, then the profile UUIDs, then the name. A controller is never called audio, and audio is never called a
    controller, when the Icon or Class says otherwise: some headsets list the Human Interface Device profile for their
    buttons, which alone would make `controller_device_info` say "controller".
    """
    info = info_text or ""
    icon = _info_field(info, "Icon").lower()
    device_class = _class_of_device(info)

    for prefix, kind in ICON_KINDS:
        if icon.startswith(prefix):
            return kind
    if icon in OTHER_ICONS:
        return KIND_OTHER
    if icon == "computer":
        # A laptop is not a phone, but BlueZ calls tablets "computer" too: the Class tells them apart.
        return KIND_PHONE if _kind_from_class(device_class) == KIND_PHONE else KIND_OTHER

    kind = _kind_from_class(device_class)
    if kind:
        return kind

    lower_name = (name or name_from_info(info)).lower()
    if any(marker in lower_name for marker in KEYBOARD_NAME_MARKERS):
        return KIND_KEYBOARD
    if any(marker in lower_name for marker in MOUSE_NAME_MARKERS):
        return KIND_MOUSE

    by_profile_controller = controller_device_info(info)
    by_profile_audio = audio_device_info(info)
    if by_profile_audio and not by_profile_controller:
        return KIND_AUDIO
    if by_profile_controller and not by_profile_audio:
        return KIND_CONTROLLER
    if by_profile_controller and by_profile_audio:
        # Both profiles and no icon: a name that says "controller" wins, otherwise it is far more likely a headset
        # with media buttons than a gamepad with a speaker.
        if controller_device_name(lower_name) and not audio_device_name(lower_name):
            return KIND_CONTROLLER
        return KIND_AUDIO

    by_name_controller = controller_device_name(lower_name)
    by_name_audio = audio_device_name(lower_name)
    if by_name_audio:
        # "Xbox Wireless Headset" matches both lists; "headset" is the more specific word.
        return KIND_AUDIO
    if by_name_controller:
        return KIND_CONTROLLER
    if any(marker in lower_name for marker in PHONE_NAME_MARKERS):
        return KIND_PHONE
    return KIND_OTHER


def _kind_from_class(device_class: Optional[int]) -> Optional[str]:
    if device_class is None:
        return None
    major = (device_class >> 8) & 0x1F
    minor = (device_class >> 2) & 0x3F
    if major == MAJOR_PERIPHERAL:
        low = device_class & 0xFF
        if low & PERIPHERAL_KEYBOARD_BIT:  # also the keyboard-and-pointer combination
            return KIND_KEYBOARD
        if low & PERIPHERAL_POINTER_BIT:
            return KIND_MOUSE
        if (low & 0x3C) in (PERIPHERAL_JOYSTICK, PERIPHERAL_GAMEPAD, PERIPHERAL_REMOTE):
            return KIND_CONTROLLER
        return None
    if major == MAJOR_AUDIO_VIDEO:
        return KIND_OTHER if minor in NOT_AUDIO_MINORS else KIND_AUDIO
    if major == MAJOR_PHONE:
        return KIND_PHONE
    if major == MAJOR_COMPUTER:
        return KIND_PHONE if minor in HANDHELD_COMPUTER_MINORS else KIND_OTHER
    return None


def _entry(address: str, name: str, info: str) -> Dict[str, Any]:
    kind = device_kind(info, name)
    return {"address": address, "name": name, "kind": kind, "kind_label": KIND_LABELS[kind]}


# ---- what is paired ------------------------------------------------------------------------------------------------


def bluetooth_state(runner: BluetoothctlRunner = run_bluetoothctl) -> Dict[str, bool]:
    """{"available": is there a Bluetooth adapter to talk to, "powered": is it switched on}. Never raises."""
    try:
        result = runner(["show"], 5.0)
    except Exception:
        log.debug("bluetoothctl show failed", exc_info=True)
        return {"available": False, "powered": False}
    lower = result.output.lower()
    available = result.returncode == 0 and not any(marker in lower for marker in UNAVAILABLE_MARKERS)
    return {"available": available, "powered": available and "powered: yes" in lower}


def _paired_device_list(runner: BluetoothctlRunner) -> List[BluetoothDevice]:
    """The paired devices: `devices Paired` (BlueZ 5.65 and newer), else the older `paired-devices`."""
    result = runner(["devices", "Paired"], 5.0)
    if _unreachable(result):
        return []
    devices = parse_bluetooth_devices(result.output)
    failed = result.returncode != 0
    if not failed and not devices:
        # A BlueZ that does not know the filter answers with an error text; one with nothing paired answers with nothing.
        failed = any(marker in result.output.lower() for marker in COMMAND_ERROR_MARKERS)
    if failed:
        result = runner(["paired-devices"], 5.0)
        if result.returncode != 0:
            return []
        devices = parse_bluetooth_devices(result.output)
    return devices


def list_paired_devices(runner: BluetoothctlRunner = run_bluetoothctl) -> List[Dict[str, Any]]:
    """Every paired device as {address, name, kind, kind_label, connected, trusted}, sorted by name. Never raises.

    Returns [] when bluetoothctl is missing or Bluetooth is off; `bluetooth_state` says which of those it is.
    """
    try:
        rows = []
        for device in _paired_device_list(runner):
            info_result = runner(["info", device.address], 5.0)
            info = info_result.output
            if _info_says_missing(info_result):
                continue
            if _info_flag(info, "Paired") is False and _info_flag(info, "Bonded") is not True:
                # An old bluetoothctl ignores the "Paired" filter and lists every device it has seen.
                continue
            name = name_from_info(info) or device.name or device.address
            entry = _entry(device.address, name, info)
            entry["connected"] = connected_info(info)
            entry["trusted"] = _info_flag(info, "Trusted") is True
            rows.append(entry)
        rows.sort(key=lambda row: (row["name"].lower(), row["address"]))
        return rows
    except Exception:
        log.exception("Could not list the paired Bluetooth devices")
        return []


def _info_says_missing(result: CommandResult) -> bool:
    lower = result.output.lower()
    return result.returncode != 0 and ("not available" in lower or "missing device address" in lower)


# ---- forgetting a device -------------------------------------------------------------------------------------------


def forget_device(address: str, runner: BluetoothctlRunner = run_bluetoothctl) -> Dict[str, Any]:
    """Disconnect, untrust and remove one paired device. Returns {"ok": bool, "message": str}. Never raises."""
    mac = normalize_address(address)
    if not mac:
        return {"ok": False, "message": "That is not a valid Bluetooth address."}
    try:
        return _forget(mac, runner)
    except Exception:
        log.exception("Could not forget %s", mac)
        return {"ok": False, "message": "Could not forget that device."}


def _forget(mac: str, runner: BluetoothctlRunner) -> Dict[str, Any]:
    info = runner(["info", mac], 5.0)
    if _unreachable(info):
        return {"ok": False, "message": "Bluetooth is not answering, so nothing was changed."}
    if _info_says_missing(info):
        return {"ok": True, "message": "That device was already forgotten."}
    name = name_from_info(info.output) or mac

    runner(["disconnect", mac], 10.0)
    runner(["untrust", mac], 5.0)
    removal = remove_bluetooth_device(BluetoothDevice(mac, name), runner)
    if bluetooth_device_removed(mac, runner):
        return {"ok": True, "message": f"Forgot {name}"}
    detail = _first_line(removal.output)
    return {
        "ok": False,
        "message": f"Could not forget {name}" + (f": {detail}" if detail else "") + ". Try again.",
    }


# ---- pairing mode --------------------------------------------------------------------------------------------------


def _done_message(count: int) -> str:
    if count == 0:
        return "No devices found. Turn the device on, put it in pairing mode and search again."
    if count == 1:
        return "Found 1 device. Choose it to pair."
    return f"Found {count} devices. Choose one to pair."


def _pair_failure(message: str) -> Dict[str, Any]:
    return {"ok": False, "message": message, "name": "", "kind": "", "connected": False}


def _say(text: str) -> None:
    """One log line for `journalctl -u playbox-setup` (print + flush: stdout is a pipe under systemd)."""
    print(f"Bluetooth {text}", flush=True)


def _flag_text(info: str, key: str) -> str:
    value = _info_flag(info, key)
    return "?" if value is None else ("yes" if value else "no")


# ---- the agent ----------------------------------------------------------------------------------------------------


def start_agent_process() -> Any:
    """The real agent: an interactive `bluetoothctl` whose stdin stays open, so its agent stays registered.

    Unbuffered binary pipes: a "(yes/no)" prompt has no newline, so the reader has to take whatever bytes are there
    instead of waiting for a full line. Raises FileNotFoundError when bluetoothctl is not installed.
    """
    return subprocess.Popen(
        ["bluetoothctl", "--agent", "NoInputNoOutput"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    )


_LIVE_AGENTS: "weakref.WeakSet[BluetoothAgent]" = weakref.WeakSet()


@atexit.register
def _stop_live_agents() -> None:
    # A crash or restart of the web server must not leave a bluetoothctl behind (it would also exit when its stdin closes).
    for agent in list(_LIVE_AGENTS):
        agent.stop("the program is ending")


class BluetoothAgent:
    """One long-lived `bluetoothctl --agent` child process that is the default pairing agent while it runs.

    `factory` starts the process and returns a `subprocess.Popen`-like object (stdin with write/flush, stdout with
    read(n) returning bytes, poll, terminate, kill, wait); tests pass a fake. A missing bluetoothctl is not an error:
    `start()` says so in the log and returns False. A reader thread drains the process's output all the time, so the
    pipe can never fill and block bluetoothctl; the last few lines are kept for the log. The reader also answers what
    bluetoothctl's agent would otherwise wait for on stdin: any "(yes/no)" question (authorize pairing, confirm
    passkey) is answered "yes", because the user asked for this pairing by pressing the button.
    """

    def __init__(
        self,
        factory: Callable[[], Any] = start_agent_process,
        output_lines: int = AGENT_OUTPUT_LINES,
    ) -> None:
        self._factory = factory
        self._lock = threading.Lock()  # the process and reader fields
        self._write_lock = threading.Lock()  # stdin: the reader answers prompts while other threads send commands
        self._process: Optional[Any] = None
        self._reader: Optional[threading.Thread] = None
        self._lines: Deque[str] = deque(maxlen=max(1, output_lines))
        self._ready = threading.Event()  # set when BlueZ said "Default agent request successful"

    @property
    def process(self) -> Optional[Any]:
        return self._process

    @property
    def running(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    @property
    def ready(self) -> bool:
        """True once this agent is the default one (and so `bluetoothctl pair` needs no agent of its own)."""
        return self.running and self._ready.is_set()

    def wait_ready(self, timeout: float) -> bool:
        return self._ready.wait(max(0.0, timeout)) and self.running

    def last_lines(self) -> List[str]:
        return list(self._lines)

    def start(self) -> bool:
        """Make sure an agent is running; the same process if there already is one. False when none could be started."""
        with self._lock:
            if self.running:
                return True
            self._forget_dead_process()
            try:
                process = self._factory()
            except FileNotFoundError:
                _say("agent: bluetoothctl is not installed, so there is no agent")
                return False
            except Exception as error:  # a broken install must not break the search itself
                _say(f"agent: could not start ({error})")
                return False
            self._process = process
            self._ready.clear()
            self._lines.clear()
            self._reader = threading.Thread(
                target=self._drain, args=(process,), name="bluetooth-agent-output", daemon=True
            )
            self._reader.start()
            _LIVE_AGENTS.add(self)
            for command in AGENT_SETUP_COMMANDS:
                self._send(process, command)
            _say(f"agent: started (pid {getattr(process, 'pid', '?')})")
            return True

    def stop(self, reason: str = "") -> None:
        """Terminate the process (kill it if it ignores that), reap it, and log the last lines it printed."""
        with self._lock:
            process, reader = self._process, self._reader
            self._process = None
            self._reader = None
        if process is None:
            return
        self._ready.clear()
        _terminate(process)
        if reader is not None and reader is not threading.current_thread():
            reader.join(1.0)
        for stream in (getattr(process, "stdin", None), getattr(process, "stdout", None)):
            try:
                stream.close()
            except Exception:
                pass
        tail = " | ".join(self.last_lines()[-4:])
        _say(f"agent: stopped ({reason or 'asked to'})" + (f"; last output: {tail}" if tail else ""))

    def _forget_dead_process(self) -> None:
        if self._process is not None:  # it exited by itself: reap it and let the reader end
            _terminate(self._process)
            self._process = None
            self._reader = None

    def _send(self, process: Any, command: str) -> bool:
        with self._write_lock:
            try:
                process.stdin.write((command + "\n").encode())
                process.stdin.flush()
                return True
            except (OSError, ValueError, AttributeError):
                return False  # the process is gone; the reader sees the end of its output

    def _drain(self, process: Any) -> None:
        stream = process.stdout
        pending = ""
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                text = pending + (chunk.decode("utf-8", "replace") if isinstance(chunk, bytes) else chunk)
                *lines, pending = text.replace("\r", "").split("\n")
                for line in lines:
                    self._note(process, line)
                if "(yes/no)" in pending.lower():  # a question waiting for its answer has no newline yet
                    self._note(process, pending)
                    pending = ""
                elif len(pending) > 2048:
                    pending = pending[-512:]
        except (OSError, ValueError):
            pass
        finally:
            if pending.strip():
                self._note(process, pending)

    def _note(self, process: Any, raw: str) -> None:
        line = strip_ansi(raw).strip()
        if not line:
            return
        self._lines.append(line[:160])
        lower = line.lower()
        if "default agent request successful" in lower:
            self._ready.set()
        elif "agent registered" in lower or "already registered" in lower:
            self._send(process, "default-agent")  # the registration that --agent started has just completed
        if "(yes/no)" in lower:
            _say(f"agent: asked '{line[:80]}', answering yes")
            self._send(process, "yes")
        elif any(word in lower for word in ("agent", "request", "confirm", "authoriz", "passkey", "pair", "bond", "connected", "fail", "error")):
            _say(f"agent: {line[:120]}")


def _terminate(process: Any) -> None:
    """terminate, wait, kill if it ignored that, wait again: the child is always reaped, never left as a zombie."""
    try:
        process.terminate()
    except Exception:
        pass
    try:
        process.wait(timeout=AGENT_STOP_WAIT_SECONDS)
        return
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        return
    try:
        process.kill()
    except Exception:
        pass
    try:
        process.wait(timeout=AGENT_STOP_WAIT_SECONDS)
    except Exception:
        _say("agent: the process did not exit after kill")


class PairingMode:
    """A background scan for nearby devices that the web page watches, then pairs one of.

    One instance per process. `start()` returns at once; a worker thread powers Bluetooth on and scans in short rounds
    so the list fills in while the user watches. `status()`, `stop()` and `pair()` take the lock only to read or write a
    few fields and never while bluetoothctl runs, so a slow scan can not make the page wait.

    `clock` and `sleep` are injectable (tests use an instant clock); `rounds` are the (radio, seconds) of the scan rounds.
    Devices stay in the list in the order they were first seen, so it does not shuffle under the user's finger.

    The agent: while the search window is open and while a pair() runs, and for `grace_seconds` after either, one
    `BluetoothAgent` process stays alive as BlueZ's default agent; it is always stopped by stop(), by an error, when the
    grace period is over and, whatever else happens, `hard_limit_seconds` after it started. A watchdog thread (every
    `agent_poll_seconds`; 0 means none, then `check_agent()` is called by hand) does the stopping when nothing else does.
    `agent_factory` starts the process (tests pass a fake). Without one, the real agent is used only together with the
    real `run_bluetoothctl`: a test that injects a fake runner never starts a real bluetoothctl.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Optional[Callable[[float], None]] = None,
        rounds: Sequence[Tuple[str, float]] = DEFAULT_ROUNDS,
        agent_factory: Optional[Callable[[], Any]] = None,
        grace_seconds: float = AGENT_GRACE_SECONDS,
        hard_limit_seconds: float = AGENT_HARD_LIMIT_SECONDS,
        agent_poll_seconds: float = AGENT_POLL_SECONDS,
        agent_ready_seconds: float = AGENT_READY_SECONDS,
        bond_wait_seconds: float = BOND_WAIT_SECONDS,
        bond_poll_seconds: float = BOND_POLL_SECONDS,
        classic_caller: Optional[Callable[[str], CommandResult]] = None,
    ) -> None:
        self._classic_caller = classic_caller  # like agent_factory: the real one only goes with the real run_bluetoothctl
        self._bond_wait = max(0.0, float(bond_wait_seconds))
        self._bond_poll = max(0.05, float(bond_poll_seconds))
        self._clock = clock
        self._sleep = sleep
        self._rounds = tuple(rounds)
        self._agent_factory = agent_factory
        self._agent = BluetoothAgent(agent_factory or start_agent_process)
        self._grace = max(0.0, float(grace_seconds))
        self._hard_limit = max(1.0, float(hard_limit_seconds))
        self._agent_poll = float(agent_poll_seconds)
        self._agent_ready_seconds = max(0.0, float(agent_ready_seconds))
        self._agent_lock = threading.Lock()  # taken before _lock, never the other way round
        self._agent_keep_until = 0.0
        self._agent_hard_deadline = 0.0
        self._watchdog: Optional[threading.Thread] = None
        self._watchdog_wake = threading.Event()  # only set by close(), to end the watchdog's wait at once
        self._scanner: Optional[BluetoothScanner] = None
        self._lock = threading.Lock()
        self._pair_lock = threading.Lock()
        self._state = STATE_IDLE
        self._message = ""
        self._seconds = 0.0
        self._deadline: Optional[float] = None  # None until the scan really begins (Bluetooth may still be powering up)
        self._found: List[Dict[str, Any]] = []
        self._heard_classic: set = set()  # addresses that answered a classic search after the last low-energy one
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()  # one per run, so an old worker can not be confused with a new one
        self._generation = 0

    # -- the page's view ------------------------------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        """{"state": idle|scanning|done|error, "seconds_left": int, "message": str, "devices": [...]}"""
        with self._lock:
            seconds_left = 0
            if self._state == STATE_SCANNING:
                remaining = self._seconds if self._deadline is None else self._deadline - self._clock()
                seconds_left = max(0, int(math.ceil(remaining)))
            return {
                "state": self._state,
                "seconds_left": seconds_left,
                "message": self._message,
                "devices": [dict(entry) for entry in self._found],
            }

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Wait for the scan thread to end (used by tests); True when no scan is running any more."""
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            return not thread.is_alive()
        return True

    # -- starting and stopping ------------------------------------------------------------------------------------

    def start(
        self,
        seconds: float = DEFAULT_SCAN_SECONDS,
        runner: BluetoothctlRunner = run_bluetoothctl,
        scanner: Optional[BluetoothScanner] = None,
    ) -> bool:
        """Begin scanning for `seconds`. False if a scan is already running (or a device is being paired)."""
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            seconds = float(DEFAULT_SCAN_SECONDS)
        seconds = max(float(MIN_SCAN_SECONDS), min(float(MAX_SCAN_SECONDS), seconds))
        with self._lock:
            if self._state == STATE_SCANNING or self._pair_lock.locked():
                return False
            self._generation += 1
            generation = self._generation
            self._stop = stop = threading.Event()
            self._state = STATE_SCANNING
            self._message = "Turning Bluetooth on..."
            self._seconds = seconds
            self._deadline = None
            self._found = []
            self._heard_classic = set()
            self._scanner = scanner
            thread = threading.Thread(
                target=self._run,
                args=(generation, stop, seconds, runner, scanner),
                name="bluetooth-pairing-mode",
                daemon=True,
            )
            self._thread = thread
        thread.start()
        return True

    def stop(self) -> None:
        """End the scan now and stop the agent (unless a pairing is running; it needs the agent). Found devices stay."""
        with self._lock:
            self._stop.set()
            if self._state == STATE_SCANNING:
                self._state = STATE_DONE
                self._deadline = None
                self._message = "Search stopped. " + _done_message(len(self._found))
        self._stop_agent("search stopped")

    def close(self) -> None:
        """Stop everything, the agent included, even in the middle of a pairing (the program is shutting down)."""
        self.stop()
        self._stop_agent("closing", force=True)
        self._watchdog_wake.set()

    # -- the agent ------------------------------------------------------------------------------------------------

    def _agent_wanted(self, runner: BluetoothctlRunner) -> bool:
        return self._agent_factory is not None or runner is run_bluetoothctl

    def _ensure_agent(self, runner: BluetoothctlRunner) -> bool:
        """Have the agent running (the same process if it already is). False when there is none to be had."""
        if not self._agent_wanted(runner):
            return False
        with self._agent_lock:
            fresh = not self._agent.running
            if not self._agent.start():
                return False
            if fresh:
                now = self._clock()
                self._agent_hard_deadline = now + self._hard_limit
                self._agent_keep_until = max(self._agent_keep_until, now + self._grace)
            self._ensure_watchdog()
            return True

    def _ensure_watchdog(self) -> None:
        """Called with the agent lock held. The watchdog clears self._watchdog (under that lock) before it exits."""
        if self._agent_poll <= 0 or self._watchdog is not None:
            return
        self._watchdog_wake.clear()
        self._watchdog = threading.Thread(target=self._watch_agent, name="bluetooth-agent-watchdog", daemon=True)
        self._watchdog.start()

    def _watch_agent(self) -> None:
        while True:
            self._watchdog_wake.wait(self._agent_poll)  # real time between looks; the decisions use the injected clock
            if self.check_agent():
                return

    def check_agent(self) -> bool:
        """Stop the agent if it has outlived its welcome. True when no agent is running any more."""
        with self._agent_lock:
            if not self._agent.running:
                self._watchdog = None
                return True
            now = self._clock()
            reason = ""
            if now >= self._agent_hard_deadline:
                reason = "safety limit reached"
            else:
                with self._lock:
                    scanning = self._state == STATE_SCANNING
                if not scanning and not self._pair_lock.locked() and now >= self._agent_keep_until:
                    reason = "grace period over"
            if not reason:
                return False
            self._watchdog = None
            self._agent.stop(reason)
            return True

    def _extend_grace(self) -> None:
        with self._agent_lock:
            self._agent_keep_until = max(self._agent_keep_until, self._clock() + self._grace)

    def _stop_agent(self, reason: str, force: bool = False) -> None:
        with self._agent_lock:
            if self._pair_lock.locked() and not force:
                return  # a pairing is using it; pair() hands it over to the grace period when it ends
            self._watchdog = None
            self._agent.stop(reason)

    # -- pairing --------------------------------------------------------------------------------------------------

    def pair(self, address: str, runner: BluetoothctlRunner = run_bluetoothctl) -> Dict[str, Any]:
        """Pair, trust and connect one device. {"ok", "message", "name", "kind", "connected"}. Stops the scan first."""
        mac = normalize_address(address)
        if not mac:
            return _pair_failure("That is not a valid Bluetooth address.")
        if not self._pair_lock.acquire(blocking=False):
            return _pair_failure("Another device is being paired. Wait until it finishes.")
        try:
            result = self._pair_locked(mac, runner)
            self._tell(result["message"])  # only now: a first try that failed is not the end of it
            return result
        except Exception:
            log.exception("Pairing %s failed", mac)
            self._stop_agent("pairing failed with an error", force=True)
            return _pair_failure("Pairing failed. Try again.")
        finally:
            self._extend_grace()  # the controller may still be finishing its side of the bonding
            self._pair_lock.release()

    def _pair_locked(self, mac: str, runner: BluetoothctlRunner) -> Dict[str, Any]:
        thread = self._halt_scan()
        if thread is not None and thread is not threading.current_thread():
            # The round that is running is told to stop; let it end so two bluetoothctl runs do not fight.
            thread.join(ROUND_JOIN_SECONDS)
        # `scan off` is a no-op for our own rounds (each is a separate bluetoothctl process whose discovery ended with
        # it) but it is cheap and stops a scan somebody else left running.
        runner(["scan", "off"], 3.0)

        agent_up = self._ensure_agent(runner)
        if agent_up and not self._agent.wait_ready(self._agent_ready_seconds):
            _say("agent: not confirmed as the default agent yet, pairing anyway")

        entry = self._found_entry(mac) or _entry_from_devices(mac, runner)
        if entry is not None and entry["kind"] == KIND_OTHER:
            # Listed the moment it was heard, maybe before BlueZ knew what it is; how it is paired depends on that.
            info = runner(["info", mac], 5.0)
            if not _info_says_missing(info):
                entry = _entry(mac, entry["name"], info.output)
        if entry is not None and entry["kind"] == KIND_AUDIO:
            return self._pair_headphones(entry, runner)
        if entry is None or self._known_to_bluez(entry, runner) is None:
            return _pair_failure("That device is not nearby any more. Search again and choose it from the list.")
        return self._pair_once(entry, runner)

    def _pair_headphones(self, entry: Dict[str, Any], runner: BluetoothctlRunner) -> Dict[str, Any]:
        """Pair at once if they have just answered a classic search, or can be called over classic Bluetooth by their address.

        Otherwise find them with a classic search first. A try that fails is followed by one more.

        Headphones do not stay in pairing mode for long, so every second counts: AirPods that were paired the moment they
        answered were done 1.3 s later. But when they were heard over low energy last, BlueZ may pair them over low energy,
        which is no use for sound; and waiting for them to answer a classic search took another 35 s.
        """
        mac, name = entry["address"], entry["name"]
        with self._lock:
            just_heard = mac in self._heard_classic
        info = runner(["info", mac], 5.0)
        missing = _info_says_missing(info)
        unpaired = info.returncode == 0 and _info_flag(info.output, "Paired") is not True and not connected_info(info.output)
        if unpaired and not just_heard:
            self._tell(f"Pairing with {name}...")
            just_heard = self._call_over_classic(mac, name, info.output, runner)
        if missing or (unpaired and not just_heard):
            _say(f"{mac} {name} has to answer a classic search first")
            if not missing:
                runner(["remove", mac], 10.0)
            self._tell(f"Getting ready to pair {name}. Keep it in pairing mode.")
            if self._known_to_bluez(entry, runner) is None:
                message = f"{name} did not answer. Put it back in pairing mode, then search again."
                return self._answer(entry, False, message, connected=False, drop=True)
        answer = self._pair_once(entry, runner, FIRST_AUDIO_PAIR_SECONDS)
        # A failed try leaves nothing in BlueZ (_outcome saw to that), so what the next search finds is a fresh start again.
        if answer["ok"] or not _info_says_missing(runner(["info", mac], 5.0)):
            return answer
        self._tell(f"{name} did not pair yet. Trying once more: put it back in pairing mode if it has stopped, and wait.")
        if self._known_to_bluez(entry, runner) is None:
            return answer
        _say(f"trying {mac} {name} once more")
        return self._pair_once(entry, runner)

    def _call_over_classic(self, mac: str, name: str, info: str, runner: BluetoothctlRunner) -> bool:
        """Whether there is a classic connection now. With one, BlueZ pairs over classic Bluetooth too."""
        if self._classic_caller is None and runner is not run_bluetoothctl:
            return False
        if "(random)" in info.split("\n", 1)[0]:  # an address that only exists over low energy
            return False
        started = time.monotonic()
        result = (self._classic_caller or connect_over_classic)(mac)
        connected = connected_info(runner(["info", mac], 5.0).output)
        _say(
            f"{mac} {name} was last heard over low energy; called it over classic Bluetooth: "
            f"{'connected' if connected else 'not connected'} after {time.monotonic() - started:.1f} s"
            + (f" ({_first_line(result.output)})" if result.returncode != 0 else "")
        )
        return connected

    def _pair_once(self, entry: Dict[str, Any], runner: BluetoothctlRunner, pair_seconds: Optional[float] = None) -> Dict[str, Any]:
        mac = entry["address"]
        kind = KIND_CONTROLLER if entry["kind"] == KIND_CONTROLLER else KIND_AUDIO
        self._tell(f"Pairing with {entry['name']}...")
        _say(f"pairing {mac} {entry['name']} as {kind}; agent {'on' if self._agent.running else 'off'}"
             f"{', default' if self._agent.ready else ''}")
        result = pair_bluetooth_device(
            BluetoothDevice(mac, entry["name"]), self._pairing_runner(runner, pair_seconds), kind=kind
        )
        return self._outcome(entry, result, runner)

    def _pairing_runner(self, runner: BluetoothctlRunner, pair_seconds: Optional[float] = None) -> BluetoothctlRunner:
        """With our agent as the default one, `bluetoothctl pair` needs none of its own.

        pair_bluetooth_device runs `bluetoothctl --agent NoInputNoOutput pair` when it is given the real runner itself.
        That per-command agent would be the one BlueZ asks (it is registered by the process that asked to pair) and it
        waits for an answer on a stdin nobody types on. Passing a wrapper makes it run a plain `bluetoothctl pair`, so
        the question goes to the long-lived agent, which answers it. Without a ready agent the old way stays.
        """
        if runner is run_bluetoothctl and self._agent.ready:
            return lambda args, timeout: runner(args, pair_seconds if pair_seconds and args[0] == "pair" else timeout)
        return runner

    def _known_to_bluez(self, entry: Dict[str, Any], runner: BluetoothctlRunner) -> Optional[Dict[str, Any]]:
        """BlueZ forgets a device it has not seen for a while (TemporaryTimeout), and with it the address to connect to.

        A listed device that is gone from BlueZ is looked for again before pairing, for as many rounds as it takes to see it
        (three at most); one that is still in pairing mode turns up again at the same address. For headphones the search ends
        the moment they answer.
        """
        mac = entry["address"]
        if not _info_says_missing(runner(["info", mac], 5.0)):
            return entry
        _say(f"{mac} {entry['name']} is not known to BlueZ, searching for it")
        rounds = AGAIN_CONTROLLER_ROUNDS if entry["kind"] == KIND_CONTROLLER else AGAIN_OTHER_ROUNDS
        answered = None if entry["kind"] == KIND_CONTROLLER else threading.Event()

        def heard(text: str) -> None:
            if answered is not None and mac in _answering(text, ()):
                answered.set()

        for transport, seconds in rounds:
            if answered is not None:
                answered.clear()
            try:
                self._scan_round(self._scanner, seconds, runner, transport, answered, heard)
            except Exception:
                log.warning("The scan before pairing failed", exc_info=True)
            if not _info_says_missing(runner(["info", mac], 5.0)):
                return entry
        return None

    @staticmethod
    def _scan_round(
        scanner: Optional[BluetoothScanner],
        seconds: float,
        runner: BluetoothctlRunner,
        transport: str,
        stop: Optional[threading.Event] = None,
        heard: Optional[Callable[[str], None]] = None,
    ) -> List[BluetoothDevice]:
        if scanner is not None:
            return list(scanner(seconds, runner))
        return list(scan_for_devices(seconds, runner, transport, stop, heard=heard))

    def _outcome(self, entry: Dict[str, Any], result: BluetoothActionResult, runner: BluetoothctlRunner) -> Dict[str, Any]:
        """Turn the pairing steps into the page's answer, and claim success only if the bond really exists.

        pair_bluetooth_device counts "connected" as success even when `pair` failed. A controller that is connected
        but not bonded (it started the security procedure itself and nobody answered) shows up as an input device
        over an unencrypted link and drops it half a minute later, so the final `info` has the last word.
        """
        name, mac = entry["name"], entry["address"]
        info_result = self._wait_for_bond(mac, runner)
        info = info_result.output
        _say(
            f"bond check {mac} {name}: Paired={_flag_text(info, 'Paired')} Bonded={_flag_text(info, 'Bonded')} "
            f"Trusted={_flag_text(info, 'Trusted')} Connected={_flag_text(info, 'Connected')}"
        )
        if _unreachable(info_result):
            message = f"Could not confirm that {name} paired because Bluetooth did not answer. Check the Paired devices list."
            return self._answer(entry, False, message, connected=False, drop=False)

        bonded = _info_flag(info, "Paired") is True and _info_flag(info, "Bonded") is not False
        connected = connected_info(info)
        if bonded and connected:
            return self._answer(entry, True, f"Paired and connected {name}", connected=True, drop=True)
        if bonded:
            message = f"Paired {name}, but it did not connect. Turn it off and on again; it may connect by itself."
            return self._answer(entry, False, message, connected=False, drop=True)

        # Not bonded. Whatever pair/trust/connect left behind (a trusted device that connects without encryption)
        # would only get in the way of the next try, so start clean.
        removal = runner(["remove", mac], 10.0)
        _say(f"removed {mac} {name} (not bonded): {removal.returncode} {_first_line(removal.output)}")
        if connected:
            message = (
                f"{name} connected but did not finish pairing, so it would disconnect again. "
                "Put it back in pairing mode and try again."
            )
        else:
            # It may say "connected" and yet be gone again by now.
            detail = "it did not finish pairing" if result.success else result.message.strip()
            detail = detail[:1].lower() + detail[1:]
            message = (
                f"Could not pair {name}" + (f" ({detail})" if detail else "")
                + ". Make sure it is in pairing mode, then search again."
            )
        return self._answer(entry, False, message, connected=False, drop=True)

    def _wait_for_bond(self, mac: str, runner: BluetoothctlRunner) -> CommandResult:
        """`info` for the device, repeated until it shows as bonded (up to `bond_wait_seconds`) and returned as it last was.

        The count of polls, not the clock, ends the wait, so an injected clock that does not move cannot loop forever.
        """
        polls = max(1, int(math.ceil(self._bond_wait / self._bond_poll)) + 1)
        idle = 0
        result = runner(["info", mac], 5.0)
        for attempt in range(1, polls):
            info = result.output
            if _unreachable(result):
                return result
            if _info_flag(info, "Paired") is True and _info_flag(info, "Bonded") is not False:
                return result
            idle = idle + 1 if not connected_info(info) else 0
            if idle >= BOND_IDLE_POLLS:
                return result
            if attempt == 1:
                _say(f"waiting for {mac} to finish bonding (up to {self._bond_wait:.0f} s)")
            self._pause(threading.Event(), self._bond_poll)
            result = runner(["info", mac], 5.0)
        return result

    def _answer(self, entry: Dict[str, Any], ok: bool, message: str, connected: bool, drop: bool) -> Dict[str, Any]:
        with self._lock:
            if drop:  # paired now, or removed from BlueZ: either way it is not something to choose again from this list
                self._found = [item for item in self._found if item["address"] != entry["address"]]
        return {"ok": ok, "message": message, "name": entry["name"], "kind": entry["kind"], "connected": connected}

    def _tell(self, message: str) -> None:
        """What the page shows under the search button, while a device is being paired and after it."""
        with self._lock:
            if self._state != STATE_SCANNING:
                self._message = message

    def _halt_scan(self) -> Optional[threading.Thread]:
        with self._lock:
            self._stop.set()
            if self._state == STATE_SCANNING:
                self._state = STATE_DONE
                self._deadline = None
                self._message = "Pairing..."
            return self._thread

    def _found_entry(self, mac: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for entry in self._found:
                if entry["address"] == mac:
                    return dict(entry)
        return None

    # -- the worker -----------------------------------------------------------------------------------------------

    def _run(
        self,
        generation: int,
        stop: threading.Event,
        seconds: float,
        runner: BluetoothctlRunner,
        scanner: Optional[BluetoothScanner],
    ) -> None:
        known: Dict[str, Dict[str, Any]] = {}
        ignored: set = set()
        listed: set = set()
        try:
            power = set_bluetooth_power(True, runner)
            if not power.success:
                self._finish(generation, STATE_ERROR, f"Could not turn Bluetooth on ({power.message}).")
                if generation == self._generation:
                    self._stop_agent("Bluetooth could not be turned on")
                return
            if not self._ensure_agent(runner):
                # No long-lived agent (or a test runner): the preparation scan_bluetooth_devices does, which is of
                # little use on its own because those agents end with the command that registered them.
                runner(["agent", "NoInputNoOutput"], 5.0)
                runner(["default-agent"], 5.0)
            runner(["pairable", "on"], 5.0)
            if stop.is_set():
                return
            began = self._clock()
            deadline = began + seconds
            self._begin_scanning(generation, deadline)
            done = 0

            def show(entries: List[Dict[str, Any]]) -> None:
                self._add_devices(generation, entries)
                for entry in entries:
                    if entry["address"] not in listed:
                        listed.add(entry["address"])
                        _say(f"pairing mode: found {entry['name']} ({entry['kind']}) after {self._clock() - began:.0f} s")

            def heard(text: str) -> None:
                """List what the running round has just heard, instead of when it ends (a round takes up to 13 s)."""
                if transport == TRANSPORT_CLASSIC:
                    with self._lock:
                        self._heard_classic |= _answering(text, known)
                try:
                    show(_heard_devices(text, runner, known, ignored, stop))
                except Exception:  # the end of the round lists it too
                    log.warning("Could not list a device that was just heard", exc_info=True)

            while not stop.is_set():
                started = self._clock()
                remaining = deadline - started
                if remaining <= 0:
                    break
                transport, seconds_wanted = self._rounds[done % len(self._rounds)]
                chunk = min(seconds_wanted, remaining)
                done += 1
                if transport != TRANSPORT_CLASSIC:
                    with self._lock:
                        self._heard_classic = set()
                try:
                    found = self._scan_round(scanner, chunk, runner, transport, stop, heard)
                except Exception:
                    log.warning("A Bluetooth scan round failed", exc_info=True)
                    found = []
                if stop.is_set():
                    break
                entries = _round_devices(found, runner, known, ignored)
                show(entries)
                _say(f"pairing mode: {len(entries)} listed after a {chunk:.0f} s round ({transport})")
                spent = self._clock() - started
                if spent < chunk and not stop.is_set():
                    # A scan that returns at once (bluetoothctl failing) must not turn into a busy loop.
                    self._pause(stop, chunk - spent)
            runner(["scan", "off"], 3.0)
            self._finish(generation, STATE_DONE, None)
            self._extend_grace()  # the agent stays for a while so a late tap on a device can still pair
        except Exception:
            log.exception("Bluetooth pairing mode failed")
            self._finish(generation, STATE_ERROR, "The Bluetooth search failed. Try again.")
            if generation == self._generation:  # not a newer window's agent
                self._stop_agent("the search failed with an error", force=True)

    def _pause(self, stop: threading.Event, seconds: float) -> None:
        if self._sleep is not None:
            self._sleep(seconds)
        else:
            stop.wait(seconds)  # wakes at once when stop() is called

    def _begin_scanning(self, generation: int, deadline: float) -> None:
        with self._lock:
            if generation == self._generation and self._state == STATE_SCANNING:
                self._deadline = deadline
                self._message = "Looking for devices. Put the device you want to pair in pairing mode now."

    def _add_devices(self, generation: int, entries: List[Dict[str, Any]]) -> None:
        with self._lock:
            if generation != self._generation or self._state != STATE_SCANNING:
                return  # stopped, or a newer scan has taken over
            by_address = {entry["address"]: index for index, entry in enumerate(self._found)}
            for entry in entries:
                index = by_address.get(entry["address"])
                if index is None:
                    by_address[entry["address"]] = len(self._found)
                    self._found.append(dict(entry))
                else:
                    self._found[index] = dict(entry)

    def _finish(self, generation: int, state: str, message: Optional[str]) -> None:
        with self._lock:
            if generation != self._generation or self._state != STATE_SCANNING:
                return
            self._state = state
            self._deadline = None
            self._message = message if message is not None else _done_message(len(self._found))


def _round_devices(
    found: List[BluetoothDevice],
    runner: BluetoothctlRunner,
    known: Dict[str, Dict[str, Any]],
    ignored: set,
) -> List[Dict[str, Any]]:
    """What one scan round saw: named, not yet paired devices with their kind.

    `known` remembers devices already classified (not the "other" ones: BlueZ fills in a device's icon and profiles a
    moment after it first shows up, so those are looked at again), `ignored` the paired ones, which are skipped without
    another `info` call.
    """
    listed = parse_bluetooth_devices(runner(["devices"], 5.0).output)
    candidates = named_devices(enrich_device_names(merged_devices(found, listed), runner))
    paired = {device.address.upper() for device in _paired_device_list(runner)}
    entries = []
    for device in candidates:
        address = device.address.upper()
        if address in paired or address in ignored:
            continue
        previous = known.get(address)
        if previous is not None and previous["name"] == device.name and previous["kind"] != KIND_OTHER:
            entries.append(previous)
            continue
        info = runner(["info", address], 5.0).output
        if _info_flag(info, "Paired") is True:
            ignored.add(address)
            continue
        entry = _entry(address, device.name, info)
        known[address] = entry
        entries.append(entry)
    return entries


def _answering(text: str, known: Container[str]) -> set:
    """The addresses in lines a running search has just printed that answered it just now.

    A search begins by printing every device BlueZ still remembers as if it were new, so that only counts for one that is
    not `known` yet. One that is answers with a new signal strength.
    """
    addresses = set()
    for line in strip_ansi(text).splitlines():
        match = DEVICE_LINE_PATTERN.search(line.strip())
        if match is None:
            continue
        address = match.group(1).upper()
        if match.group(2).startswith("RSSI:") or ("[NEW]" in line and address not in known):
            addresses.add(address)
    return addresses


def _heard_devices(
    text: str,
    runner: BluetoothctlRunner,
    known: Dict[str, Dict[str, Any]],
    ignored: set,
    stop: threading.Event,
) -> List[Dict[str, Any]]:
    """The devices in lines a running search has just printed that are not listed yet under that name.

    One `info` call for each of them and none for the rest: a search repeats itself a lot. A device without a name waits
    until it has one, and one of an unknown kind is looked at again when the round ends (`_round_devices`).
    """
    entries = []
    for device in named_devices(parse_bluetooth_devices(text)):
        address = device.address.upper()
        previous = known.get(address)
        if address in ignored or (previous is not None and previous["name"] == device.name):
            continue
        if stop.is_set():
            break
        info = runner(["info", address], 5.0)
        if _info_says_missing(info):
            continue
        if _info_flag(info.output, "Paired") is True:
            ignored.add(address)
            continue
        known[address] = _entry(address, device.name, info.output)
        entries.append(known[address])
    return entries


def _entry_from_devices(mac: str, runner: BluetoothctlRunner) -> Optional[Dict[str, Any]]:
    """A device that is not in the scan list but that BlueZ knows about (it is in `devices`)."""
    for device in parse_bluetooth_devices(runner(["devices"], 5.0).output):
        if device.address.upper() == mac:
            info = runner(["info", mac], 5.0).output
            return _entry(mac, name_from_info(info) or device.name, info)
    return None
