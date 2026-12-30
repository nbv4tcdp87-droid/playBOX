# Appliance Design

This project is a small kid-friendly audiobook appliance. The released build works on its own with a built-in speaker and can optionally send audio to a paired Bluetooth speaker or headphones. Sonos and AirPlay output are not currently implemented.

## Recommended Hardware

### Core Device

- Lowest-cost target: Raspberry Pi Zero 2 W
- Easier development target: Raspberry Pi 4, 2GB RAM or better
- Raspberry Pi OS Lite
- 16GB or 32GB A1/A2 microSD card
- Good 5V power supply sized for the Pi, display, and speaker amp

Moving from a graphical touchscreen to a small two-line display makes the Pi Zero 2 W realistic. A Pi 4 is still nicer while developing, but it is no longer required for the finished appliance.

### Display

- Waveshare 2.13 inch e-Paper HAT (V4), black and white
- 250x122 pixels, landscape; the picture is about 48.6 x 23.7 mm
- 4-wire SPI plus a `BUSY` line, 3.3V logic and power
- A partial refresh takes about 0.3 s and a full refresh about 2 s (with a flash)
- Two-line UI: title on top, context/action on bottom; either line can wrap onto a second row

An e-paper keeps its picture without power, so the player draws it sparingly: quick partial refreshes for real changes, a full refresh after five of them, slow updates for the clock and battery level, and no scrolling or animation. The install guide's "How The E-paper Display Behaves" has the rules, and `python3 -m playbox.epaper_preview` draws every screen on a computer.

The player's first display was a 2.08 inch SH1122 SPI OLED (256x64). It was replaced by the e-paper and its code has been removed.

The playing screen shows the book's cover as a small black and white picture (see [Playing](#playing)); no other screen has pictures of books.

### Controls

Use two KY-040 rotary encoder modules, labeled `Select` and `Volume` on the case:

- Select knob: browse books, choose continue/start-over, play/pause, and confirm chapter navigation.
- Volume knob: turn for volume, short-click for mute/unmute, hold for 3 seconds to show the setup IP, and keep holding to 5 seconds to power off.

The KY-040 has `CLK`, `DT`, `SW`, `+`, and `GND` pins. Power each module from the Pi's 3.3V rail, not 5V, so its pull-ups never expose a Raspberry Pi GPIO input to 5V. If clockwise/counter-clockwise feels reversed after mounting, either swap `CLK` and `DT` or set the encoder's `reversed` flag in software.

### Internal Speaker

Use an I2S amplifier board rather than Bluetooth. I2S keeps the build self-contained and works cleanly even on Pi models with no analog audio jack.

Recommended parts:

