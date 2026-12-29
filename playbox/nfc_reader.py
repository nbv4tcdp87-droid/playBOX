from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path
from typing import Callable, Protocol

from .nfc_cards import normalize_uid, record_scan


# The classic way (Pn532I2cSource): ask the chip to wait for a card, wait POLL_TIMEOUT_SECONDS, rest POLL_PAUSE_SECONDS, ask
# again. The comment that used to be here said this keeps the radio on about a quarter of the time. It does not: the chip keeps
# scanning, radio on, after the host stops waiting (measured on the user's Pi on 12 December 2026: a card laid on the reader
# 0.65 s after a poll started was noticed at once), so with a new poll every 0.42 s the radio was on nearly all the time.
POLL_TIMEOUT_SECONDS = 0.12
POLL_PAUSE_SECONDS = 0.30
REPEAT_SUPPRESS_SECONDS = 4.0

# The low-power way (Pn532AutoPollSource): the chip's own InAutoPoll. It polls every ACTIVE_PERIOD (or IDLE_PERIOD) x 150 ms by
# itself and turns its radio off between polls (a single poll took about 76 ms and left the radio off on an empty reader); the Pi
# only reads one status byte every ACTIVE_CHECK_SECONDS (IDLE_CHECK_SECONDS) and picks the answer up when there is one.
RF_CONFIGURATION = 0x32
IN_AUTO_POLL = 0x60
AUTO_POLL_FOR_EVER = 0xFF
AUTO_POLL_ISO14443A = 0x10  # "Mifare card": ISO 14443-A at 106 kbit/s, which is what the cards are
ACTIVE_PERIOD = 2  # x 150 ms = 0.3 s: a card is noticed in about half a second
IDLE_PERIOD = 6  # x 150 ms = 0.9 s: once nothing has happened for IDLE_AFTER_SECONDS
ACTIVE_CHECK_SECONDS = 0.25
IDLE_CHECK_SECONDS = 0.5
IDLE_AFTER_SECONDS = 120.0
RESTART_SECONDS = 60.0  # the poll is started again now and then, so a chip that lost it does not stay deaf
MAX_STATUS_ERRORS = 40  # in a row, then the reader is opened again


# The reader can have an I2C bus of its own, made in software on GPIO22 (SDA) and GPIO27 (SCL) by the i2c-gpio overlay
# (installer option --nfc-own-bus), so that pins 3 and 5 are free for something else (a power board).
OWN_BUS = 3
SYS_I2C = Path("/sys/bus/i2c/devices")


def own_bus_present(sys_i2c: Path = SYS_I2C) -> bool:
    """True when bus OWN_BUS is the software (i2c-gpio) bus. The number alone is not enough: another adapter could have it."""
    try:
        compatible = (sys_i2c / f"i2c-{OWN_BUS}" / "of_node" / "compatible").read_bytes()
    except OSError:
        return False
    return b"i2c-gpio" in compatible


def open_i2c(sys_i2c: Path = SYS_I2C):
    """The reader's bus: its own when there is one, else the Pi's usual one on pins 3 and 5."""
    if own_bus_present(sys_i2c):
        from adafruit_extended_bus import ExtendedI2C  # type: ignore[import-not-found]

        print(f"NFC reader: using its own I2C bus {OWN_BUS} (GPIO22 and GPIO27)")
        return ExtendedI2C(OWN_BUS)
    import board  # type: ignore[import-not-found]
    import busio  # type: ignore[import-not-found]

    return busio.I2C(board.SCL, board.SDA)


class UidSource(Protocol):
    def read_uid(self, timeout: float) -> bytes | None: ...

    def close(self) -> None: ...


class Pn532I2cSource:
    """PN532 NFC reader on the Pi's I2C bus (address 0x24), via adafruit-circuitpython-pn532."""

    def __init__(self) -> None:
        from adafruit_pn532.i2c import PN532_I2C  # type: ignore[import-not-found]

        self._i2c = open_i2c()
        self._pn532 = PN532_I2C(self._i2c, debug=False)
        self._pn532.SAM_configuration()

    def read_uid(self, timeout: float) -> bytes | None:
        uid = self._pn532.read_passive_target(timeout=timeout)
        return bytes(uid) if uid else None

    def close(self) -> None:
        # Switch the radio field off and put the chip to sleep so it does not drain the battery
        # while the player is powered down.
        try:
            self._pn532.power_down()
        except Exception as error:
            print(f"NFC reader could not be put to sleep: {error}")
        try:
            self._i2c.deinit()
        except Exception:
            pass


class AutoPollUnavailable(RuntimeError):
    """The chip did not accept the InAutoPoll command, so the classic way is used instead."""


def parse_auto_poll_uid(answer) -> bytes | None:
    """The card's UID from an InAutoPoll answer: NbTg, then per target its type, its length and the data (Tg, SENS_RES (2 bytes),
    SEL_RES, NFCID length, NFCID). None when there is no target or the answer is too short to hold one."""
    if not answer or len(answer) < 3 or answer[0] < 1:
        return None
    data = bytes(answer[3 : 3 + answer[2]])
    if len(data) < 5 or data[4] == 0 or len(data) < 5 + data[4]:
        return None
    return data[5 : 5 + data[4]]


