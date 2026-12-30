# Raspberry Pi Zero 2 W Install Guide

This guide walks through building a fresh playBOX for Audiobookshelf on a Raspberry Pi Zero 2 W or Zero 2 WH.

It assumes you already have an Audiobookshelf server running somewhere on your network or reachable by URL. The player stores an Audiobookshelf user token, so create a dedicated Audiobookshelf user for the player instead of using an admin account.

The software setup is handled by the installer. This guide covers the parts a new builder still needs: buying parts, flashing Raspberry Pi OS Lite, wiring the hardware, running the installer, opening the setup page, and troubleshooting.

## What To Buy

- Raspberry Pi Zero 2 WH, or a Raspberry Pi Zero 2 W plus a soldered 40-pin header.
- 16 GB or larger microSD card. Raspberry Pi OS Lite fits on less, but 16 GB or 32 GB gives you room for updates and logs.
- Good regulated 5 V power supply. Raspberry Pi recommends 2 A capacity for the Zero 2 W; 2.5 A provides additional source-side headroom for the display and speaker amp. See the USB-C power note below because the specified Adafruit 5993 breakout is the limiting component.
- Waveshare 2.13 inch e-Paper HAT (V4), the 250 x 122 black-and-white one. Use the HAT's own 8-pin connector, not its 40-pin socket (see "E-paper display" below).
- An 8-pin cable with a plug that fits the HAT's white connector at one end and female jumper ends at the other, no longer than 20 cm. Waveshare's own product page lists a "PH2.0 20 cm 8 pin" cable in the box with the HAT, so check your pack before buying another. If you do need another, ask for an 8-pin PH2.0 (2.0 mm pitch) cable with female Dupont ends, the same as Waveshare's. The connector's pins are 2.0 mm apart in Waveshare's photo of the board, and the case model assumes that; measure the distance between two neighbouring pins on your HAT before ordering any other kind.
- Two KY-040 rotary encoder modules.
- MAX98357A I2S mono amplifier breakout.
- 4 ohm speaker.
- For the battery build, which the v7 case is made for: the PowerBoost 1000C charger, a 2500 mAh LiPo, one small diode and an on/off button (a DMWD 12 mm latching push button); see [battery.md](battery.md) and "Power Switch" below.
- Optional, for NFC cards: a PN532 NFC reader and NTAG cards or stickers (see [NFC cards](nfc-cards.md)).
- Optional, for troubleshooting: a micro-USB OTG adapter (a micro-USB plug with a USB-A socket, for a keyboard) and a mini-HDMI to HDMI cable (for a monitor or TV). Both plug into the Pi through two openings in the top of the case; see "Plug A Monitor And Keyboard Into The Pi" below.
- Cross-connect wires or soldered wiring, plus an enclosure. The build uses [Amazon ASIN B01EV70C78](https://www.amazon.com/dp/B01EV70C78?th=1) for component wiring.

For links to the recommended parts, see the [hardware links](hardware-links.md).

The Pi Zero 2 W Wi-Fi radio is 2.4 GHz only. Use a 2.4 GHz network during setup.

## Flash Raspberry Pi OS

1. Install Raspberry Pi Imager on your computer.
2. Insert the microSD card.
3. In Imager, choose the Pi model, then **Choose OS**. Select **Raspberry Pi OS Lite (32-bit)** of the **Bookworm** release. The newest release is Debian 13 "Trixie" and Imager offers it first, so look under **Raspberry Pi OS (other)** for the entries marked **Legacy** (they are Bookworm). Bookworm matters because RetroPie, which supplies the game emulators for [TV mode](tv-mode.md), only has ready-made downloads for it; everything else in this guide works on either. 32-bit is recommended because the Zero 2 W has only 512 MB of memory and 32-bit leaves about 30 MB more of it free than 64-bit does; 64-bit also works; if the player stalls or runs out of memory on it (`dmesg | grep -i -E "oom|out of memory"` shows kills, or `free -h` shows swap in heavy use during a game), flash a second card with 32-bit and run the installer again, because a card cannot be copied between the two. After the first boot, `cat /etc/os-release` should show `VERSION_CODENAME=bookworm`.
4. Open OS customisation before writing the card.
5. Set the hostname to `playbox`.
6. Set the username to `playbox`.
7. Set a password you will remember.
8. Configure your 2.4 GHz Wi-Fi network and country.
9. Enable SSH.
10. Write the card, insert it into the Pi, and power the Pi.

Wait a few minutes for the first boot. Then connect from your computer:

```bash
ssh playbox@playbox.local
```

If `.local` does not resolve on your network, find the Pi's IP address from your router and use:

```bash
ssh playbox@192.168.1.42
```

## Run The Installer

The installer installs from a copy of this project on the Pi. Connect to the Pi and download one:

```bash
ssh playbox@playbox.local
mkdir -p ~/playbox-src
curl -L https://github.com/nbv4tcdp87-droid/playBOX/archive/refs/heads/main.tar.gz | tar xz -C ~/playbox-src --strip-components=1
```

Then install from that folder:

```bash
bash ~/playbox-src/scripts/install-raspberry-pi.sh --source-dir ~/playbox-src --with-tv
```

`--source-dir` copies the code into `/home/playbox/playbox`; leave out `--with-tv` if you do not want games and video (see [TV mode](tv-mode.md)). Add `--real-off` only if the soft-latch power switch from [battery.md](battery.md#a-real-power-off-optional) is wired and tested: it makes a power-off pulse GPIO27 so the switch can cut the power. The installer stops straight away, before changing anything, if it is given neither `--source-dir` nor `--repo-url` (a Git repository to clone). To update later, download it again and run the same command, or from a copy of the project on your computer run `bash scripts/push-to-pi.sh --install` (it copies the code and runs the installer for you; `bash scripts/push-to-pi.sh` alone is the quick way to send small code changes). The case files (`hardware/`) are not copied to the Pi.

The installer handles the software setup:

- installs required system packages
- creates or updates the `playbox` service user
- copies the project into `/home/playbox/playbox`
- enables SPI for the display
- configures the MAX98357A I2S audio overlay
- installs the ALSA mixer config
- keeps the system log across restarts (see "If the Pi freezes" below)
- turns off ModemManager and triggerhappy, which a playBOX never uses
- installs and enables the setup page service
- installs and enables the display service
- installs the port 80 setup-page proxy
- installs the captive portal DNS helper
- installs the Bluetooth unblock helper
- installs and enables the BlueALSA Bluetooth audio backend
- creates the folders for games and videos (`~/playbox-games` and `~/playbox-videos`)

### If the Pi freezes

Raspberry Pi OS keeps its system log in memory, so a freeze that ends with unplugging the Pi used to leave nothing to read. The installer now keeps a small log on the card (at most 50 MB, written out every 15 seconds, never when less than 1 GB is free; it is the file `/etc/systemd/journald.conf.d/90-playbox-persistent.conf`). After a freeze and a restart, read what the Pi logged before it went quiet:

```bash
journalctl --list-boots              # one line per start; the one before the last is the one that froze
sudo journalctl -b -1 -p warning     # its warnings and errors
sudo journalctl -b -1 -k | tail -50  # its kernel messages (memory, the card, Wi-Fi, power) just before the end
```

The last seconds before a hard freeze may be missing, because the log is written out every 15 seconds. The Pi has no clock of its own, so the times in the first minute after a start can be wrong until it reaches the network.

### If the screen stops answering

The display service watches itself. A small watcher thread notices when its main loop has not run for 10 seconds and writes a line such as `The display loop has not run for 10 s (stall number 1); what every thread is doing:` to `~/playbox-display.log`, followed by the stack of every thread, which names the call the loop is stuck in. It repeats that every minute while the stall lasts and writes `The display loop is running again after about 25 s.` when the loop recovers. A shutdown leaves lines too: `Shutdown started (web): ...` and `Asked systemd to power off (web)` in the display log, and in the setup page's log (`journalctl -u playbox-setup`) either `System shutdown starting (the player had asked for it)` or `... the player did NOT ask for it within 12 s, so this fallback timer does it`, which means the display loop was stuck and the stall report above explains why. To take a dump by hand while the screen is frozen, from another computer:

```bash
ssh -t playbox@playbox.local 'sudo systemctl kill -s USR1 --kill-who=main playbox-display.service; sleep 2; sudo tail -n 70 /home/playbox/playbox-display.log | tr -c "[:print:]\n" "?"'
```

(Use `systemctl kill`, not `pkill -f`: the pattern would also match the shell that runs the command.)

### If a knob stops responding

The knobs and their buttons are read through the kernel's GPIO device (`/dev/gpiochip0`; see `playbox/gpio_edges.py`), which lets the CPU rest while nobody touches them. If a knob or button does not respond after an update, look for `Knob on GPIO5/6/13: kernel edge watcher (no polling)` (Select) and `Knob on GPIO12/16/26: ...` (Volume) in `~/playbox-display.log`. A line saying `using gpiozero` means the kernel device could not be used and the old way is running instead (it works, but it keeps the CPU busy about 1,800 times a second). To go back to the old way on purpose, add `Environment=PLAYBOX_KNOB_BACKEND=gpiozero` to the `[Service]` part of `/etc/systemd/system/playbox-display.service`, then run `sudo systemctl daemon-reload && sudo systemctl restart playbox-display`.

### A player installed under the old name

This project was called Chapter Player until 9 December 2026, and a Pi installed back then has everything under the old names: the `chapter` user, the `audiobookshelf-player-*` services, the `abs-kids-player` settings and the `~/chapter-media`, `~/chapter-games` and `~/chapter-videos` folders. Running the installer on such a Pi moves it over instead of starting again:

- the old services are stopped, disabled and removed, and the old sudo rule, port 80 forwarder, power-off helper and captive portal file with them
- the `chapter` user is renamed to `playbox`, and its home folder (`/home/chapter`) becomes `/home/playbox`, with everything inside it
- the settings, NFC cards and listening progress move to `~/.config/playbox` and `~/.local/state/playbox`, and the media, games and videos folders become `~/playbox-media`, `~/playbox-games` and `~/playbox-videos` (the Audiobookshelf login, the cards and the files all survive)
- the old code folder (`~/audiobookshelf-player`) is removed and the new one is copied in; the old `Chapter-Setup` Wi-Fi profile is deleted, and the setup hotspot is now called `playBOX-Setup`

Run the installer from a different account than `chapter` (the one you used to set up the Pi, for example), because a user cannot be renamed while it is logged in. If a user called `playbox` already exists next to `chapter`, nothing is renamed and the installer says so. If the rename fails because something is still running as `chapter`, restart the Pi and run the installer again (it is safe to repeat). The same install can be run from the project folder with `bash scripts/push-to-pi.sh --install`.

When it finishes, it will tell you to reboot. If you have not wired the hardware yet, shut the Pi down instead:

```bash
sudo shutdown -h now
```

If the hardware is already wired, reboot:

```bash
sudo reboot
```

To also play games and videos on a TV (see [TV mode](tv-mode.md)), run the installer with `--with-tv`. It adds the video player (mpv), game controller support, and RetroArch with the NES, SNES and arcade emulators from RetroPie's ready-made binaries. Run it again with that option at any time to add TV mode later. It needs Raspberry Pi OS Bookworm for the RetroPie binaries and takes a few minutes.

```bash
bash playbox-src/scripts/install-raspberry-pi.sh --source-dir ~/playbox-src --with-tv
```

## Wire The Hardware

Build the case alongside the wiring: the [case building guide](case-build-guide.md) gives the order the parts go in and where each heat-set insert goes.

Power the Pi off before wiring. Disconnect power, then wire the parts.

All `GPIO` numbers below use Raspberry Pi BCM numbering. The separate `Physical Pin` column identifies the numbered position on the 40-pin header. Do not confuse the two numbering systems.

The whole build on one page (the battery build in the v7 case; the notes on it say what changes without the battery). The tables below are the reference, and the diagram is drawn from them:

![Wiring diagram: every part's pins to the Pi's 40-pin header, the 3.3 V and ground rails, and the power path from the USB-C port through the PowerBoost](assets/wiring-diagram.svg)

### Which way round the header is

The same 40 pins are drawn three different ways in this guide, and the picture of the Pi on the bench is the easiest one to start from. **In every view, pin 1 (the square pad) is the end of the header nearest the microSD card, and pin 2 is the pin beside it, toward the board's edge.** Odd pins (1, 3, 5 ...) are the row nearer the middle of the board, even pins (2, 4, 6 ...) are the row at the edge, and the numbers count up away from pin 1.

| View | Where the microSD slot is | Where the header is | Pin 1 | Odd pins / even pins |
| --- | --- | --- | --- | --- |
| **On the bench** (Pi flat, its three ports on the edge nearest you; the picture below) | at the **left** end | along the **top** edge | at the **left** end of the header, on the lower row | lower row / upper row (the one at the edge) |
| **The wiring diagram** above (header standing on end) | at the **top** | down the middle of the diagram | at the **top** of the **left** column | left column / right column |
| **In the case** (the Pi turned half a turn, USB and HDMI ports facing the top of the case, seen from the front with the cover off) | at the **right** end | along the **lower** edge, pins toward you | at the **right** end of the header's **upper** row; pin 2 is directly below it; pins 39 and 40 are at the left end | upper row / lower row |

The diagram is the bench view turned a quarter turn clockwise, and the case is the bench view turned half a turn. The Pi's own silkscreen also marks pin 1. See the [case notes](../hardware/case/DESIGN-NOTES.md#back-case-the-pi-and-its-openings) for the case view.

![The Pi on the bench: microSD slot at the left, header along the top edge, every pin labelled: the pins this build uses in colour, the unused ones in grey](assets/pi-header-bench-view.svg)

#### The pins this build does not use

Sixteen of the 40 pins have no wire in this build. The picture and the wiring diagram label them in grey. Check a pin before you give it a job of your own:

| Pin | GPIO | What it is | Can you use it? |
| ---: | --- | --- | --- |
| 7 | GPIO4 | plain GPIO | Yes, free. It is one of the four pins the Battery card offers for the low-battery wire (7, 11, 13, 15). |
| 13 | GPIO27 | plain GPIO | Yes, free (also offered for the low-battery wire). The optional [real power-off](battery.md#a-real-power-off-optional) uses it for the power switch's `OFF` wire; then keep the low-battery wire on pin 11 (or 7 or 15). |
| 15 | GPIO22 | plain GPIO | Yes, free (also offered for the low-battery wire). |
| 8 | GPIO14 | serial TX | Yes, if you are not using the Pi's serial console. |
| 10 | GPIO15 | serial RX | Yes, if you are not using the Pi's serial console. |
| 21 | GPIO9 | SPI MISO | SPI is on for the display, which only sends data, so this pin is idle. Use it only for another SPI device on the same bus. |
| 26 | GPIO7 | SPI CE1 | The second chip-select of that SPI bus: use it for a second SPI device, not as a plain output. |
| 38 | GPIO20 | I2S data in | It belongs to the I2S audio group. The amp only plays sound and does not need it, but check `pinctrl get 20` on the Pi before you use it. |
| 27, 28 | GPIO0, GPIO1 | HAT ID | Leave alone: the Pi reads these at start-up to look for a HAT's identification chip. |
| 17 | 3.3 V | the Pi's second 3.3 V pin | Yes, spare. The build leaves it free (the 3.3 V rail is fed from pin 1 alone). |
| 14, 20, 25, 30, 34 | GND | ground | Yes, spare grounds (the amp may also use 20, 25, 30 or 34 instead of 39). |

Pins 3 and 5 (GPIO2 and GPIO3) are the I2C bus: the NFC reader uses them, and any other I2C part (a fuel gauge, for example) can share the same two pins. Never use a pin that has a part's wire on it, and never connect a 5 V signal to any GPIO.

**Bench tests without the rails.** The Pi has only two 3.3 V pins, 1 and 17, so two parts can each take one straight from the header, with no splicing: the plugs on the display's cable and the knobs' jumper wires fit the pins as they are. Give each part its own ground pin (6, 14, 20, 25, 30 or 34). A third and fourth 3.3 V part needs the rail, or a solderless breadboard standing in for it. Never power a KY-040 from 5 V: its signal wires would then reach the Pi's pins at 5 V.

### Shared 3.3 V and ground rails

The Pi has only two 3.3 V pins (1 and 17) and four parts need 3.3 V (the display, both knobs and the NFC reader), so they share one rail. Make one small rail for 3.3 V and one for ground, each either a 5-way screw-terminal block or a soldered joint covered with heat-shrink tubing (thin jumper wire is too fine for most lever nuts). Each rail has one wire to the Pi and one wire to each part:

| Rail | Pi pin | Parts on the rail |
| --- | ---: | --- |
| 3.3 V rail | 1 | e-paper `VCC`, both KY-040 `+`, PN532 `3.3V` |
| Ground rail | 6 | e-paper `GND`, both KY-040 `GND`, PN532 `GND` |

The amp and the power feed stay off the rails. The amp has its own pins (4 and 39) because it draws more current, and power comes in on pins 2 and 9 (see "USB-C Power Port"). Pin 17 stays free.

### E-paper display

The display is the Waveshare 2.13 inch e-Paper HAT (V4), 250 x 122 pixels, black and white. It is a HAT made to plug onto the top of a Raspberry Pi, but here it sits in the front cover while the Pi is in the back case, so the player talks to it through the HAT's own **8-pin connector** (the small white socket on the back, in the middle of one long edge) and leaves its 40-pin socket empty. The three control pins are chosen in the software and are not the ones Waveshare's own examples use, so wire them as in the table below, not as in Waveshare's table. Power the Pi off first, and connect `VCC` to the 3.3 V rail, which is how Waveshare wires the HAT to a Pi (its page says the board also takes 5 V, but the Pi's pins are 3.3 V logic).

| HAT connector pin | Raspberry Pi Signal | Physical Pin |
| --- | --- | ---: |
| `VCC` | 3.3 V rail | rail |
| `GND` | GND rail | rail |
| `DIN` | GPIO10 / MOSI | 19 |
| `CLK` | GPIO11 / SCLK | 23 |
| `CS` | GPIO8 / CE0 | 24 |
| `DC` | GPIO24 | 18 |
| `RST` | GPIO25 | 22 |
| `BUSY` | GPIO23 | 16 |

`BUSY` is the wire the panel uses to say that it has finished drawing, and the player waits for it. If `BUSY` is loose or not connected, the refresh fails after 15 seconds with an error in the log that names GPIO23, and the player tries again every few seconds; it does not send pictures to a panel that has not said it is ready.

As shipped, the HAT is already set up for the 4-wire SPI that the player uses, so there is nothing to change on it. Keep the cable at 20 cm or shorter, which is the longest Waveshare advises for the SPI wires (and the length of the cable in its box). The cable's `VCC` and `GND` wires go to the two rails, so cut the plugs off those two wires and strip them (or solder them to the rails); the other six keep their plugs.

### Select Knob (KY-040)

Power the KY-040 from 3.3 V, not 5 V.

| KY-040 Pin | Raspberry Pi Signal | Physical Pin |
| --- | --- | ---: |
| `+` | 3.3 V rail | rail |
| `GND` | GND rail | rail |
| `CLK` | GPIO5 | 29 |
| `DT` | GPIO6 | 31 |
| `SW` | GPIO13 | 33 |

### Volume Knob (KY-040)

| KY-040 Pin | Raspberry Pi Signal | Physical Pin |
| --- | --- | ---: |
| `+` | 3.3 V rail | rail |
| `GND` | GND rail | rail |
| `CLK` | GPIO12 | 32 |
| `DT` | GPIO16 | 36 |
| `SW` | GPIO26 | 37 |

### MAX98357A I2S Amp

| Amp Pin | Raspberry Pi Signal | Physical Pin |
| --- | --- | ---: |
| `VIN` | 5 V | 4 |
| `GND` | GND | 39 (or 20, 25, 30, or 34) |
| `BCLK` | GPIO18 | 12 |
| `LRC` / `LRCLK` | GPIO19 | 35 |
| `DIN` | GPIO21 | 40 |
| `SD` / `SD_MODE` | Leave disconnected | - |
| Speaker `+` / `-` | Speaker terminals | - |

The default software leaves `SD` / `SD_MODE` alone. That lets the breakout's own mode resistor choose the default mono mix.

The MAX98357A speaker output is differential. Connect the speaker only between the amplifier's `+` and `-` speaker terminals; do not connect either speaker terminal to Raspberry Pi ground. Keep the speaker pair short and, if practical, twisted together and routed away from the display and encoder wiring.

In the v7 case the amp sits inside the speaker chamber, behind the speaker's magnet, and its five wires reach the Pi through a slot in the wall between the chamber and the Pi (see the [case notes](../hardware/case/DESIGN-NOTES.md#back-case-the-amplifier-and-the-divider-slot)). Ten-centimetre female-to-female jumper wires are long enough. Seen from the front, the five wires cross one another, because the Pi's pin order is almost the reverse of the amp's pad order, so twist or tape them into one bundle where they pass the slot. The plugs stand 5.4 mm clear of the speaker's magnet; if one still will not seat, solder that wire straight to the amp's pad. The amp goes in before the speaker: connect its speaker wires to the terminal block first (there is only about 13 mm of room between the terminal block and the magnet once the speaker is in), and pass the five jumpers through the slot before the Pi is put in.

### USB-C Power Port

The Adafruit 5993 vertical USB-C breakout is the rear power port. There is no fuse in the 5 V line. In the battery build, what limits a fault is the LiPo's own protection circuit (Adafruit says it protects against output shorts) and the PowerBoost's current limit; without the battery, it is the USB power supply's own short-circuit protection.

On the Adafruit 5993, solder the positive power lead to either pad labeled `VBUS` and the negative power lead to either pad labeled `GND`. The two breakout rows are duplicates, so either matching `VBUS`/`GND` pair may be used. `VBUS` is the raw 5 V supply from the USB-C connector; do not substitute a `CC`, `SBU`, `D+`, or `D-` pad for either power connection. Using red wire for `VBUS` and black wire for `GND` is recommended.

```text
Adafruit 5993 VBUS pad (+5 V) -> Raspberry Pi 5 V pin 2
Adafruit 5993 GND pad  (-)    -> Raspberry Pi GND pin 9
```

Pins 2 and 4 are joined on the Pi, so the amp's `VIN` goes on pin 4 and takes its power from the same 5 V feed with no splice.

Leave `D+`, `D-`, `CC`, and `SBU` unwired in the playBOX build. The Adafruit 5993 is used for 5 V power only.

Adafruit documents this breakout's USB-C current arrangement for 5 V at up to 1.5 A, while Raspberry Pi recommends a 2 A-capable supply for a Zero 2 W by itself. The tested playBOX build normally remains within the breakout's limit, but the 5993 is the power-path constraint. If the Pi reports undervoltage, reboots at high volume, or behaves unreliably, stop using it until you replace the input path with a regulated 5 V solution rated for at least 2 A.

Feeding the Pi through a 5 V header pin bypasses the Pi's normal power-input protection. Verify polarity and voltage before connecting it. Never power playBOX through the Adafruit breakout and the Pi's original `PWR IN` micro-USB port at the same time.

### Power Switch (battery build)

The battery build turns on and off with a latching push button in the top of the case, between the two knobs. Its two wires go straight to the PowerBoost's `EN` and `GND` pads, so **pushed in (it stays in) is off and popped out is on**: grounding `EN` turns the PowerBoost's 5 V output off.

```text
PowerBoost EN pad  -> one of the button's two wires
PowerBoost GND pad -> the button's other wire   (the GND pad next to EN; the USB-C board's ground uses it too; either way round; cut each wire to about 6 cm)
```

To turn the player off, hold the Volume knob for 5 seconds first, wait for `Powered off` on the screen, then push the button in; the button alone cuts the power without a clean shutdown. The button's part, its hole and how to fit it are in [battery.md](battery.md#the-power-switch) and the [case notes](../hardware/case/DESIGN-NOTES.md#top-wall-the-power-button).

**Next version: an all-in-one power board.** `--witty-pi` prepares the Pi for a Witty Pi 4 L3V7 and moves the card reader to pins 15 and 13 (`--nfc-own-bus` does only that); see [witty-pi-wiring.md](witty-pi-wiring.md). Leave both out on the present wiring.

**Optional, later: a real power-off.** With a small soft-latch switch (a Pololu #2808), a power-off cuts the power itself, so a halted player no longer drains the battery, and the latching button becomes a wake-only button in the same hole. Its wiring, parts, test order and the installer's `--real-off` option are in [battery.md](battery.md#a-real-power-off-optional); the picture is [real-off-wiring.svg](assets/real-off-wiring.svg). It uses GPIO27 (header pin 13) for the switch's `OFF` wire.

### Power Light

There is no separate power LED. In the battery build the PowerBoost's own LEDs show the power state: its blue `PWR` LED is lit whenever the power button is out and the 5 V is on, its red `LOW` LED lights when the battery runs low, and its orange and green LEDs, by its micro-USB socket, show charging and charged. They are inside the case. The small hole in the front cover, under the card plate, sits right in front of the red `LOW` LED, so that one shows from outside; the blue `PWR` LED is about 40 mm to the left of the hole and is seen only with the cover off. The button itself shows the state: popped out is on.

A build powered straight from the USB-C board, without the PowerBoost, has no power light; the e-paper shows the player's state about half a minute after power-on.

### Cables, one per part

Wire each part with one cable, so the parts are plugged in and unplugged one at a time. Jumper-wire ribbon works well: peel off the wires you need, keep them together along their length, and fit each wire at the Pi end on its own pin.

| Cable | Wires | Pi end | Part end | Length |
| --- | ---: | --- | --- | --- |
| E-paper display | 8 | 3.3 V and ground rails, pins 16, 18, 19, 22, 23, 24 | the HAT's 8-pin connector (the cable in the HAT's box) | 15 cm reaches with about 7 cm of slack; 20 cm at most |
| Select knob | 5 | 3.3 V and ground rails, pins 29, 31, 33 | the KY-040's 5 pins | 10 cm |
| Volume knob | 5 | 3.3 V and ground rails, pins 32, 36, 37 | the KY-040's 5 pins | 20 cm |
| NFC reader | 4 | 3.3 V and ground rails, pins 3, 5 | the PN532's 4 pins | 20-30 cm |
| Amp | 5 | pins 4, 39, 12, 35, 40 | the amp's 5 pins (through the slot in the divider) | 10 cm |
| Speaker | 2 | none | from the amp's speaker terminals to the speaker | about 15 cm, twisted |
| Power | 2 | pin 2 (5 V), pin 9 | the Adafruit 5993's `VBUS` and `GND` pads (battery build: the PowerBoost's `5V` and `GND` pads instead) | as needed (battery build: about 4.5 cm in a straight line from the PowerBoost's `5V` pad to pin 2, about 6 cm routed; ground about 7.5 cm) |
| Power in (battery build only) | 2 | none | from the 5993's `VBUS` and `GND` pads to the PowerBoost's `USB` and `GND` pads | about 4.5 and 6 cm |
| Power switch (battery build only) | 2 | none | the button's own two wires, from it to the PowerBoost's `EN` and `GND` pads | about 6 cm each |
| Low-battery wire (battery build only) | 1 | pin 11, through the diode | the PowerBoost's `LBO` pin | about 8 cm |

In all, 24 header pins are used (23 without the low-battery wire) and no pin carries more than one wire. The lengths come from the case model: the [case notes](../hardware/case/DESIGN-NOTES.md#wiring-runs) list every run with its straight-line and routed length. The three long ones are the PowerBoost's wires to the Pi, so cut them to length rather than coiling the spare. In the battery build the Adafruit 5993 stands on its side with its `GND` and `VBUS` pads at its top end; use the pad row nearer the PowerBoost (the left one, seen from the front). The display and the NFC reader sit on the cover, so give the NFC reader a long cable if you want to lay the cover down beside the case while they are connected; the display's cable is limited to 20 cm, so the cover can only be opened as far as that cable allows. In the case model the display's connector is about 8 cm from the Pi's header pins by the cable's route, so the 20 cm cable in the HAT's box reaches with about 12 cm to tuck away (a 15 cm cable is neater); it must be a soft cable made of separate wires, because it bends sharply just above the plug ([case notes](../hardware/case/DESIGN-NOTES.md#front-cover-the-e-paper-display)).

## First Boot

After the installer has run and the hardware is wired, power the Pi on.

The e-paper stays blank for about the first half-minute while the Pi starts. Then it flashes once, shows the playBOX logo, and moves on to one of these:

- setup page address
- setup hotspot instructions
- library home screen

The installer starts the setup page (`playbox-setup`) and the display (`playbox-display`) services automatically on boot.

Before you close the case, check the display on its own with the test program, which draws five pictures and reports how long each took. The running player owns the display's pins, so stop it first (otherwise the test stops with `lgpio.error: 'GPIO busy'`, which is not a wiring fault) and start it again afterwards:

```bash
sudo systemctl stop playbox-display.service
cd /home/playbox/playbox
sudo -u playbox python3 -m playbox.display_test
sudo systemctl start playbox-display.service
```

The first picture flashes (a full refresh, about 2 seconds) and the next four should appear in under a second each. The test and the service draw the way the playBOX case holds the panel (see "If the picture is upside down" below); if the pictures are the wrong way up for how yours is mounted, run it again with `--epaper-rotation 0`.

## Open The Setup Page

If the Pi is on your Wi-Fi, open one of these from a phone or computer on the same network:

```text
http://playbox.local
http://<the-pi-ip-address>
```

The setup page also runs directly on port `47831`:

```text
http://playbox.local:47831
```

The setup page intentionally has no password and must remain on a trusted private home network. Do not expose ports `80` or `47831` to the internet or configure router port forwarding for the player. See the [security policy](../SECURITY.md) for the complete network-safety guidance.

If the Pi is not connected to Wi-Fi, the setup service should start an open setup hotspot:

```text
Network:  playBOX-Setup
Password: none
Page:     http://10.42.0.1
```

Connect a phone or laptop to `playBOX-Setup`, then open `http://10.42.0.1`. While the player is not on Wi-Fi, the page opens on the **System** tab, where the **Wi-Fi** card is: enter your network's name and password there.

## Connect Audiobookshelf

On the setup page, open the **Manage media** tab, choose **Audiobooks**, and in the **Audiobookshelf** card enter:

- Audiobookshelf server URL, for example `https://books.example.com`.
- Username for the dedicated player user.
- Password for that user.

The password is sent to Audiobookshelf once. The player stores the returned user token, not the password.

If no library is selected, the player uses the user's default audiobook library or the first accessible audiobook library.

## Using The Player

- Turn the Select knob to browse books.
- Click the Select knob to choose.
- Turn the Volume knob to change volume, 5% a click. Below 5% there are two quieter levels, 2% (about half as loud as 5%) and 1% (quieter again), and then silent. To keep it from going too loud, set **Maximum volume** on the setup page's Parental controls tab; the knob and the page's volume slider stop there (video and game sound on a TV is not limited).
- Click the Volume knob to mute or unmute.
- Hold the Volume knob for 3 seconds to show the setup address. Keep holding and, at 5 seconds, the player powers off.

## How The E-paper Display Behaves

An e-paper screen keeps its picture with the power off and only uses power while it redraws, but it redraws slowly. The player therefore treats it differently from an ordinary screen:

- **A quick redraw follows each real change.** Turning a knob to a different book, opening a menu or changing the volume redraws the screen with a partial refresh, which takes about a third of a second. Fast turning is not drawn step by step; the screen catches up to where the knob ended.
- **A full refresh now and then.** Partial refreshes leave a faint ghost of the old picture, so after five of them the player does a full refresh: the screen flashes black and white once, which takes about two seconds. Waveshare asks for refreshes to be at least three minutes apart, so the flash waits until three minutes have passed since the last one; if you keep turning the knob until then, the screen carries on with quick refreshes (a little more ghosting), and flashes anyway after 30 in a row. The number five is set by `--epaper-partials-per-full`.
- **Things that change by themselves are updated slowly.** The battery level (to the nearest 10 %) is redrawn about every five minutes (the time left in the book is not shown, so its ticking never redraws anything), and never with a flash unless the screen has not been fully refreshed for an hour. A pause, a new chapter, or a battery or Wi-Fi icon appearing or disappearing is a real change and is drawn at once.
- **The playing screen shows the book's cover, the book's name above the chapter as `3/12`, and the four buttons stacked down the right side.** A new book or a new chapter is a real change and is drawn at once; the cover is only redrawn with the rest of the screen. Where covers come from is in [the design notes](appliance-design.md#playing).
- **Nothing scrolls.** A long title is wrapped over the lines of the screen and shortened with `...` when it still does not fit. Countdowns ("Are you still listening?") do not tick on the screen; the player still acts when the time is up.
- **The screen saver is a still picture**: the playBOX logo with "Turn a knob to wake the player" (the setup page's playBOX logo and Book titles screen savers look the same on this display), or the clock when the screen saver is set to Clock. The clock is redrawn every minute and flashes every few minutes to keep the picture clean. The screen saver's dim level has no effect, because an e-paper has no light to dim.
- **The panel sleeps when nothing is happening.** After five minutes with the same picture, the player puts the panel to sleep. The picture stays; the next change then starts with a full refresh (a flash) because the panel has to wake first. The player also refreshes a screen that has shown the same picture for 12 hours, so the panel is never left showing one picture for a day, which Waveshare advises against.
- **Start-up shows the playBOX logo.** From the moment the display service starts (about half a minute after power is applied) until the player has what it needs to show the library, the screen shows the whole logo, the cube and the word `playBOX`.
- **Shutting down leaves a message.** When the player powers off or the battery runs out, the last picture is the playBOX cube with `Powered off` or `Battery empty` beside it, and it stays on the screen afterwards. While it is shutting down the same cube is shown with `Shutting down`.

If the panel does not draw, the player writes the reason to the log (`BUSY` stuck, SPI not found) and tries again every few seconds instead of stopping.

### If the picture is upside down

The service and the test command draw with `--epaper-rotation 180` by default, which is right for the playBOX case: the Pi is turned half a turn in it, so the panel is half a turn from the way up the Waveshare demo code draws (rotation 0, the HAT with its ribbon, the strip joining the glass to the board, at the right-hand end). Every picture is turned in one place (`pack_epaper`), so the first, quick and full refreshes all agree. If your display is mounted the other way up, give the service `--epaper-rotation 0` by adding it to the `ExecStart=` line of `/etc/systemd/system/playbox-display.service` and running `sudo systemctl daemon-reload && sudo systemctl restart playbox-display`. `python3 -m playbox.epaper_preview` always draws the pictures the way up they are meant to be read, whatever the rotation.

### Previewing the screens without the hardware

On any computer with Python and Pillow, this draws every screen the player can show, as PNG files plus a contact sheet:

```bash
python3 -m playbox.epaper_preview /tmp/screens --scale 3
```

Set `PLAYBOX_FONT_PATH` to a TrueType font file to preview with the font you want; on the Pi the player uses DejaVu Sans Condensed Bold.

## Updating Later

The player has **no in-app updater**: the System tab shows the version but has no Update button. You update it from your computer.

**Quick update.** For changes to the player's own code (the setup page, the display service), copy the folder to the Pi and restart what uses it; this takes seconds, where the installer takes many minutes because it also updates the operating system and the emulators:

```bash
bash scripts/push-to-pi.sh              # restart the setup page only
bash scripts/push-to-pi.sh --display    # also restart the display service (the e-paper flashes once)
```

It asks for the Pi login password once and for the Pi's `sudo` password. Files that were deleted from the project are deleted on the Pi too. Use the installer instead for the first install, and when the services, system packages or the installer itself change (the changelog says so).

**Update with the installer.** Download the project again as in "Run The Installer" and run the same command; it refreshes the code and the service files.

```bash
bash playbox-src/scripts/install-raspberry-pi.sh --source-dir ~/playbox-src
sudo reboot
```

Your settings, Audiobookshelf login, NFC cards, downloads, and listening progress are kept.

## Troubleshooting

### SSH Does Not Connect

Make sure the Pi was flashed with SSH enabled, the hostname is `playbox`, and the Wi-Fi network is 2.4 GHz. If `.local` does not work, use the IP address from your router.

### The Display Is Blank Or Does Not Change

The e-paper is blank for about half a minute after power-on, and it keeps showing its last picture when the power is off, so a picture that does not change does not mean the player has stopped. Give it a minute, then turn a knob.

Check that SPI exists and that the `playbox` user has device permissions:

```bash
ls /dev/spidev*
groups playbox
```

Run the display test from the installed project. Stop the player first, because it holds the display's pins (a `GPIO busy` error means it is still running), and start it again afterwards:

```bash
sudo systemctl stop playbox-display.service
cd /home/playbox/playbox
sudo -u playbox python3 -m playbox.display_test
sudo systemctl start playbox-display.service
```

If `/dev/spidev0.0` is missing, rerun the installer and reboot. If the test prints `NOT drawn` or a message about `BUSY`, power off and re-check the `BUSY` wire (GPIO23, pin 16), then `VCC`, `GND`, `CLK`, `DIN`, `CS`, `DC` and `RST`. The player keeps trying every few seconds and writes each failure to the log (see "View Service Logs"), so a loose wire shows up there. A faint ghost of the previous picture is normal on an e-paper after a few quick refreshes; the next full refresh (the flash) clears it.

### Plug A Monitor And Keyboard Into The Pi

For troubleshooting (watching the boot messages, logging in, fixing a Wi-Fi setting) you can plug a monitor and a keyboard straight into the Pi without taking it out of the case. The Pi sits turned round, so its connectors face the top wall, and the case has two openings there, near the back, on the left (the side away from the knobs):

- the **smaller opening** is for the Pi's **micro-USB data port** (the middle of its three connectors, marked `USB` on the board): plug a micro-USB OTG adapter in here and a keyboard into the adapter;
- the **larger opening** is for the Pi's **mini-HDMI port**: plug a mini-HDMI to HDMI cable in here and the other end into a monitor or TV.

There is deliberately **no opening for the `PWR IN` port**. The player powers the Pi through its 5 V pin from the USB-C board, and the Pi must never be powered through both at once.

1. Shut the player down from the Select-knob menu (or the System tab) and wait for the display to say `Powered off`.
2. Unplug the USB-C power, and push the adapter and the cable into their openings. The plugs stand up out of the top of the case. The openings are 13 x 9 mm and 18 x 12 mm, fitted closely round ordinary plug mouldings (12 x 8 and 17 x 11 mm); a very bulky plug will not go in, and an adapter with a short, slim body works best.
3. Plug the USB-C power back in. The monitor shows the boot messages and, after about half a minute, a login prompt. Log in as `playbox` with the password you set in Raspberry Pi Imager.
4. When you are done, run `sudo shutdown -h now`, wait for the `Powered off` screen, unplug the power and pull the plugs out.

To take the **microSD card** out (to reflash it, or read its files on another computer), take the front cover off (see the [case notes](../hardware/case/DESIGN-NOTES.md#installing-the-front-cover)): the Pi's right-hand end faces a clear space, and the card's end sticks out about 2 mm. Pull it straight out to the right (a fingernail or tweezers helps).

### No Sound

Check that ALSA sees the amp:

```bash
aplay -l
speaker-test -t wav -c 2
```

Press `Ctrl+C` to stop the speaker test.

If there is no sound card, rerun the installer and reboot. If there is a sound card but no audio, re-check the speaker wires and MAX98357A `VIN` and `GND`.

### Setup Page Does Not Open

Check the setup service and health endpoint:

```bash
systemctl status playbox-setup.service
curl http://localhost:47831/health
```

If the direct port works but `http://playbox.local` does not, check the port 80 proxy:

```bash
systemctl status playbox-port80-forward.service
curl http://localhost/health
```

### The Pi Shows The Setup Hotspot Instead Of Joining Wi-Fi

Connect to `playBOX-Setup`, open `http://10.42.0.1`, and enter the home Wi-Fi credentials. The setup page uses NetworkManager to switch from the hotspot to the selected Wi-Fi network.

### View Service Logs

```bash
journalctl -u playbox-setup.service -n 80
journalctl -u playbox-display.service -n 80
tail -n 80 /home/playbox/playbox-display.log
```

## References

- Raspberry Pi getting started guide: https://www.raspberrypi.com/documentation/computers/getting-started.html
- Raspberry Pi Zero 2 W hardware information: https://www.raspberrypi.com/documentation/computers/raspberry-pi.html
- Raspberry Pi configuration guide: https://www.raspberrypi.com/documentation/computers/configuration.html
- Adafruit MAX98357A Raspberry Pi setup: https://learn.adafruit.com/adafruit-max98357-i2s-class-d-mono-amp/raspberry-pi-usage
