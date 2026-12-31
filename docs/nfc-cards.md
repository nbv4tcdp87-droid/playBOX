# NFC cards

playBOX has an NFC reader, so a tapped card plays audio. A card can point to:

- **Preloaded audio**: an audio file, or a folder of audio files (played in filename order), stored on the player.
- **Game or video on the TV**: a game (NES, SNES or arcade) or a video stored on the player (see [tv-mode.md](tv-mode.md)). Choosing "Game on the TV" or "Video on the TV" on the Cards tab lists what is stored; the card remembers the file's place inside `~/playbox-games` or `~/playbox-videos`, so it keeps working if you move those folders. Tapping it starts the game or video on the TV, exactly as choosing it from the menu does: it needs a TV on the mini-HDMI port, quiet hours still apply, and a card whose file has been removed shows "Can't start - Game file missing" (or "Video file missing"). While a game or video is playing, tapping another card does nothing; quit first (Start + Select on the controller, or hold the Select knob), then tap. A card that stays in the case's slot does not restart the game when it ends: it has to be taken out and put back.
- **Music**: an album or playlist from your Navidrome server that is stored on the player (see [music.md](music.md)). Tapping the card plays it from the beginning, with or without Wi-Fi. If it has been removed from the player since, the card streams it while the player is online.
- **Audiobookshelf book**: downloaded to the player the first time the card is tapped (the screen shows the loading message while it downloads), then played from local storage. Later taps work without the server.

## Hardware