class Pn532AutoPollSource:
    """PN532 NFC reader on the Pi's I2C bus that polls by itself, so its radio is on only for a moment each period.

    read_uid() never waits: it reads the chip's status byte once and, if the chip has an answer, collects it. NfcReader rests
    `rest_seconds` between calls. A card that was found leaves the radio on, so the radio is switched off and the poll started again
    straight away (a card left on the reader is found again and again; NfcReader reports it once).
    """

    def __init__(self, pn532=None, i2c=None, clock: Callable[[], float] = time.monotonic) -> None:
        if pn532 is None:
            from adafruit_pn532.i2c import PN532_I2C  # type: ignore[import-not-found]

            i2c = open_i2c()
            pn532 = PN532_I2C(i2c, debug=False)
            pn532.SAM_configuration()
        self._pn532 = pn532
        self._i2c = i2c
        self.clock = clock
        self.idle = False
        self.rest_seconds = ACTIVE_CHECK_SECONDS
        self._period = ACTIVE_PERIOD
        self._status_errors = 0
        self._polling_since = 0.0
        self._restart = False
        self._start_polling()

    def set_idle(self, idle: bool) -> None:
        if idle == self.idle:
            return
        self.idle = idle
        self.rest_seconds = IDLE_CHECK_SECONDS if idle else ACTIVE_CHECK_SECONDS
        self._period = IDLE_PERIOD if idle else ACTIVE_PERIOD
        self._restart = True

    def _radio_off(self) -> None:
        # RFConfiguration item 1, field off. As a command it also ends whatever the chip was doing.
        self._pn532.call_function(RF_CONFIGURATION, params=[0x01, 0x00], timeout=0.5)

    def _start_polling(self) -> None:
        self._radio_off()
        if not self._pn532.send_command(IN_AUTO_POLL, params=[AUTO_POLL_FOR_EVER, self._period, AUTO_POLL_ISO14443A], timeout=0.5):
            raise AutoPollUnavailable("the NFC reader did not accept the poll command")
        self._polling_since = self.clock()
        self._restart = False

    def _answer_waiting(self) -> bool:
        status = bytearray(1)
        try:
            with self._pn532._i2c as bus:
                bus.readinto(status)
        except OSError as error:
            self._status_errors += 1
            if self._status_errors >= MAX_STATUS_ERRORS:
                raise OSError(f"the NFC reader has not answered {MAX_STATUS_ERRORS} times in a row: {error}") from error
            return False
        self._status_errors = 0
        return status == b"\x01"

    def read_uid(self, timeout: float) -> bytes | None:
        if self._restart or self.clock() - self._polling_since >= RESTART_SECONDS:
            self._start_polling()
            return None
        if not self._answer_waiting():
            return None
        answer = self._pn532.process_response(IN_AUTO_POLL, response_length=40, timeout=0.5)
        uid = parse_auto_poll_uid(answer)
        self._start_polling()
        return uid

    def close(self) -> None:
        # Switch the radio field off and put the chip to sleep so it does not drain the battery
        # while the player is powered down.
        try:
            self._radio_off()
        except Exception as error:
            print(f"NFC reader could not switch its radio off: {error}")
        try:
            self._pn532.power_down()
        except Exception as error:
            print(f"NFC reader could not be put to sleep: {error}")
        try:
            if self._i2c is not None:
                self._i2c.deinit()
        except Exception:
            pass


def default_source() -> UidSource:
    """The low-power reader, or the classic one when PLAYBOX_NFC_POLL=classic or the chip will not do InAutoPoll."""
    if os.environ.get("PLAYBOX_NFC_POLL", "").strip().lower() != "classic":
        try:
            source = Pn532AutoPollSource()
            print("NFC reader: the chip polls by itself (low power)")
            return source
        except AutoPollUnavailable as error:
            print(f"{error}; using the classic polling")
    return Pn532I2cSource()


class NfcReader:
    """Polls a UID source on a thread and queues each newly presented card's UID.

    A card left on the reader is reported once; it must be removed (or
    REPEAT_SUPPRESS_SECONDS pass without it being seen) before it fires again.
    """

    def __init__(
        self,
        uids: queue.SimpleQueue[str],
        source_factory: Callable[[], UidSource] = default_source,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.uids = uids
        self.source_factory = source_factory
        self.clock = clock
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="nfc-reader", daemon=True)
        self._last_uid = ""
        self._last_seen = 0.0
        self._last_activity = clock()

    def note_activity(self) -> None:
        """Someone is using the player: poll at the quicker rate until IDLE_AFTER_SECONDS pass without anything."""
        self._last_activity = self.clock()

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def handle_uid(self, raw: bytes | None) -> None:
        now = self.clock()
        uid = normalize_uid(raw.hex()) if raw else ""
        if not uid:
            if now - self._last_seen > REPEAT_SUPPRESS_SECONDS:
                self._last_uid = ""
            return
        is_repeat = uid == self._last_uid and now - self._last_seen <= REPEAT_SUPPRESS_SECONDS
        self._last_uid = uid
        self._last_seen = now
        if is_repeat:
            return
        self._last_activity = now
        try:
            record_scan(uid)
        except OSError as error:
            print(f"NFC scan could not be recorded: {error}")
        self.uids.put(uid)

    def _run(self) -> None:
        source: UidSource | None = None
        while not self._stop.is_set():
            try:
                if source is None:
                    source = self.source_factory()
                    print("NFC reader started")
                set_idle = getattr(source, "set_idle", None)
                if set_idle is not None:
                    set_idle(self.clock() - self._last_activity >= IDLE_AFTER_SECONDS)
                self.handle_uid(source.read_uid(timeout=POLL_TIMEOUT_SECONDS))
            except Exception as error:
                print(f"NFC reader error: {error}")
                if source is not None:
                    source.close()
                    source = None
                self._stop.wait(5.0)
            else:
                self._stop.wait(getattr(source, "rest_seconds", POLL_PAUSE_SECONDS))
        if source is not None:
            source.close()
