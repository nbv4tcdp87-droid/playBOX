from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Sequence


# A search is made of rounds, each one a run of bluetoothctl that looks for one kind of device. A plain `scan on` is no good for
# headphones: the Pi's chip can not look for both kinds at once, so Linux listens for low-energy devices for the first 5.1 seconds
# and only then asks for classic ones, for 5.1 seconds, and then rests for 5. A classic device that is slow to answer is missed.
# `bluetoothctl scan bredr` is no better: BlueZ 5.66 (Raspberry Pi OS Bookworm) forgets to pass the `bredr` on, and what the radio
# does is a plain `scan on` (seen in a recording of it). Setting `scan.transport` first does work; see `scan_commands`.
TRANSPORT_ANY = "on"
TRANSPORT_CLASSIC = "bredr"
TRANSPORT_LOW_ENERGY = "le"
# One full classic search is 10.24 s; the rest is for starting it and for asking a device its name.
CLASSIC_ROUND_SECONDS = 13.0
LOW_ENERGY_ROUND_SECONDS = 5.0
CLASSIC_ROUND = (TRANSPORT_CLASSIC, CLASSIC_ROUND_SECONDS)
LOW_ENERGY_ROUND = (TRANSPORT_LOW_ENERGY, LOW_ENERGY_ROUND_SECONDS)
# Sound goes out over A2DP, which only classic devices have. A controller can be either kind.
AUDIO_ROUNDS = (CLASSIC_ROUND,)
CONTROLLER_ROUNDS = (LOW_ENERGY_ROUND, CLASSIC_ROUND)
# The longest the player's menu searches. It stops earlier, but not before MIN_ROUNDS, once a new device of the right kind is there:
# the first one to answer may be a neighbour's.
DEFAULT_PAIR_SCAN_SECONDS = 65
MIN_ROUNDS = 2
# Calling a device by its address takes the Pi 5 seconds to give up on; the rest is for asking what it can do, and for pairing.
CLASSIC_CALL_SECONDS = 12.0
AUDIO_SINK_UUID = "0000110b-0000-1000-8000-00805f9b34fb"
SCAN_POLL_SECONDS = 0.25
AUDIO_UUID_MARKERS = (
    "icon: audio-",
    "audio sink",
    "audio source",
    "a2dp",
    "headset",
    "headphones",
    "handsfree",
    "hands-free",
)
AUDIO_NAME_MARKERS = (
    "airpods",
    "buds",
    "earbud",
    "headphone",
    "headphones",
    "headset",
    "speaker",
    "sound",
)
# What a game controller or remote shows in `bluetoothctl info`: the Human Interface Device profile and an input icon.
CONTROLLER_UUID_MARKERS = ("human interface device", "00001124-")
CONTROLLER_ICON_MARKERS = ("icon: input-gaming", "icon: input-joystick")
CONTROLLER_NOT_MARKERS = ("icon: input-keyboard", "icon: input-mouse", "icon: input-tablet")
CONTROLLER_NAME_MARKERS = (
    "controller",
    "gamepad",
    "joy-con",
    "joycon",
    "dualshock",
    "dualsense",
    "wireless controller",
    "8bitdo",
    "gamesir",
    "xbox",
    "remote",
)
KIND_AUDIO = "audio"
KIND_CONTROLLER = "controller"
DEVICE_LINE_PATTERN = re.compile(
    r"(?:\[[^\]]+\]\s+)?Device\s+([0-9A-Fa-f:]{17})\s+(.+)$"
)
DEVICE_NAME_CHANGE_PATTERN = re.compile(
    r"(?:\[[^\]]+\]\s+)?Device\s+([0-9A-Fa-f:]{17})\s+(Name|Alias):\s+(.+)$"
)
# Colours, and the \x01 and \x02 that bluetoothctl puts around each of them.
ANSI_PATTERN = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[\x01\x02]")
MAC_ADDRESS_PATTERN = re.compile(r"^[0-9A-Fa-f:]{17}$")
INFO_NAME_PATTERN = re.compile(r"^\s*(Alias|Name):\s+(.+)$")
DEVICE_PROPERTY_PREFIXES = (
    "advertising data",
    "appearance:",
    "class:",
    "connected:",
    "icon:",
    "legacy pairing:",
    "manufacturerdata",
    "modalias:",
    "paired:",
    "rssi:",
    "service data",
    "txpower:",
    "uuids:",
)


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    output: str = ""


