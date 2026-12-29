from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import nfc_reader


class OwnBusTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.sys_i2c = Path(temporary.name)

    def make_bus(self, number: int, compatible: bytes) -> None:
        node = self.sys_i2c / f"i2c-{number}" / "of_node"
        node.mkdir(parents=True)
        (node / "compatible").write_bytes(compatible)

    def test_no_bus(self) -> None:
        self.assertFalse(nfc_reader.own_bus_present(self.sys_i2c))

    def test_software_bus_is_found(self) -> None:
        self.make_bus(nfc_reader.OWN_BUS, b"i2c-gpio\0")
        self.assertTrue(nfc_reader.own_bus_present(self.sys_i2c))

    def test_another_adapter_with_the_number_is_not_used(self) -> None:
        self.make_bus(nfc_reader.OWN_BUS, b"brcm,bcm2835-i2c\0")
        self.assertFalse(nfc_reader.own_bus_present(self.sys_i2c))

    def test_open_uses_the_software_bus(self) -> None:
        self.make_bus(nfc_reader.OWN_BUS, b"i2c-gpio\0")
        fake = types.ModuleType("adafruit_extended_bus")
        fake.ExtendedI2C = lambda number: ("bus", number)
        with patch.dict(sys.modules, {"adafruit_extended_bus": fake}):
            self.assertEqual(nfc_reader.open_i2c(self.sys_i2c), ("bus", 3))

    def test_open_uses_the_usual_bus_otherwise(self) -> None:
        board = types.ModuleType("board")
        board.SCL, board.SDA = "scl", "sda"
        busio = types.ModuleType("busio")
        busio.I2C = lambda scl, sda: ("usual", scl, sda)
        with patch.dict(sys.modules, {"board": board, "busio": busio}):
            self.assertEqual(nfc_reader.open_i2c(self.sys_i2c), ("usual", "scl", "sda"))


if __name__ == "__main__":
    unittest.main()
