# Hardware Links

These links are the parts used for the playBOX build. Quantities are for one player.

Links may change over time; equivalent parts should also work if they match the specs in the install guide and wiring tables.

## Electronics

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| Raspberry Pi Zero 2 W/WH | 1 | [Adafruit product 6008](https://www.adafruit.com/product/6008) | Use a WH board or add a soldered 40-pin header. |
| Waveshare 2.13 inch e-Paper HAT (V4), 250 x 122, black and white | 1 | [Amazon ASIN B0D22JJ18B](https://www.amazon.com/dp/B0D22JJ18B) (a 2-pack), or [Waveshare product 12915](https://www.waveshare.com/2.13inch-e-paper-hat.htm) | The display. Wire the HAT's 8-pin connector to the Pi; its 40-pin socket is not used. Waveshare's page lists a 20 cm "PH2.0 8 pin" cable in the box (check your pack; the connector is PH2.0, 2.0 mm pitch, if you need another); the display cable must be 20 cm or shorter, and the case needs about 15 cm. The display sits in the front cover ([case notes](../hardware/case/DESIGN-NOTES.md#front-cover-the-e-paper-display)). |
| KY-040 rotary encoder module | 2 | [Amazon ASIN B07T3672VK](https://www.amazon.com/dp/B07T3672VK) | One for the Select knob and one for the Volume knob. |
| MAX98357A I2S mono amplifier breakout | 1 | [Amazon ASIN B0GF67KXC3](https://www.amazon.com/dp/B0GF67KXC3?th=1) | Drives the internal speaker. [Adafruit product 3006](https://www.adafruit.com/product/3006) is the same chip. |
| Adafruit 5993 vertical USB-C breakout | 1 | [Adafruit product 5993](https://www.adafruit.com/product/5993) | Rear USB-C power port. Solder positive power to `VBUS` and negative power to `GND`; either duplicate pad row may be used. Leave all data pads disconnected. Adafruit specifies up to 1.5 A for this breakout arrangement. |
| Gikfun 2 inch 4 ohm 3 W full-range speaker (pack of 2) | 1 | [Amazon ASIN B01CHYIU26](https://www.amazon.com/dp/B01CHYIU26), also [gikfun.com](https://gikfun.com/products/gikfun-2-4ohm-3w-full-range-audio-speaker-stereo-woofer-loudspeaker-for-arduino-pack-of-2pcs) | Internal speaker for the v1 back case, which has four bosses on this speaker's 42 mm hole square ([case README](../hardware/case/DESIGN-NOTES.md#back-case-the-speaker)). One pack holds a spare. The v5 back case was drawn for a Visaton FRWS 5 - 4 Ohm ([Parts Express 292-7820](https://www.parts-express.com/Visaton-FRWS5-4-2-Full-Range-Speaker-4-Ohm-292-7820?quantity=1)); use that speaker only with the v5 back case. |
| Cross-connect wiring | 1 set | [Amazon ASIN B01EV70C78](https://www.amazon.com/dp/B01EV70C78?th=1) | Used for wiring between the Raspberry Pi and the display, encoders, amp, and USB-C board. |
| Screw-terminal blocks, 5 positions or more | 2 | Any | The 3.3 V rail and the ground rail ([install guide](raspberry-pi-zero-2w-install.md#shared-33-v-and-ground-rails)). Or solder the wires together and cover them with heat-shrink tubing. |

## For Troubleshooting (optional)

Not needed to run the player. With these you can plug a keyboard and a monitor into the Pi through the two openings in the top of the case (see [the install guide](raspberry-pi-zero-2w-install.md#plug-a-monitor-and-keyboard-into-the-pi)).

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| Micro-USB OTG adapter (micro-USB plug, USB-A socket) | 1 | Any | Goes in the smaller opening, onto the Pi's data port (the middle connector). Choose one with a short, slim body: the opening is 13 x 9 mm, which leaves 0.5 mm round a 12 x 8 mm moulding. |
| Mini-HDMI to HDMI cable (or a mini-HDMI to HDMI adapter) | 1 | Any | Goes in the larger opening, onto the Pi's mini-HDMI port. The opening is 18 x 12 mm, which leaves 0.5 mm round a 17 x 11 mm moulding. |

## For TV Mode (optional)

Only needed for games and videos on a TV; see [tv-mode.md](tv-mode.md). The mini-HDMI cable and the micro-USB OTG adapter are the same ones as in the troubleshooting table above.

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| TV or monitor with an HDMI input | 1 | Any | The picture and the sound for games and videos go to it. |
| USB or Bluetooth game controller | 1 or more | Any | Wired controllers go through the micro-USB OTG adapter; Bluetooth ones are paired from the player's menu. Xbox, PlayStation, 8BitDo and Switch Pro controllers are the kinds RetroArch recognises automatically; only an 8BitDo over Bluetooth has been tried with this player. |
| Small USB hub (optional) | 1 | Any | Only for two wired controllers at once: the Pi has just the one data port. It plugs onto the OTG adapter outside the case. |

## NFC Reader

Only needed for the NFC card feature; see [nfc-cards.md](nfc-cards.md) for wiring and setup.

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| PN532 NFC/RFID breakout (v1.6) | 1 | [Adafruit product 364](https://www.adafruit.com/product/364) | Set the mode switches to `SEL0 = ON`, `SEL1 = OFF` for I2C. Other PN532 boards that can run in I2C mode should also work. |
| NTAG213 (or NTAG215/216) cards, stickers, or tags | 1 per audio item | [Amazon search: NTAG213 cards](https://www.amazon.com/s?k=ntag213+nfc+cards), [ABC RFID stickers](https://www.abcrfid.com/product/13-56mhz-ntag213-wet-inlay-thin-tag-blank-adhesive-sticker/), [Adafruit 4032 (single sticker)](https://www.adafruit.com/product/4032) | Multi-packs are far cheaper than single stickers. Check the chip type in the listing (some mix NTAG213 and NTAG215); any 13.56 MHz ISO14443A tag works. Avoid sticking them on metal. The [v1 front cover's](../hardware/case/DESIGN-NOTES.md#front-cover-the-card-plate-and-the-nfc-reader) card slot was made for credit-card-size cards such as the [TimesKey NTAG215 blank cards](https://www.amazon.com/dp/B075CL5HGP) (54 x 85 x 0.8 mm); any credit-card-size (CR80) card up to 0.9 mm thick fits. Blank white ones can be printed or covered with your own art. |
| Hookup wire | 4 | Same cross-connect wiring as above | 3.3 V, GND, SDA, SCL. |

## Battery: PowerBoost (the build that works today)

Only needed to run from a battery; see [battery.md](battery.md). A plain USB power bank needs none of this.

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| LiPo charger and 5 V boost | 1 | [Adafruit PowerBoost 1000C, product 2465](https://www.adafruit.com/product/2465) | 5.2 V at up to 1 A with load sharing. Its `LBO` pin tells the player when the battery is low ([battery.md](battery.md#2-lipo-battery-with-a-low-battery-signal)). Also sold by PiShop.us, Pimoroni, Micro Center and Jameco. |
| On/off button: DMWD 12 mm latching push button (raised round head, aluminium, normally open, cable already soldered on, no LED; sold in packs of 5) | 1 | [Amazon B0C2GBN5MX](https://www.amazon.com/dp/B0C2GBN5MX) | Goes in the 12.2 mm hole in the top of the v1 case, between the knobs, held by its own nut. Its wires go straight to the PowerBoost's `EN` and `GND` pads: pushed in is off, popped out is on ([battery.md](battery.md#the-power-switch)). |
| Small-signal diode (1N4148, BAT54 or similar) | 1 | Any | Goes in the wire from the PowerBoost's `LBO` pin to the Pi, so the battery's voltage never reaches the Pi pin ([battery.md](battery.md#2-lipo-battery-with-a-low-battery-signal)). |
| Optional real power-off: soft-latch power switch, Pololu Mini Pushbutton Power Switch with Reverse Voltage Protection, LV | 1 | [Pololu #2808](https://www.pololu.com/product/2808) | US$4.95 when checked; Pololu lists it as rationed with backorders allowed. Cuts the PowerBoost's output when the Pi has powered off ([battery.md](battery.md#a-real-power-off-optional)). Needs a 10 k resistor and a momentary push button (the same 12 mm size fits the top-wall hole) as well. |
| Optional: MAX17048 fuel gauge breakout | 1 | [Adafruit product 5580](https://www.adafruit.com/product/5580) | Only if you want a battery percentage. 1S LiPo/LiIon gauge on I2C (address 0x36); any MAX17040/17043/17048 board works. The v1 case has no tray for it; tape it against the right-hand wall ([battery.md](battery.md#3-lipo-battery-with-a-fuel-gauge-optional)). |
| All-in-one alternative (needs a code change) | 1 | [DFRobot UPS HAT for Pi Zero](https://www.dfrobot.com/product-1932.html) | MAX17043 gauge, 5 V up to 2 A, battery not included. Plugs onto the 40-pin header and takes power through a micro-USB socket. Its gauge is read at I2C address 0x10 through the board's own microcontroller, so this software cannot read it as it is; see [battery.md](battery.md#3-lipo-battery-with-a-fuel-gauge-optional). |
| 1S 3.7 V LiPo battery | 1 | [Adafruit product 328, 2500 mAh](https://www.adafruit.com/product/328) | 2-pin JST-PH (fits the PowerBoost) with a built-in protection circuit. Any reputable cell with a matching connector and a protection circuit works. |
| USB power meter | 1 | Any | Optional; shows the real current the player draws. |

## Battery: Witty Pi (the next version, not built yet)

The Witty Pi takes the place of the PowerBoost, the low-battery diode and the latching button. Everything else in the electronics and NFC tables stays the same. The wiring is in [witty-pi-wiring.md](witty-pi-wiring.md). The v2b case has a mount for it ([building guide](case-build-guide-v2.md)); the v1 and v2a cases are for the PowerBoost. **Nobody has built this yet, and the v2b case as it is now has not been printed.**

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| Witty Pi 4 L3V7 power board | 1 | [Adafruit product 5705](https://www.adafruit.com/product/5705) | Charger, 5 V boost, clock and power switch in one. A power-off really cuts the power, and one button starts the player and shuts it down cleanly. |
| 1S 3.7 V LiPo battery | 1 | [Adafruit product 328, 2500 mAh](https://www.adafruit.com/product/328) | The same cell as above. Check the plug's polarity against the marks on the board. |
| Momentary push button, 12 mm, normally open | 1 | Any | Not a latching one. Soldered to the board's `SWITCH` and `GND` pads. |
| Male-to-female jumper leads, under 10 cm if you can | 8 | Any | Between the Witty Pi's socket and the Pi's header: 5 V, two grounds, I2C (2), the button, and the two signals that say the Pi is up or has shut down. Use 22 to 24 AWG for 5 V and ground. |
| 4.7 k resistor | 2 | Any | Only if the card reader does not answer on its own bus (pins 15 and 13); some reader boards need pull-ups. |

## Case Hardware

This table is for the v1 case. The smaller v2 case needs no inserts and no glue; its screws are listed in its building guides, [v2b](case-build-guide-v2.md#what-you-need) for the Witty Pi and [v2a](case-build-guide-v2a.md#what-you-need) for the PowerBoost.

| Part | Qty | Link | Notes |
| --- | ---: | --- | --- |
| Polyurethane adhesive feet | 4 | [Amazon ASIN B074PXV3D8](https://www.amazon.com/dp/B074PXV3D8?th=1) | Install in the bottom foot indents shown in the case diagram. |
| M2.5 heat press threaded inserts | 26 | Source from your preferred hardware supplier | Install in the highlighted component mounting holes. Two of them are for the PowerBoost's posts (battery build only), two for the NFC reader's posts (NFC build only) and four for the v1 cover's corner screws (in the back case's corner bosses). The [case building guide](case-build-guide.md) maps where each one goes. |
| M2.5x5 mm screws | 20 | Source from your preferred hardware supplier | Used for mounting components into the heat press inserts. The PowerBoost's two mounting holes are only 2.5 mm (about 2.4 mm after plating), so an M2.5 screw may not pass through them: try one, and if it does not fit use M2 screws, or hold the board on its posts with hot glue or foam tape ([case notes](../hardware/case/DESIGN-NOTES.md#back-case-battery-and-powerboost)). |
| M2.5x6 mm screws | 2 | Source from your preferred hardware supplier | For the NFC reader's two posts: they have to reach through the 1.6 mm board and a washer into the insert. |
| M2.5x14 mm screws, button or pan head (no more than 5 mm across) | 2 | Source from your preferred hardware supplier | The v1 cover's two left-hand corner screws, into inserts in the back case. 16 mm screws also fit. |
| M2.5x16 mm screws, button or pan head (no more than 5 mm across) | 2 | Source from your preferred hardware supplier | The v1 cover's two right-hand corner screws, through the card plate and the cover into inserts in the back case. |
| CA (super) glue | a few drops | Any | Glues the v1 card plate's two pins into the cover. |
| M2.5 flat washers, about 5 mm across | 2 | Any | One under each reader screw head, over the pad ring around the module's 3.35 mm holes. |
| M3 flat washers, about 7 mm across | 4 | Any | One under each speaker screw head: the Gikfun's plate has 5.4 mm holes, wider than an M2.5 screw head. |
| Printed case front, back, and knobs | 1 set | [Case STL files](../hardware/case/) | The three v1 parts (back case, front cover and card plate), the three v2a parts or the three v2b parts, print-ready in [hardware/case/print](../hardware/case/print/), and two knobs. The [case README](../hardware/case/README.md) says which files have been printed. |

## Availability Notes

Checked October 22, 2026. Stock changes quickly, so treat these as a starting point.

- **The Raspberry Pi Zero 2 W is the hard part right now.** It was out of stock at Adafruit (6008 with header $19.80, 5291 without $19.05), [SparkFun](https://www.sparkfun.com/raspberry-pi-zero-2-w-with-headers.html) (with headers $20.70, limit one per customer) and [CanaKit](https://www.canakit.com/raspberry-pi-zero-2-w.html) (board $16.35, with header $19.60, both sold out). [Pimoroni](https://shop.pimoroni.com/en-us/products/raspberry-pi-zero-2-w) listed it as a pre-order. [Central Computer](https://www.centralcomputer.com/raspberry-pi-zero-ready-to-go-bundle.html) lists a bundle from $19.99 but showed "Unavailable Online", so its stock is unclear. PiShop.us and Micro Center blocked automated checks, so they were not checked. Use the "Notify me" sign-ups, watch [rpilocator.com](https://rpilocator.com/), and ask Micro Center about in-store stock. Raspberry Pi says the board stays in production until at least January 2030, so this is a supply gap, not a discontinuation. A plain Zero 2 W works if you solder on a 40-pin header.
- **In stock at Adafruit:** PN532 NFC reader (364, $39.95), USB-C breakout (5993, $2.95), MAX17048 fuel gauge (5580, $5.95), PowerBoost 1000C (2465, $19.95, back in stock), 2500 mAh LiPo (328, $14.95), and the MAX98357A amplifier (3006, $5.95).
- **Speaker:** gikfun.com listed the Gikfun 2 inch pack of two at $11.98 (marked down from $12.98) on November 26, 2026; Amazon blocks automated reads, so its listing and price were not checked (its measurement table was copied by hand). For the v5 case's Visaton FRWS 5, the Parts Express page did not load for me, so its stock is unconfirmed. Make sure you buy the **4 ohm** version; DigiKey's FRWS 5 listing is the 8 ohm one. European suppliers such as Rapid Electronics and RS also carry the 4 ohm part.
- The Amazon links, the DFRobot UPS HAT stock, and the other retailers' stock were not checked.

## Common Build Supplies

- 16 GB or larger microSD card.
- Regulated 5 V power supply rated for at least 2 A; 2.5 A is also suitable. The specified Adafruit 5993 remains limited to the 1.5 A arrangement described in the install guide.
- Cross-connect wires or soldered hookup wire.
- Soldering tools if using a Raspberry Pi Zero 2 W without a pre-soldered header.

See the [Raspberry Pi Zero 2 W install guide](raspberry-pi-zero-2w-install.md) for wiring tables and setup steps.