@dataclass(frozen=True)
class BluetoothDevice:
    address: str
    name: str


@dataclass(frozen=True)
class BluetoothActionResult:
    success: bool
    message: str
    enabled: bool | None = None
    connected: bool | None = None
    device_address: str = ""
    device_name: str = ""
    devices: tuple[BluetoothDevice, ...] = ()
    # "controller" results leave the audio output alone: a paired game controller is not a speaker.
    kind: str = KIND_AUDIO


NO_ANSWER = "It did not answer"

BluetoothctlRunner = Callable[[Sequence[str], float], CommandResult]
BluetoothScanner = Callable[[float, BluetoothctlRunner], list[BluetoothDevice]]


def run_bluetoothctl(args: Sequence[str], timeout: float = 5.0) -> CommandResult:
    try:
        completed = subprocess.run(
            ["bluetoothctl", *args],
            capture_output=True,
            check=False,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return CommandResult(127, "bluetoothctl is not installed")
    except subprocess.TimeoutExpired as error:
        output = combine_output(error.stdout, error.stderr)
        return CommandResult(124, output or "bluetoothctl timed out")

    return CommandResult(
        completed.returncode,
        combine_output(completed.stdout, completed.stderr),
    )


def run_bluetoothctl_with_agent(args: Sequence[str], timeout: float = 30.0) -> CommandResult:
    timeout_seconds = max(1, int(timeout))
    try:
        completed = subprocess.run(
            [
                "bluetoothctl",
                "--agent",
                "NoInputNoOutput",
                "--timeout",
                str(timeout_seconds),
                *args,
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=timeout_seconds + 5,
        )
    except FileNotFoundError:
        return CommandResult(127, "bluetoothctl is not installed")
    except subprocess.TimeoutExpired as error:
        output = combine_output(error.stdout, error.stderr)
        return CommandResult(124, output or "bluetoothctl timed out")

    return CommandResult(
        completed.returncode,
        combine_output(completed.stdout, completed.stderr),
    )


def connect_over_classic(address: str, timeout: float = CLASSIC_CALL_SECONDS) -> CommandResult:
    """Connect to a speaker's or headphones' sound over classic Bluetooth, without it having to answer a search first.

    `bluetoothctl connect` and `pair` take the radio BlueZ heard the device on last, and that may be low energy, where there
    is no sound. BlueZ's ConnectProfile, which bluetoothctl 5.66 has no command for, always goes over classic Bluetooth. It
    pairs on the way when the device asks for that.
    """
    device = "/org/bluez/hci0/dev_" + address.upper().replace(":", "_")
    command = ["busctl", f"--timeout={int(timeout)}", "call", "org.bluez", device, "org.bluez.Device1", "ConnectProfile", "s", AUDIO_SINK_UUID]
    try:
        done = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout + 2
        )
    except FileNotFoundError:
        return CommandResult(127, "busctl is not installed")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "busctl timed out")
    return CommandResult(done.returncode, done.stdout.strip())


def combine_output(stdout: str | bytes | None, stderr: str | bytes | None) -> str:
    parts = []
    for value in (stdout, stderr):
        if isinstance(value, bytes):
            value = value.decode(errors="replace")
        if value:
            parts.append(value.strip())
    return "\n".join(parts).strip()


def bluetooth_powered(runner: BluetoothctlRunner = run_bluetoothctl) -> bool:
    result = runner(["show"], 5.0)
    return "Powered: yes" in result.output