A PN532 NFC module used in **I2C mode**. The [Adafruit PN532 breakout (product 364)](https://www.adafruit.com/product/364) is the one this was designed around: set its two mode switches to `SEL0 = ON` and `SEL1 = OFF` for I2C. Other PN532 boards work too if they can be set to I2C; follow the board's own markings for the mode switches. The module does not conflict with the display (SPI), amp (I2S), or the rotary encoders.

| PN532 | Pi Zero 2 W |
| --- | --- |
| 3.3V | 3.3 V rail (fed from pin 1) |
| GND | ground rail (fed from pin 6) |
| SDA | GPIO 2 / SDA (pin 3) |
| SCL | GPIO 3 / SCL (pin 5) |

The two rails are shared with the display and the knobs; see "Shared 3.3 V and ground rails" in the [install guide](raspberry-pi-zero-2w-install.md#shared-33-v-and-ground-rails).

NTAG213/215/216 stickers and cards work well. Only the card's UID is read, so any 13.56 MHz ISO14443A card works, including blank ones. Cards that present a different random ID each time (such as a phone's NFC wallet) cannot be used.

Where to buy the module and cards is in [hardware-links.md](hardware-links.md).

### Mounting

The printed v5 case has no mount for an NFC reader, but the [v1 front cover](../hardware/case/DESIGN-NOTES.md#front-cover-the-card-plate-and-the-nfc-reader) does. It has a card plate on its front (printed separately and glued and screwed on) that holds a credit-card-size (CR80) card such as the TimesKey NTAG215 cards (54 x 85 x 0.8 mm) against the cover, open-faced so the card's art shows, and, on its back, two screw posts and two plain pads that hold the common PN532 V3 module (about 43 x 41 mm) directly behind the card, so the reader reads the card through the cover. The module screws down through its own two mounting holes (about 3.35 mm wide, in two diagonal corners) with M2.5 x 6 mm screws and M2.5 washers into heat press inserts in the posts. It lies component side toward the case and its flat back toward the card, about 9 mm from the card's back, with the four I2C pads (`SCL`, `SDA`, `VCC`, `GND`) facing the Pi's side of the case and the mode switch where you can reach it with the cover off (set it to I2C before you fasten the board down). The speaker is on the other side of the case, so its magnet is far away. At this distance the reader should still read the card comfortably (a few centimetres is normal for this module), but nothing has been tried on real hardware: test the read distance before you close the case, and keep the reader away from the amplifier wiring. The hole positions come from a photo of one board: check them on yours before you press the inserts in. Stickers on metal will not read.

### If the reader drops out

The PN532 stretches the I2C clock, which the Raspberry Pi's I2C hardware handles badly. The installer slows the I2C bus to 10 kHz (`dtparam=i2c_arm_baudrate=10000`), Adafruit's first-line fix; nothing else in playBOX uses I2C. If you still see `Failed to detect PN532` or `Remote I/O error` in `journalctl -u playbox-display`, try 5000 or 1000 in `/boot/firmware/config.txt` and reboot. Adafruit's own Raspberry Pi guide goes further and wires the board's `P32` pin to a spare GPIO so the chip is woken without the stretched I2C write; playBOX does not use that wire yet.

## Setup

1. Run the installer (it enables I2C, installs `adafruit-circuitpython-pn532`, and creates `~/playbox-media`), then reboot.
2. Copy preloaded audio into `~/playbox-media` (for example `scp -r Bedtime playbox@playbox.local:playbox-media/`).
3. Open the setup page, go to the **Cards** tab, and turn on **NFC reader**.
4. On the Cards tab, open the sub-tab for what the card should play (see below), put the card in the slot (or tap it on the reader) and its ID fills in by itself, choose what it plays, and save. For the next card, just put it in the slot.

### The Cards tab

The Cards tab has a sub-tab for each kind of media, like the Manage media tab: **Audiobooks** (preloaded audio and Audiobookshelf books), **Games** and **Video**, each with the number of cards in it. A card is listed in the sub-tab of what it plays now. Each sub-tab shows its cards, with what each plays, and an **Add a card or change what one plays** form for that kind.

**Reassign a card without tapping it.** Press **Reassign** next to any card. A small form opens right under it with the card's name and what it plays now; change what it plays, from the same kind or any other (choose Preloaded audio, Audiobookshelf book, Music, Game on the TV or Video on the TV and the list below follows), and press **Reassign card**. The card keeps its ID, its name and its place in the list, and moves to the sub-tab of its new kind (the page opens on it). Nothing has to be held to the reader. This also fixes a card whose game, video or audio was removed: it says "(not on the player)" and you can point it at something else.

The add forms have a **Card** list too: choose a card you already have and its ID and name fill in (with a reminder of what it plays now, which saving replaces), or leave it on "New card" and tap one or type its ID. That is how **Make card** on the Manage media tab can point an existing card at a different item without a tap: it opens the right sub-tab with the item chosen, and you pick the card. **Remove** asks first.

Tapping a card that is already playing does nothing. Tapping a different card switches to it. A card with no assignment shows "Unknown card".

## Notes

- A card left in the slot (or on the reader) is reported once, when it appears. Taking the same card out and putting it back within four seconds counts as the same visit, so wait a moment first; a different card switches at once.
- A card remembers where it stopped. Tap it again and it carries on from there; once an item has been listened to all the way through it starts over. A card and the library entry for the same audio share their place.
- Saving an Audiobookshelf card on the Cards tab starts downloading that book straight away, so the card works offline. A card tapped before that download has finished does not fail: the screen keeps showing "Grabbing that book from the shelf..." until the book is stored, then it starts. See [offline.md](offline.md).
- Where an Audiobookshelf book stopped is also sent back to Audiobookshelf whenever the server can be reached.
- Downloads live in `~/playbox-media/.abs-downloads/<item id>/`. Remove a book in the Audiobooks section of the Manage media tab, or delete its folder, to force a fresh download.
- The reader polls for cards by itself. The PN532 chip is told once to look for a card every 0.3 s (`InAutoPoll`), switches its radio off between looks and tells the Pi only when it finds one; the Pi reads one status byte every quarter of a second. A card is noticed within about half a second. After two minutes with no card and no knob turned, the chip looks every 0.9 s and the Pi checks every half second, so a card laid on after a long idle can take up to about a second and a half to register; any knob turn, button, setup-page command or card goes back to the quick rate. The radio is put to sleep when the player shuts down. (Before 12 December 2026 the player asked the chip to wait for a card every 0.42 s; the chip kept scanning with its radio on in between, so the radio was on nearly all the time. `PLAYBOX_NFC_POLL=classic` in the display service's environment brings that way back.)
