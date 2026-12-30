# Witty Pi 4 L3V7 wiring (beside the Pi, not stacked)

**Untested.** Nothing here has been run on hardware, and mounting the board away from the header is not a setup its maker describes. It is based on the [Witty Pi 4 L3V7 manual](https://www.uugear.com/doc/WittyPi4L3V7_UserManual.pdf), its product photos and its software source. It replaces the PowerBoost 1000C, the low-battery diode and the latching button.

![Wiring diagram](assets/witty-pi-wiring.svg)

## Parts

- Witty Pi 4 L3V7 (Adafruit 5705)
- 8 male-to-female jumper leads (no splices), under 10 cm if the case allows; 22 to 24 AWG for 5 V and ground
- a momentary (not latching) push button; a 12 mm one fits the existing top hole
- the 2500 mAh cell and the rear USB-C board you already have

## Before wiring

1. On the setup page's Battery card, change **Low-battery signal pin** to **Witty Pi 4 L3V7 power board**. GPIO17 becomes the Witty Pi's "Pi is up" signal. The player leaves that pin alone until it has found the board.
2. Do not use the installer's `--real-off` option.
3. Give the card reader its own I2C bus (below), so it does not share pins 3 and 5 with the Witty Pi.
4. Unplug the battery and USB power. Remove the PowerBoost, the diode lead and the latching button's wires.

## Move the card reader

This works with or without the Witty Pi, so you can do and test it first. From this folder on the Mac:

```bash
PLAYBOX_INSTALL_FLAGS="--with-tv --nfc-own-bus" bash scripts/push-to-pi.sh --install
```

It runs the whole installer (several minutes) and restarts the Pi. It adds a software I2C bus to `config.txt` and installs `adafruit-extended-bus`. The reader will not answer until its two wires have moved: shut the Pi down, take the power off, then move

| Card reader wire | from header pin | to header pin |
| --- | ---: | ---: |
| SDA | 3 | **15** (GPIO22) |
| SCL | 5 | **13** (GPIO27) |

Power and ground stay on the rails. Start the Pi and hold a card to the reader. If it is not read, the reader board may need pull-up resistors (4.7 k from each data wire to 3.3 V). To go back, delete the `dtoverlay=i2c-gpio` and `gpio=22,27` lines from `/boot/firmware/config.txt`, restart, and move the wires back. While the reader is there, do not use GPIO22 or GPIO27 for the Battery card's low-battery signal.

## Connections

Every lead between the boards joins the same pin number on both.

| Witty Pi socket pin | Pi header pin | Carries | Note |
| ---: | ---: | --- | --- |
| 2 | 2 | 5 V | your present power lead's Pi end does not move |
| 9 | 9 | ground | your present power ground does not move |
| 14 | 14 | ground | second ground |
| 3 | 3 | I2C data | the Witty Pi's alone |
| 5 | 5 | I2C clock | the Witty Pi's alone |
| 7 | 7 | button signal (GPIO4) | |
| 11 | 11 | "Pi is up" (GPIO17) | the old low-battery wire's pin |
| 8 | 8 | "Pi has shut down" (GPIO14, high while the Pi is up) | |

The amp stays on pins 4 and 39, and the card reader is on pins 15 and 13. The knobs, display and rails do not change. Socket pins 29 and 31 (the board's charging status) stay empty, so the Select knob stays where it is.

| Other wire | To |
| --- | --- |
| USB-C board `VBUS` | Witty Pi `5V` pad (P2, on the back), soldered |
| USB-C board `GND` | Witty Pi `GND` pad (P2), soldered |
| Battery plug | the board's PH2.0 socket, red to `+` as marked on the board |
| Button, one side | `SWITCH` pad (P3), soldered |
| Button, other side | `GND` pad (P3), soldered |

Use only one USB-C input: your rear jack, not the board's own socket at the same time. Never power the Pi through its micro-USB port.

## Find pin 1 first

Pin 1 of the socket should be at the button end, in the row away from the board's edge. That comes from the photos and how the board mounts on a Zero, not from a marking I could confirm. With no battery, no USB and nothing connected, check continuity with a meter:

| P3 pad | should connect to socket pin |
| --- | --- |
| `VOUT` | 2 and 4 |
| `SWITCH` | 7 |
| `CATHODE` | 6 and 9 |

If it does not match, stop. A reversed socket puts 5 V on the wrong Pi pins and can destroy the Pi.

## Software and first test

The player works the board itself. **Do not install UUGear's own software** (`install.sh`, the `wittypi` service): it does the same job, and the two would get in each other's way. It would also move Bluetooth to the Pi's weaker serial port and run a second installer straight from their server.

1. Set the Pi up. From this folder on the Mac, before or after the wiring:

   ```bash
   PLAYBOX_INSTALL_FLAGS="--with-tv --witty-pi" bash scripts/push-to-pi.sh --install
   ```

   This does what `--nfc-own-bus` does (so the card reader's wires must be on pins 15 and 13) and adds `gpio=14=op,dh` to `config.txt`. The board cuts the power when pin 8 goes low. That line keeps it high while the Pi is up, and a halted Pi lets it fall. The serial port stays off, and the installer warns if it is on.
2. Connect the battery with the Pi **not** yet connected. Press the button and measure about 5 V between socket pins 2 and 6. Turn it off by holding the button for about 10 seconds, then unplug the battery.
3. Connect the leads, plug in the battery, press the button.
4. On the setup page (System tab, Battery card) choose **Witty Pi 4 L3V7 power board** and save. The player then sets the board up; there is nothing to set on the board.
5. See what the board says: `sudo -u playbox python3 -m playbox.witty_pi`, run in `/home/playbox/playbox`. It should show the battery's voltage, and `power cut delay: 250`.
6. Correct the voltage, which can be 5% off (0.2 V, or a third of the battery's range in the middle). With the charger unplugged, measure the battery with a meter and run the same command with the reading, for example `--meter 3.92`.
7. After the player has been on for a minute, power it off by holding the Volume knob for 5 seconds. About 25 seconds after the Pi has halted, the board should cut the power (its white light starts blinking every few seconds).
8. Press the button to start, wait a minute, then press it again: `Shutting down` should appear at once, and the power should go 25 seconds after the press.
9. Restart the Pi (`sudo reboot`). It must come back by itself, and a power-off a minute later must cut the power again.
10. Plug the charger in while the player is off: it should stay off. While it is on, the battery picture should turn into one with a bolt.
11. Check the knobs, the card reader and the display.

If step 7 never cuts the power, pin 8 may not fall when the Pi halts. Measure it: about 3.3 V while the player is on and 0 V once it has halted.

## How it behaves

- **Button.** Off: a press starts the player. On: a press shuts it down cleanly. A press also starts a timer in the board that cuts the power whether the Pi has finished or not. The board comes set to 5 or 7 seconds, which is too short for the player, so the player sets 25, the longest its maker allows. Holding the button for about 10 seconds forces the power off if the player has frozen.
- **Just after a start.** The player tells the board that it is up once Linux has been running for 30 seconds. A power-off asked for before that shows `Shutting down` and waits until then; otherwise the board would never notice the Pi had halted, and would go on feeding it.
- **Level.** The board only measures the battery's voltage, in steps of 0.06 V, so the level is rough and the setup page calls it "about". Between 10% and 50% it can easily be 20 points out. A fuel gauge ([battery.md](battery.md)) is much better if the level matters to you.
- **Plugged in.** The board says that the charger is connected, but cannot see the battery meanwhile, and without its pins 29 and 31 the player cannot tell charging from full.
- **Low battery.** The player warns and shuts down at the levels on the Battery card. If the player has stopped working, the board's own limit of 3.1 V still ends it.
- **Settings the player keeps on the board:** power cut delay 25 s, low-voltage limit 3.1 V, and no start when the charger is plugged in (the maker has that on).

These come from the board's manual and from reading its firmware (revision 8) and scripts on 27 December 2026. The player has been tested against a stand-in that follows the firmware's rules, not against a real board.