- MAX98357A I2S mono amplifier breakout
- One 4 ohm full-range speaker: a Visaton FRWS 5 for the v5 case, or a Gikfun 2 inch 4 ohm 3 W speaker for the v7 back case (see the [case README](../hardware/case/DESIGN-NOTES.md#back-case-the-speaker))
- Small speaker grille or perforated enclosure area

For audiobook voice playback, one internal mono speaker is enough. A stereo I2S amp or bonnet is fine too, but it is not required.

### Speaker Chamber

Target a sealed chamber of about 0.2 to 0.35 liters net internal volume for the Visaton FRWS 5 - 4 Ohm (the Gikfun 2 inch speaker in the v7 back case sits in the same chamber, and so does the amplifier, behind the speaker's magnet; its five wires come through a 25 x 6 mm slot in the chamber's wall that is sealed with foam once the wiring is in). Bigger is fine if the enclosure allows it; smaller still works for speech, but it will sound thinner and more constrained.

Good internal dimensions:

- 70 mm x 70 mm x 45 mm = 0.22 liters
- 80 mm x 70 mm x 45 mm = 0.25 liters
- 80 mm x 80 mm x 50 mm = 0.32 liters

Keep the chamber empty except for the speaker and speaker wires. A small amount of acoustic damping material is okay if the chamber sounds boxy, but keep it away from the back of the speaker cone. Seal the speaker gasket and the wire pass-through.

## Playback Architecture

```text
Audiobookshelf API
    |
    | library, metadata, sessions, progress
    v
playBOX UI
    |
    +-- Display: Waveshare e-paper, two-line
    |
    +-- Inputs: Select knob + Volume knob
    |
    +-- Local output: GStreamer -> I2S internal speaker
    |
    +-- Optional output: paired Bluetooth speaker or headphones
```

## Two-Line UI

### Library

```text
Top:    audiobook title
Bottom: By author
```

Turn the Select knob to move through titles. Click it to open the selected title.

The whole title is written first, in the largest size at which all of it fits (30 pixels down to 14); the author comes after it, as much as there is room for (up to two lines, ending in `...` when only part fits). The title only becomes smaller to make room for the author down to 16 pixels, and a title so long that it does not fit even at 14 pixels takes the whole screen and is shortened with `...`. A word is not split in the middle while a smaller size would keep it whole. (Before 12 December the title had two or three lines and a fixed line for the author, so "Magic Tree House Collection: Books 25-32" ended at "Collecti...".) The series number, when there is one, stays at the bottom left.

### Continue or Start Over

```text
Top:    audiobook title
Bottom: Home | Continue | Start over
```

When the selected book has listening history, `Continue` is the default selection. Turn the Select knob to move between `Home`, `Continue`, and `Start over`, then click to choose. If the book has no listening history, show only `Home` and `Start`.

### Playing

```text
Top corners: the battery and Wi-Fi icons at the right, with the muted and Bluetooth icons just left of them (nothing else; the time left is not shown)
Left:        the cover (when the book has one), up to 96 x 112 pixels, nearly the full height of the screen
Middle:      the book's name (15 to 12 pixels), a short line, "3/12" (20 pixels) and under it the chapter's title
Right edge:  the buttons stacked: Home, Prev, Play/Pause, Next (52 x 21 pixels each, from under the battery icon down)
```

The Select knob moves down and up through the stack of buttons (Home first, Next last, as in the old row), stopping at the ends. Click it to choose the focused action. `Play/Pause` is focused by default when playback starts. `Prev` and `Next` go to the previous or next chapter at once, and the highlight stays on the button so another click jumps again. In a book with only one chapter, `Prev` goes back to the beginning. Returning to `Home` while audio continues playing automatically returns to this playback screen after five seconds without input.

Long chapter titles are not scrolled: the e-paper never scrolls, it wraps the title (in sizes 17 to 12 pixels beside a cover, never splitting a word while a smaller size would keep it whole) and shortens it with `...` when it still does not fit. Without a cover the text is centred in the width left of the buttons and may be larger.

**Book name.** On a book with chapters the book's own name is written above the count, with a short line between them, so the screen says which book as well as which chapter (it left the screen when the cover and the count were added on 12 December 2026 and came back the same night). It is written whole, in the largest size (15 down to 12 pixels) at which every word stays whole, as long as the chapter's title still fits whole beside it; a title that is only the number (`Chapter 3`) leaves the room for a larger name (up to 17 pixels, four lines). When the two together are too long, the name gives way first: it is cut down to two lines (or one) ending in `...`, cut at a word, and the chapter's title takes the rest. A hyphen is a place to break a line (`Winnie-` / `the-Pooh`). A name that says the same as the chapter's title is not written twice, and a book with one chapter, or none, has no separate name (its name is already the title). The name comes from the playback session's title (`PlayingFrame.book_title`).

**Chapter count.** `3/12` is the chapter being played and how many the book has (`playbox/rotary_ui.py` counts the session's chapters). A book with one chapter, or none, has no count. A title that starts with the chapter's own number (`Chapter 3: The Mirror`, `03 - The Mirror`, `Track 3`) has that number taken off, so the screen does not say it twice; a title that is only the number is replaced by the count. For a folder of audio files each file is a chapter, so `03 - The Mirror.mp3` is chapter 3.

**Cover.** `playbox/cover_art.py` makes the cover once per book and keeps it in `~/.local/state/playbox/covers/` (the newest 200 are kept). It looks, in this order, for:

1. the Audiobookshelf server's cover (books and podcasts that have one, and a downloaded book while the player is online). The player asks the server for a small copy, keeps it for a week, and uses the kept one when the server cannot be reached;
2. a picture file beside the audio: in a book's folder `cover`, `folder`, `front`, `album`, `albumart`, `artwork`, `poster` or `thumb` (`.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`, `.bmp`, any capitals), or the only picture in the folder. For a single audio file only a picture with the same name counts (`Bedtime.jpg` beside `Bedtime.mp3`), because the folder may hold many books; the setup page's upload takes audio only, so a picture file has to be copied onto the player another way (for example `scp` into the book's folder under `~/playbox-media/`);
3. the picture stored inside the audio: an MP3's ID3 album art (v2.2, 2.3 and 2.4), an M4A or M4B's cover, a FLAC picture. The first three files of a book are tried.

The picture is fitted inside 96 x 112 pixels without cropping (it was 64 x 64 at first, then 88 x 92, and both were too small to tell covers apart; the size is part of the cached file's name, so the 64-pixel pictures made earlier are not used again and are pruned in time), stretched to the contrast the panel can show and dithered (Atkinson), because the panel has only black and white. It is made on the same worker thread that starts the audio, so a slow server or a big picture never holds up the knobs; the first play of a server book needs a moment longer while the cover downloads. A book with no cover is drawn as before, with the text across the whole screen.

### Volume

The Volume knob is global:

- Turn clockwise: volume up
- Turn counter-clockwise: volume down
- Short click: mute/unmute
- Hold for 3 seconds: show the setup web page IP address on the display for 5 seconds
- Keep holding to 5 seconds (counted from the press): power off with a clean shutdown, from any screen, a game or video included

The long holds should not also toggle mute, and letting go between the 3 and the 5 seconds powers nothing off.

When volume is adjusted, replace the current display screen with a temporary volume overlay:

```text
Top:    Volume, or Muted at zero
Bottom: rounded graphical fill bar
```

The overlay should update on every volume step, then return to the previous screen after a short timeout. (On the e-paper a refresh takes about a third of a second, so fast turning shows the latest volume rather than every step.)
Each additional volume adjustment refreshes the timeout, so the overlay remains visible for a few seconds after the user stops turning the knob.

## Suggested GPIO Pinout

This pinout avoids the I2S pins used by the MAX98357A amplifier. `GPIO` values use BCM numbering; `Physical Pin` values identify positions on the 40-pin header.

| Part | Signal | GPIO | Physical Pin |
| --- | --- | ---: | ---: |
| E-paper display | VCC | 3.3V | 3.3 V rail (pin 1) |
| E-paper display | GND | GND | ground rail (pin 6) |
| E-paper display | CLK | GPIO11/SCLK | 23 |
| E-paper display | DIN | GPIO10/MOSI | 19 |
| E-paper display | CS | GPIO8/CE0 | 24 |
| E-paper display | DC | GPIO24 | 18 |
| E-paper display | RST | GPIO25 | 22 |
| E-paper display | BUSY | GPIO23 | 16 |
| Select knob KY-040 | + | 3.3V | 3.3 V rail (pin 1) |
| Select knob KY-040 | GND | GND | ground rail (pin 6) |
| Select knob KY-040 | CLK | GPIO5 | 29 |
| Select knob KY-040 | DT | GPIO6 | 31 |
| Select knob KY-040 | SW | GPIO13 | 33 |
| Volume knob KY-040 | + | 3.3V | 3.3 V rail (pin 1) |
| Volume knob KY-040 | GND | GND | ground rail (pin 6) |
| Volume knob KY-040 | CLK | GPIO12 | 32 |
| Volume knob KY-040 | DT | GPIO16 | 36 |
| Volume knob KY-040 | SW | GPIO26 | 37 |
| I2S amp | VIN | 5V | 4 |
| I2S amp | GND | GND | 39 (or any other free GND pin) |
| I2S amp | BCLK | GPIO18 | 12 |
| I2S amp | LRCLK | GPIO19 | 35 |
| I2S amp | DIN | GPIO21 | 40 |
| I2S amp | SD | Not connected | - |
| Speaker | + / - | I2S amp speaker output | - |
| Power switch (optional real power-off) | OFF | GPIO27 | 13 |

The display, the two KY-040 modules and the NFC reader share one 3.3V rail (fed from pin 1) and one ground rail (fed from pin 6), so no header pin carries more than one wire; the install guide shows how. The code also enables Raspberry Pi internal pull-ups; this is harmless when the KY-040 module already has pull-ups, provided the module is powered from 3.3V.

The MAX98357A speaker output is differential. Connect the speaker only between the amplifier's `+` and `-` speaker terminals; never connect either speaker terminal to Raspberry Pi ground. Leave the amplifier `SD` pad disconnected in the released build.

## USB-C Power

Use the Adafruit 5993 vertical USB-C breakout as the appliance's rear power port. playBOX uses this connector for power only; leave `D+`, `D-`, `CC`, and `SBU` unwired.

For power, solder the positive lead to either Adafruit 5993 pad labeled `VBUS` and the negative lead to either pad labeled `GND`. Its two breakout rows duplicate the same connections, so either matching pair may be used. `VBUS` carries raw USB 5 V. Use red wire for `VBUS` and black wire for `GND`, and do not use the `CC`, `SBU`, `D+`, or `D-` pads as power connections.

| Adafruit 5993 pad | Raspberry Pi Zero 2 WH | Notes |
| --- | --- | --- |
| `VBUS` (+5 V) | 5V header pin 2, or 5V test pad | Positive power lead. |
| `GND` (-) | GND header pin 9, or GND test pad | Negative power lead; connect to the Pi and amplifier common ground. |

Wire the positive lead straight to the Pi and the amplifier. There is no fuse in the line:

```text
USB-C VBUS -> optional power switch -> Pi 5V / amp 5V
USB-C GND  -> Pi GND / amp GND
```

In the battery build the on/off switch is not in this line. A latching push button in the top of the case is wired straight across the PowerBoost's `EN` and `GND` pins: pushed in it grounds `EN`, which turns the PowerBoost's 5 V output off, and popped out the player is on; power the player off with the Volume knob before pushing it in ([battery.md](battery.md#the-power-switch)).

Adafruit specifies this breakout arrangement for 5 V at up to 1.5 A. Raspberry Pi recommends a 2 A-capable supply for the Zero 2 W, so the tested 5993 is the limiting part of this power path. If playBOX reports undervoltage, reboots at high volume, or behaves unreliably, replace the input path with a regulated 5 V solution rated for at least 2 A.

Powering through a 5 V header pin bypasses the Pi's normal input protection. Verify polarity and voltage before connecting power, and never power the appliance through the 5993 and the Pi's original `PWR IN` micro-USB port simultaneously.

There is no separate power LED. In the battery build the PowerBoost's own LEDs show the power state; the small hole under the card plate in the front cover sits in front of its red `LOW` LED, which lights when the battery runs low.

The USB-C connector supplies power only. Continue to use Wi-Fi or the Pi's original USB data port for servicing the appliance.

## Setup Web Page

The player exposes a local setup page on port `47831`. The appliance can also install a port `80` proxy so people can browse without typing a port:

```text
http://raspberrypi.local
```

On boot, the setup service should run with Wi-Fi fallback enabled:

```bash
python3 -m playbox.setup_server --ensure-wifi
```

This depends on NetworkManager's `nmcli`. The automated installer installs the setup page as a root-owned system service so it can manage Wi-Fi and start after reboot without an SSH session.

If no Wi-Fi connection is active, the player starts a temporary setup hotspot:

```text
Network:  playBOX-Setup
Password: none
Page:     http://10.42.0.1
```

While the hotspot is active, the display should show:

```text
Top:    Connect to playBOX-Setup
Bottom: Browse to http://10.42.0.1
```

The setup page accepts home Wi-Fi credentials. After submitting, the player waits briefly so the browser can receive the response, then asks NetworkManager to join the selected Wi-Fi network.

The setup hotspot should be an open network. To improve captive portal behavior, install the NetworkManager dnsmasq shared-mode config from `deploy/playbox-captive-portal-dnsmasq.conf`. It resolves HTTP browser traffic on the setup hotspot to `10.42.0.1`, and the port `80` proxy returns the setup page for arbitrary HTTP GET paths. This should trigger captive portal prompts on many phones and laptops. HTTPS sites cannot be transparently redirected, so the display still shows the direct setup URL as a reliable fallback.

The page logs the player into Audiobookshelf with the selected user's username and password. The password is not stored. The player persists:

- Audiobookshelf server URL
- Returned access and refresh tokens
- Audiobookshelf username
- Resolved library ID

This lets a parent change which Audiobookshelf user the appliance uses without attaching a keyboard and display to the Pi.

To reveal the address without a monitor, hold the Volume knob for 3 seconds while the unit is powered on (let go when the address appears: holding to 5 seconds powers the unit off). The display should show the setup URL, such as `http://192.168.1.42`, for 5 seconds and then return to the previous screen.

The web interface shows separate status rows for Wi-Fi, Audiobookshelf, Bluetooth, and current playback. Its System tab shows the installed version, the reboot, shut-down, and device-reset controls, and the battery settings. There is no in-app software updater; see the install guide's "Updating Later". The `/health` route exposes machine-readable status for diagnostics.

## Enclosure Notes

- Keep the speaker chamber separate from the Pi where possible (in the v7 case the amplifier is inside the chamber and its wires pass through one small slot in the wall, sealed with foam).
- Leave airflow around the Pi and amplifier.
- Put the display, speaker grille and wordmark on the front cover.
- Mount the two rotary encoders on the top panel and label them `SELECT` and `VOLUME`.
- Keep ports reachable for service, but hide them from everyday use.
- Add a small service hatch for the microSD card if possible. In the v7 case the Pi sits turned round so that its micro-USB data port and mini-HDMI port face two openings in the top wall (a keyboard and a monitor can be plugged in with the case closed, for troubleshooting), and its microSD card is reached from the front with the cover off.

## Render Reference

Use the current 3D printed prototype as the visual reference for future renders:

- Matte off-white PLA body and front cover with visible fine print texture.
- Warm tan/brown printed knobs with ridged/scalloped edges and textured top faces.
- Two similarly sized, low-profile knobs on the top panel: `SELECT` on the left and `VOLUME` on the right.
- Display window on the upper-left/front: a rectangular cutout just larger than the e-paper's visible area, with the white paper-like screen behind it (the v5 prototype was drawn for an OLED with a black recessed screen).
- The playBOX logo (a cube and the word) in warm brown on the upper-right/front.
- Small 3 mm opening in the front cover, centred under the card plate, in front of the PowerBoost's red low-battery LED.
- Speaker grille on the lower-left/front, made from a dense grid of round holes.
- Matching side ventilation/speaker-style hole grid on the right side panel.
- Soft rounded outer corners and a gently rounded front perimeter.
- Keep the render grounded as a real printed object, not a perfectly smooth injection-molded product.

## References

- Waveshare 2.13 inch e-Paper HAT: https://www.waveshare.com/2.13inch-e-paper-hat.htm
- Waveshare e-Paper demo code and drivers (the e-paper driver here follows its `epd2in13_V4` command sequence): https://github.com/waveshareteam/e-Paper
- KY-040 rotary encoder module reference: https://componentindex.net/components/rotary-encoder/
- KY-040 Raspberry Pi wiring reference: https://sensorkit.joy-it.net/en/sensors/ky-040
- Adafruit MAX98357A Raspberry Pi wiring: https://learn.adafruit.com/adafruit-max98357-i2s-class-d-mono-amp/raspberry-pi-wiring
- Adafruit 5993 USB-C breakout: https://www.adafruit.com/product/5993
