"""A Witty Pi 4 L3V7 that behaves as its firmware (revision 8, WittyPi4.ino) says, on a clock the test moves.

Only what the player meets is here: the registers, SYS_UP, TXD, the button, the light and the power cut.
"""
from __future__ import annotations

LIGHT_SECONDS = 3.0


class FakeWitty:
    def __init__(self, now=lambda: 0.0, firmware_id: int = 0x37) -> None:
        self.now = now
        self.registers = {n: 0 for n in range(50)}
        self.registers.update({0: firmware_id, 7: 2, 11: 3, 12: 8, 18: 4, 19: 31, 20: 100, 21: 70, 22: 255, 24: 20, 25: 20})
        self.battery_volts = 3.9
        self.writes: list[tuple[int, int]] = []
        self.failures = 0  # that many bus transfers fail
        self.closed = 0
        self.power = True
        self.power_cut_at: float | None = None
        self.txd = True
        self.system_up = False
        self.on_button = lambda: None  # the wire to the Pi's GPIO4
        self._turning_off = self._from_txd = False
        self._deadline: float | None = None
        self._light_until = 0.0

    # -- what the Pi sees on the I2C bus
    def read_byte_data(self, address: int, register: int) -> int:
        self._transfer(address)
        if register == 1:
            hundredths = round((5.0 if self.registers[7] == 0 else self.battery_volts) * 100)
            self.registers[1], self.registers[2] = divmod(hundredths, 100)
        return self.registers[register]

    def write_byte_data(self, address: int, register: int, value: int) -> None:
        self._transfer(address)
        self.writes.append((register, value))
        if register >= 16:
            self.registers[register] = value

    def _transfer(self, address: int) -> None:
        if self.failures > 0:
            self.failures -= 1
            raise OSError(121, "Remote I/O error")
        if address != 0x08:
            raise OSError(121, "Remote I/O error")

    def close(self) -> None:
        self.closed += 1

    # -- the pins
    def sys_up(self) -> None:
        self.tick()
        if self.power and not self._turning_off and self.now() >= self._light_until:
            self.system_up = True

    def set_txd(self, high: bool) -> None:
        self.tick()
        if self.txd and not high and self.system_up:
            self.system_up = False
            self._start_countdown(from_txd=True)
        self.txd = high

    def press(self, reason: int = 3) -> None:
        self.tick()
        self.registers[11] = reason
        self._light_until = self.now() + LIGHT_SECONDS
        if self.system_up:
            self.system_up = False
            self._start_countdown(from_txd=False)
        self.on_button()

    def _start_countdown(self, from_txd: bool) -> None:
        self._turning_off, self._from_txd = True, from_txd
        self._deadline = self.now() + self.registers[21] / 10

    def tick(self) -> None:
        if self._deadline is None or self.now() < self._deadline:
            return
        if self._from_txd and self.txd:
            self.registers[11] = 11  # a restart
        else:
            self.power, self.power_cut_at = False, self._deadline
        self._deadline = None
        self._turning_off = self._from_txd = False