def wait_for_bluetooth_power(
    enabled: bool,
    runner: BluetoothctlRunner = run_bluetoothctl,
    timeout: float = 3.0,
) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if bluetooth_powered(runner) == enabled:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def set_bluetooth_power(
    enabled: bool,
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> BluetoothActionResult:
    if enabled:
        unblock_bluetooth_adapter()

    result = runner(["power", "on" if enabled else "off"], 8.0)
    if result.returncode != 0:
        return BluetoothActionResult(
            False,
            short_message(result.output, fallback="Bluetooth unavailable"),
            enabled=None,
        )

    changed = wait_for_bluetooth_power(enabled, runner)
    powered = enabled if changed else bluetooth_powered(runner)
    if powered != enabled:
        return BluetoothActionResult(
            False,
            "Bluetooth did not change",
            enabled=powered,
            connected=False if not powered else None,
        )

    return BluetoothActionResult(
        True,
        "Bluetooth enabled" if enabled else "Bluetooth disabled",
        enabled=enabled,
        connected=False if not enabled else None,
    )


def unblock_bluetooth_adapter() -> None:
    rfkill = shutil.which("rfkill")
    if not rfkill:
        return
    try:
        subprocess.run(
            [rfkill, "unblock", "bluetooth"],
            capture_output=True,
            check=False,
            text=True,
            timeout=3.0,
        )
    except Exception:
        return


def pair_bluetooth_audio_device(
    scan_seconds: float = DEFAULT_PAIR_SCAN_SECONDS,
    runner: BluetoothctlRunner = run_bluetoothctl,
    scanner: BluetoothScanner | None = None,
) -> BluetoothActionResult:
    scan_result = scan_bluetooth_devices(scan_seconds, runner, scanner)
    if not scan_result.success or not scan_result.devices:
        return scan_result
    return pair_bluetooth_device(scan_result.devices[0], runner)


def scan_bluetooth_devices(
    scan_seconds: float = DEFAULT_PAIR_SCAN_SECONDS,
    runner: BluetoothctlRunner = run_bluetoothctl,
    scanner: BluetoothScanner | None = None,
    kind: str = KIND_AUDIO,
) -> BluetoothActionResult:
    power_result = set_bluetooth_power(True, runner)
    if not power_result.success:
        return replace(power_result, kind=kind)

    runner(["agent", "NoInputNoOutput"], 5.0)
    runner(["default-agent"], 5.0)
    runner(["pairable", "on"], 5.0)

    devices = search_in_rounds(scan_seconds, runner, scanner, kind)
    runner(["scan", "off"], 3.0)
    if kind == KIND_CONTROLLER:
        controllers = controller_candidates(devices, runner)
        if controllers:
            devices = sorted(controllers, key=lambda device: device.name.lower())
        if not devices:
            return BluetoothActionResult(False, "No controller found", enabled=True, kind=kind)
        return BluetoothActionResult(True, "Choose a controller", enabled=True, devices=tuple(devices), kind=kind)
    audio_devices = audio_candidates(devices, runner)
    if audio_devices:
        devices = sorted(audio_devices, key=lambda device: audio_device_sort_key(device, runner))
    else:
        devices = unpaired_devices(devices, runner)  # a paired controller is not a speaker that was just found
    if not devices:
        return BluetoothActionResult(False, "No devices found", enabled=True)

    return BluetoothActionResult(
        True,
        "Choose a device",
        enabled=True,
        devices=tuple(devices),
    )


def search_in_rounds(
    scan_seconds: float,
    runner: BluetoothctlRunner,
    scanner: BluetoothScanner | None,
    kind: str,
) -> list[BluetoothDevice]:
    """Every named device seen in up to `scan_seconds` of rounds; ends early once a new device of `kind` has been found."""
    rounds = CONTROLLER_ROUNDS if kind == KIND_CONTROLLER else AUDIO_ROUNDS
    candidates = controller_candidates if kind == KIND_CONTROLLER else audio_candidates
    devices: list[BluetoothDevice] = []
    spent = 0.0
    done = 0
    while spent < scan_seconds:
        transport, seconds = rounds[done % len(rounds)]
        seconds = min(seconds, scan_seconds - spent)
        found = scanner(seconds, runner) if scanner else scan_for_devices(seconds, runner, transport)
        devices = merged_devices(devices, named_devices(enrich_device_names(found, runner)))
        spent += seconds
        done += 1
        new = unpaired_devices(candidates(devices, runner), runner)
        print(f"Bluetooth search: {len(devices)} known, {len(new)} new of kind {kind} after round {done} ({transport}, {seconds:g} s)")
        if new and done >= MIN_ROUNDS:
            break
    return devices


def unpaired_devices(
    devices: list[BluetoothDevice],
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> list[BluetoothDevice]:
    return [device for device in devices if "paired: yes" not in runner(["info", device.address], 5.0).output.lower()]


def pair_bluetooth_device(
    device: BluetoothDevice,
    runner: BluetoothctlRunner = run_bluetoothctl,
    kind: str = KIND_AUDIO,
) -> BluetoothActionResult:
    result = pair_bluetooth_device_once(device, runner)
    return result if kind == KIND_AUDIO else replace(result, kind=kind)


def pair_bluetooth_device_once(
    device: BluetoothDevice,
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> BluetoothActionResult:
    device = enrich_device_name(device, runner)

    last_error = ""
    pair_result = (
        run_bluetoothctl_with_agent(["pair", device.address], 30.0)
        if runner is run_bluetoothctl
        else runner(["pair", device.address], 30.0)
    )
    print(f"Bluetooth pair {device.address} {device.name}: {pair_result.returncode} {pair_result.output}")
    if pair_result.returncode != 0 and not already_paired(pair_result.output):
        last_error = pairing_error(pair_result)
    elif gave_up_waiting(pair_result):
        last_error = NO_ANSWER

    runner(["trust", device.address], 10.0)
    connect_result = connect_bluetooth_device(device, runner)
    info_result = runner(["info", device.address], 5.0)
    print(f"Bluetooth connect {device.address} {device.name}: {connect_result.returncode} {connect_result.output}")
    print(f"Bluetooth info {device.address} {device.name}: {info_result.output}")
    if connected_info(info_result.output) or "Connection successful" in connect_result.output:
        return BluetoothActionResult(
            True,
            "Bluetooth connected",
            enabled=True,
            connected=True,
            device_address=device.address,
            device_name=device.name,
        )
    # A failed pairing is the real reason: BlueZ forgets the device then, so connecting only says "not available".
    last_error = last_error or short_message(connect_result.output, fallback="Could not connect")

    return BluetoothActionResult(False, last_error or "Could not connect", enabled=True)


def connect_bluetooth_device(
    device: BluetoothDevice,
    runner: BluetoothctlRunner = run_bluetoothctl,
    attempts: int = 3,
) -> CommandResult:
    last_result = CommandResult(1, "Could not connect")
    for attempt in range(max(1, attempts)):
        last_result = runner(["connect", device.address], 20.0)
        if connection_successful(last_result.output):
            return last_result
        if "not available" in last_result.output.lower():
            return last_result  # BlueZ does not know it (any more): asking again can not help
        if attempt < attempts - 1:
            time.sleep(1.0)
    return last_result


def gave_up_waiting(result: CommandResult) -> bool:
    """`bluetoothctl --timeout 30 pair` ends without an error when the device never answered."""
    lower = result.output.lower()
    return "attempting to pair" in lower and "successful" not in lower and "failed" not in lower and not already_paired(lower)


def pairing_error(result: CommandResult) -> str:
    """Why `pair` failed, short enough for the display."""
    lower = result.output.lower()
    if result.returncode == 124 or gave_up_waiting(result):
        return NO_ANSWER
    if "not available" in lower:
        return "It is not nearby any more"
    if "authenticationtimeout" in lower or "connectionattemptfailed" in lower:
        return NO_ANSWER
    if "authentication" in lower:
        return "It refused to pair"
    lines = [line for line in result.output.splitlines() if "attempting to pair" not in line.lower()]
    return short_message("\n".join(lines), fallback="Pairing failed")


def unpair_connected_bluetooth_audio_device(
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> BluetoothActionResult:
    device = connected_bluetooth_audio_device(runner) or paired_bluetooth_audio_device(runner)
    if device is None:
        return BluetoothActionResult(
            True,
            "Bluetooth unpaired",
            enabled=bluetooth_powered(runner),
            connected=False,
        )

    runner(["untrust", device.address], 5.0)
    runner(["unblock", device.address], 5.0)
    disconnect_result = runner(["disconnect", device.address], 10.0)
    print(
        f"Bluetooth unpair {device.address} {device.name}: "
        f"disconnect={disconnect_result.returncode} {disconnect_result.output}"
    )
    if disconnect_result.returncode == 0 or "Successful disconnected" in disconnect_result.output:
        return BluetoothActionResult(
            True,
            "Bluetooth unpaired",
            enabled=True,
            connected=False,
            device_address=device.address,
            device_name=device.name,
        )

    return BluetoothActionResult(
        False,
        short_message(disconnect_result.output, fallback="Could not unpair"),
        enabled=True,
        connected=True,
        device_address=device.address,
        device_name=device.name,
    )


def remove_bluetooth_device(
    device: BluetoothDevice,
    runner: BluetoothctlRunner = run_bluetoothctl,
    attempts: int = 3,
) -> CommandResult:
    last_result = CommandResult(1, "Could not unpair")
    for _attempt in range(max(1, attempts)):
        last_result = runner(["remove", device.address], 10.0)
        if last_result.returncode == 0 or "Device has been removed" in last_result.output:
            return CommandResult(0, last_result.output)
        time.sleep(0.4)
    return last_result


def bluetooth_device_removed(
    address: str,
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> bool:
    info = runner(["info", address], 5.0)
    if info.returncode != 0:
        return True
    lower = info.output.lower()
    return "not available" in lower or "missing device address" in lower


def pair_bluetooth_device_with_live_scan(device: BluetoothDevice) -> CommandResult:
    commands = [
        ("power on\n", 0.3),
        ("agent NoInputNoOutput\n", 0.3),
        ("default-agent\n", 0.3),
        ("pairable on\n", 0.3),
        ("scan on\n", 8.0),
        (f"pair {device.address}\n", 10.0),
        (f"trust {device.address}\n", 1.0),
        (f"connect {device.address}\n", 8.0),
        (f"info {device.address}\n", 1.0),
        ("quit\n", 0.1),
    ]
    try:
        process = subprocess.Popen(
            ["bluetoothctl", "--agent", "NoInputNoOutput"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except FileNotFoundError:
        return CommandResult(127, "bluetoothctl is not installed")

    output = ""
    try:
        if process.stdin is None:
            return CommandResult(1, "bluetoothctl stdin unavailable")
        for command, delay in commands:
            process.stdin.write(command)
            process.stdin.flush()
            time.sleep(delay)
        process.stdin.close()
        process.stdin = None
        output, _ = process.communicate(timeout=10)
    except (BrokenPipeError, ValueError) as error:
        try:
            process.kill()
            output, _ = process.communicate(timeout=5)
        except Exception:
            pass
        return CommandResult(1, f"bluetoothctl command failed: {error}\n{output}")
    except subprocess.TimeoutExpired:
        process.kill()
        output, _ = process.communicate(timeout=5)
    return CommandResult(process.returncode or 0, output or "")


def scan_for_devices(
    scan_seconds: float,
    runner: BluetoothctlRunner = run_bluetoothctl,
    transport: str = TRANSPORT_ANY,
    stop: threading.Event | None = None,
    heard: Callable[[str], None] | None = None,
) -> list[BluetoothDevice]:
    scan_output = run_timed_scan(scan_seconds, transport, stop, heard)
    if stop is not None and stop.is_set():  # somebody is waiting to pair; the questions below take seconds
        return []
    return named_devices(
        enrich_device_names(
            merged_devices(
                parse_bluetooth_devices(scan_output),
                parse_bluetooth_devices(runner(["devices"], 5.0).output),
            ),
            runner,
        )
    )


def scan_commands(transport: str) -> str:
    """What to type into bluetoothctl for a search of one kind. It takes several commands, so it has to be run interactively."""
    return ("" if transport == TRANSPORT_ANY else f"scan.transport {transport}\n") + "scan on\n"


def run_timed_scan(
    scan_seconds: float,
    transport: str = TRANSPORT_ANY,
    stop: threading.Event | None = None,
    heard: Callable[[str], None] | None = None,
) -> str:
    """What bluetoothctl prints while it searches for `scan_seconds`. Setting `stop` ends it at once (BlueZ stops searching with it).

    `heard` gets the new lines while the search runs, a moment after they were printed.
    """
    timeout_seconds = max(1, int(scan_seconds))
    # A terminal, not a pipe: into a pipe bluetoothctl prints nothing until it ends, and then everything at once.
    terminal, its_end = os.openpty()
    try:
        process = subprocess.Popen(
            ["bluetoothctl"],
            stdin=subprocess.PIPE,  # stays open: bluetoothctl quits when it ends, so also when this program does
            stdout=its_end,
            stderr=its_end,
            bufsize=0,
            env={**os.environ, "TERM": "dumb"},  # the same output whatever this program was started from
        )
    except FileNotFoundError:
        os.close(terminal)
        return ""
    finally:
        os.close(its_end)
    lines: list[str] = []
    reader = threading.Thread(target=collect_lines, args=(terminal, lines), name="bluetooth-scan-output", daemon=True)
    reader.start()
    try:
        process.stdin.write(scan_commands(transport).encode())
    except OSError:  # it has ended already
        pass
    deadline = time.monotonic() + timeout_seconds
    told = 0
    ended = False
    try:
        while not ended:
            reader.join(SCAN_POLL_SECONDS)
            ended = not reader.is_alive()
            if (stop is not None and stop.is_set()) or time.monotonic() >= deadline:
                break
            fresh = lines[told:]
            told += len(fresh)
            if fresh and heard is not None:
                heard("".join(fresh))
    finally:
        if not ended:
            process.kill()
            reader.join(2.0)
        process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:  # it closed its output but did not exit
            process.kill()
            process.wait()
    return "".join(lines).strip()


def collect_lines(terminal: int, lines: list[str]) -> None:
    """Add what is printed to `terminal` to `lines`, a line at a time, until nobody has it open any more; then close it."""
    try:
        with open(terminal, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                lines.append(line)
    except (OSError, ValueError):  # Linux reports the end of a terminal as an error
        pass


def parse_bluetooth_devices(output: str) -> list[BluetoothDevice]:
    devices: dict[str, BluetoothDevice] = {}
    for line in output.splitlines():
        line = strip_ansi(line).strip()
        name_match = DEVICE_NAME_CHANGE_PATTERN.search(line)
        if name_match:
            address = name_match.group(1).upper()
            name = name_match.group(3).strip()
            if name and not is_mac_address(name.replace("-", ":")):
                devices[address] = BluetoothDevice(address, name)
            continue

        match = DEVICE_LINE_PATTERN.search(line)
        if not match:
            continue
        address = match.group(1).upper()
        name = name_without_mac_fallback(match.group(2).strip())
        if is_device_property_update(name):
            continue
        devices.setdefault(address, BluetoothDevice(address, name or address))
    return list(devices.values())


def strip_ansi(value: str) -> str:
    return ANSI_PATTERN.sub("", value)


def name_without_mac_fallback(name: str) -> str:
    normalized = name.replace("-", ":")
    return "" if is_mac_address(normalized) else name


def is_device_property_update(value: str) -> bool:
    lower = value.strip().lower()
    return any(lower.startswith(prefix) for prefix in DEVICE_PROPERTY_PREFIXES)


def merged_devices(*groups: list[BluetoothDevice]) -> list[BluetoothDevice]:
    devices: dict[str, BluetoothDevice] = {}
    for group in groups:
        for device in group:
            devices.setdefault(device.address, device)
    return list(devices.values())


def named_devices(devices: list[BluetoothDevice]) -> list[BluetoothDevice]:
    return [device for device in devices if has_display_name(device)]


def has_display_name(device: BluetoothDevice) -> bool:
    if not device.name:
        return False
    if device.name == device.address:
        return False
    return not is_mac_address(device.name.replace("-", ":"))


def enrich_device_names(
    devices: list[BluetoothDevice],
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> list[BluetoothDevice]:
    return [enrich_device_name(device, runner) for device in devices]


def enrich_device_name(
    device: BluetoothDevice,
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> BluetoothDevice:
    if device.name and not is_mac_address(device.name):
        return device
    info = runner(["info", device.address], 5.0).output
    name = name_from_info(info)
    if not name:
        return device
    return BluetoothDevice(device.address, name)


def name_from_info(info: str) -> str:
    names: dict[str, str] = {}
    for line in info.splitlines():
        match = INFO_NAME_PATTERN.match(line)
        if match:
            names[match.group(1)] = match.group(2).strip()
    return names.get("Alias") or names.get("Name") or ""


def is_mac_address(value: str) -> bool:
    return bool(MAC_ADDRESS_PATTERN.match(value.strip()))


def audio_candidates(
    devices: list[BluetoothDevice],
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> list[BluetoothDevice]:
    candidates = []
    for device in devices:
        info = runner(["info", device.address], 5.0).output
        name = name_from_info(info) or device.name
        if audio_device_info(info) or audio_device_name(name):
            candidates.append(device)
    return candidates


def audio_device_sort_key(
    device: BluetoothDevice,
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> tuple[int, str]:
    info = runner(["info", device.address], 5.0).output
    name = (name_from_info(info) or device.name).lower()
    if audio_device_name(name):
        return (0, name)
    if audio_device_info(info):
        return (1, name)
    return (2, name)


def controller_candidates(
    devices: list[BluetoothDevice],
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> list[BluetoothDevice]:
    candidates = []
    for device in devices:
        info = runner(["info", device.address], 5.0).output
        name = name_from_info(info) or device.name
        if controller_device_info(info) or controller_device_name(name):
            candidates.append(device)
    return candidates


def controller_device_info(info: str) -> bool:
    lower = info.lower()
    if any(marker in lower for marker in CONTROLLER_NOT_MARKERS):
        return False
    return any(marker in lower for marker in CONTROLLER_ICON_MARKERS + CONTROLLER_UUID_MARKERS)


def controller_device_name(name: str) -> bool:
    lower = name.lower()
    return any(marker in lower for marker in CONTROLLER_NAME_MARKERS)


def audio_device_info(info: str) -> bool:
    lower = info.lower()
    return any(marker in lower for marker in AUDIO_UUID_MARKERS)


def audio_device_name(name: str) -> bool:
    lower = name.lower()
    return any(marker in lower for marker in AUDIO_NAME_MARKERS)


def already_paired(output: str) -> bool:
    lower = output.lower()
    return "already" in lower and ("paired" in lower or "exists" in lower)


def connected_info(info: str) -> bool:
    return "Connected: yes" in info


def connection_successful(output: str) -> bool:
    lower = output.lower()
    return "connection successful" in lower or "connected: yes" in lower


def connected_bluetooth_audio_device(
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> BluetoothDevice | None:
    devices = parse_bluetooth_devices(runner(["devices", "Connected"], 5.0).output)
    if not devices:
        devices = parse_bluetooth_devices(runner(["devices"], 5.0).output)
    for device in devices:
        info = runner(["info", device.address], 5.0).output
        name = name_from_info(info) or device.name
        if connected_info(info) and (audio_device_info(info) or audio_device_name(name)):
            return enrich_device_name(device, runner)
    return None


def paired_bluetooth_audio_device(
    runner: BluetoothctlRunner = run_bluetoothctl,
) -> BluetoothDevice | None:
    devices = parse_bluetooth_devices(runner(["devices"], 5.0).output)
    for device in devices:
        info = runner(["info", device.address], 5.0).output
        name = name_from_info(info) or device.name
        lower = info.lower()
        remembered = "paired: yes" in lower or "trusted: yes" in lower or "bonded: yes" in lower
        if remembered and (audio_device_info(info) or audio_device_name(name)):
            return enrich_device_name(device, runner)
    return None


def bluealsa_available() -> bool:
    if shutil.which("bluealsa") or shutil.which("bluealsa-aplay"):
        return True
    try:
        completed = subprocess.run(
            ["aplay", "-L"],
            capture_output=True,
            check=False,
            text=True,
            timeout=5.0,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return "bluealsa" in completed.stdout.lower()


def preferred_bluetooth_alsa_device() -> str | None:
    if not bluealsa_available():
        return None
    device = connected_bluetooth_audio_device()
    if device is None:
        return None
    return f"bluealsa:DEV={device.address},PROFILE=a2dp"


def short_message(output: str, fallback: str) -> str:
    for line in output.splitlines():
        line = line.strip()
        if line:
            return line[:32]
    return fallback
