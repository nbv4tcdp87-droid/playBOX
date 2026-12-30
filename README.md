# playBOX

An audio player for kids that you build yourself: put a card in the slot and the book starts. It plays audiobooks from your own [Audiobookshelf](https://www.audiobookshelf.org/) server, music from Navidrome, and, plugged into a TV, videos and retro games. It runs on a Raspberry Pi Zero 2 W in a 3D-printed case with a battery.

![The finished player: a green 3D-printed box with an e-paper screen over the speaker, a card slot on the right, and two knobs and a power button on top](docs/images/player-front.jpg)

## What it does

- **NFC cards.** Put a card in the slot and its audiobook, album, playlist, video or game starts. You choose what each card plays on a web page.
- **Two knobs.** Select browses and picks; Volume turns, mutes and, held for 5 seconds, powers off.
- **E-paper screen.** 2.13 inch, black and white: the library, the cover and chapter of what is playing, and a clock.
- **Works away from home.** Books, music and videos are stored on the player and play with no Wi-Fi. Listening progress goes back to Audiobookshelf when it is online again.
- **Setup page.** Open the player's address on a phone to manage cards, downloads, Wi-Fi and Bluetooth.
- **Parental controls.** A maximum volume, and quiet hours when nothing plays. A parent can switch quiet hours on and off at the player with a password.
- **Battery.** Shuts itself down cleanly before the battery runs out.
- **TV mode (optional).** Videos (yours, or downloaded from Jellyfin) and NES, SNES and arcade games over mini-HDMI, with a USB or Bluetooth controller. You supply the games.

![Some of the player's screens](docs/assets/screens.png)

The setup page, shown here with a made-up library:

| Cards | Audiobooks | Parental controls |
| --- | --- | --- |
| ![The Cards tab: a list of NFC cards and what each one plays](docs/images/setup-cards.png) | ![The list of Audiobookshelf books, with buttons to play, download or make a card](docs/images/setup-audiobooks.png) | ![Maximum volume, and quiet hours for each day of the week](docs/images/setup-parental-controls.png) |

## Two versions of the hardware

The same software runs on both.

![The two case designs: v7, the one in the photo above (left), and the smaller v2 (right). The card plate is blue here.](hardware/case/images/case-v2-vs-v7.jpg)

| | Built and in use | Next version, not built yet |
| --- | --- | --- |
| Power board | Adafruit PowerBoost 1000C | Witty Pi 4 L3V7 |
| Case | v7, 170 x 100 x 80 mm, 26 heat-set inserts | v2b, 132 x 101 x 62 mm plus a pocket for spare cards; no inserts, no glue |
| Power button | latching: pushed in is off | momentary: press for on, press for a clean shutdown |
| After a power-off | the Pi halts but still draws a little until you push the button in | the board cuts the power |
| Battery level on the screen | only a low-battery warning | a rough percentage |
| Status | works | the software is tested against a stand-in for the board; the case has a place for the board, but has not been printed since that was added |

**The v2b case now holds the Witty Pi.** Its mount was drawn from the maker's outline and the photo in the board's manual, not from a real board, so before you print the back shell, check that the board's four corner holes line up with a Pi Zero's. For the smaller case with a PowerBoost, print **v2a** instead ([guide](docs/case-build-guide-v2a.md)).

## Parts

Links, notes and screws are in [docs/hardware-links.md](docs/hardware-links.md).

**For either version**

| Part | Qty |
| --- | ---: |
| Raspberry Pi Zero 2 WH (or a W with a header soldered on) | 1 |
| microSD card, 16 GB or larger | 1 |
| Waveshare 2.13 inch e-Paper HAT V4, black and white, with its 8-pin cable | 1 |
| PN532 NFC reader that can run in I2C mode | 1 |
| NFC cards, NTAG213 or NTAG215, credit-card size | 1 per item |
| KY-040 rotary encoder | 2 |
| MAX98357A I2S amplifier | 1 |
| 2 inch, 4 ohm, 3 W speaker (Gikfun) | 1 |
| Adafruit 5993 USB-C breakout, for charging | 1 |
| 3.7 V LiPo battery with a protection circuit, 2500 mAh (Adafruit 328) | 1 |
| Jumper wires, and two 5-way screw terminals for the 3.3 V and ground rails | 1 set |

**Then the power parts for the version you are building**

| Built version | Next version |
| --- | --- |
| Adafruit PowerBoost 1000C | Witty Pi 4 L3V7 (Adafruit 5705) |
| 12 mm latching push button | 12 mm momentary push button |
| 1 small diode (1N4148, BAT54 or similar) for the low-battery wire | 8 short male-to-female jumper leads |
| | 3 mm LED and a 1 kΩ resistor for the power light (optional) |

## Build it

1. **Print** the case: [hardware/case](hardware/case/README.md) says which files.
2. **Wire** the parts: [install guide](docs/raspberry-pi-zero-2w-install.md#wire-the-hardware), with a diagram and pin tables. For the Witty Pi see [its wiring guide](docs/witty-pi-wiring.md).
3. **Put it together:** [v7 guide](docs/case-build-guide.md), [v2b guide](docs/case-build-guide-v2.md) (Witty Pi) or [v2a guide](docs/case-build-guide-v2a.md) (the smaller case with a PowerBoost).

LiPo batteries can catch fire if they are shorted, punctured or charged wrongly. Use a cell with a protection circuit, check the plug's polarity before you connect it, and stay nearby while it charges.

## Install the software

Flash Raspberry Pi OS Lite, **Bookworm** (the "Legacy" entry in Raspberry Pi Imager), with SSH on, and the username and hostname both set to `playbox`. Then:

```bash
ssh playbox@playbox.local
mkdir -p ~/playbox-src
curl -L https://github.com/nbv4tcdp87-droid/playBOX/archive/refs/heads/main.tar.gz | tar xz -C ~/playbox-src --strip-components=1
bash ~/playbox-src/scripts/install-raspberry-pi.sh --source-dir ~/playbox-src --with-tv
```

Leave out `--with-tv` if you do not want games and videos. After the restart, open `http://playbox.local` on a phone or computer to sign in to your servers. With no known Wi-Fi, the player makes its own open network, `playBOX-Setup`; join it and open `http://10.42.0.1`. The [install guide](docs/raspberry-pi-zero-2w-install.md) has every step and a troubleshooting section.

Give the player its own Audiobookshelf account that can only see the books you want on it.

## Guides

[NFC cards](docs/nfc-cards.md) · [Setup page](docs/setup-page.md) · [Offline listening](docs/offline.md) · [Music](docs/music.md) · [TV mode](docs/tv-mode.md) · [Quiet hours](docs/quiet-hours.md) · [Battery](docs/battery.md) · [First-start card to print](docs/first-boot-one-sheet.md) · [Design notes](docs/appliance-design.md) · [Changelog](CHANGELOG.md)

## What has been tried, and what has not

- **On the real player:** audiobooks, cards, knobs, screen, battery and automatic shutdown, NES games and videos on a TV, an 8BitDo controller over Bluetooth, and Jellyfin downloads. In one run-down test the battery lasted about 13 hours, mostly idle.
- **Little or no time on real hardware:** Navidrome music, SNES and arcade games, wired controllers.
- **Never on real hardware:** the Witty Pi, a battery fuel gauge, and the case files that have changed since they were printed (the newer v7 set, v2a and v2b).

## Security

The setup page has no password. Keep the player on a trusted home network and never open it to the internet. See [SECURITY.md](SECURITY.md).

## Development

```bash
python3 -m pip install pillow
python3 -m unittest discover -s tests     # the tests
tests/mock_raspberry_pi_install.sh        # a pretend install
```

## Credits and license

playBOX is based on [Chapter Player for Audiobookshelf](https://github.com/chrismtopher/chapter) by Chris Meyer and contributors, which provided the original player, installer and v5 case. The NFC cards, e-paper screen, battery support, offline library, music, TV mode and the v7 and v2 cases were added here. The code and the case models were written with Claude, Anthropic's AI model, and tried out on a real player as listed above.

[MIT License](LICENSE). This project is not affiliated with Audiobookshelf, Navidrome, Jellyfin, or the makers of the parts.
