# Building the v1 case

This guide puts the playBOX v1 case together (it was called v7 until 31 December 2026): printing it, pressing in the heat-set inserts, and fitting every part in an order that works. The wiring itself (which wire goes to which pin) is in the [install guide](raspberry-pi-zero-2w-install.md#wire-the-hardware), and every size and clearance is in the [case notes](../hardware/case/README.md). This guide links to both rather than repeat them.

For the smaller v2 case, which needs no heat-set inserts, see [Building the v2 case](case-build-guide-v2.md).

One v1 player has been built and is in use. It was printed from the early December 2026 files in [v1-as-printed](../hardware/case/print/v1-as-printed/). The files below have small fixes made since then (thicker knob posts, more room for the battery's lead and the display's cable) that have not been printed, so treat your build as a test fit. The section [Not tried yet](#not-tried-yet) lists what to check.

## What you need

Printed parts:

| Part | File | How it prints |
| --- | --- | --- |
| Back case | [hardware/case/print/playbox-v1-back-case.stl](../hardware/case/print/playbox-v1-back-case.stl) | on its back wall, no supports |
| Front cover | [hardware/case/print/playbox-v1-front-cover.stl](../hardware/case/print/playbox-v1-front-cover.stl) | on its outside face, no supports |
| Card plate | [hardware/case/print/playbox-v1-card-plate.stl](../hardware/case/print/playbox-v1-card-plate.stl) | on its front face, pins up, no supports |
| Two knobs | [hardware/case/stl/playbox-case-knob-v5.stl](../hardware/case/stl/playbox-case-knob-v5.stl), printed twice | as v5 |

Print with at least three perimeters, so each insert has solid plastic round it. The case notes' [Printing the v1 case](../hardware/case/DESIGN-NOTES.md#printing-the-v1-case) has more.

Fasteners and supplies (the [parts list](hardware-links.md#case-hardware) has links):

| Item | How many | Where |
| --- | ---: | --- |
| M2.5 heat-set inserts, about 4 mm long and about 3.5 mm across the knurl | 26 | everywhere below (two of them may need to be M2, see the PowerBoost) |
| M2.5 x 5 mm screws | 20 | the Pi 4, the amp 2, the speaker 4, the PowerBoost 2, the USB-C board 4, the two knobs' encoder boards 4 |
| M2.5 x 6 mm screws | 2 | the NFC reader |
| M2.5 x 14 mm screws, button or pan head | 2 | the cover's two left-hand corners |
| M2.5 x 16 mm screws, button or pan head | 2 | the cover's two right-hand corners, through the card plate |
| M2.5 flat washers, about 5 mm across | 2 | under the NFC reader's screw heads |
| M3 flat washers, about 7 mm across | 4 | under the speaker's screw heads |
| CA (super) glue | a few drops | the card plate's two pins |
| Hot glue | a little | the e-paper display's bottom edge |
| Foam or hot glue | a little | sealing the wire slot in the speaker chamber's wall |
| Adhesive feet, 13 mm | 4 | the four round recesses under the case |

Tools: a soldering iron with a heat-set insert tip (a plain conical tip works too), set to about 220 °C for PLA or 240 °C for PETG; something flat and metal to press each insert level; small screwdrivers for M2.5 screws; a hobby knife; a multimeter.

## 1. Check the prints

Before fitting anything:

- Hold your micro-USB adapter and mini-HDMI plug against the two openings in the top of the back case (13 x 9 mm and 18 x 12 mm). They leave only 0.5 mm round the plug sizes the design assumes, so a bulkier plug will not go in; see [the Pi and its openings](../hardware/case/DESIGN-NOTES.md#back-case-the-pi-and-its-openings).
- Try the power button in its 12.2 mm hole in the top. If it is tight, open the hole with a 12 mm drill.
- Slide the e-paper display into its holder on the inside of the cover: it should lie flat against the plate, with the ribbon folded round its end sitting in the gap in that end wall.
- Slide an NFC card into the card plate's channel from the top. It should slide in freely and stand on the channel's bottom wall, and the lips should hold it at the sides.
- Clean off any strings inside the insert holes with the hobby knife.

## 2. The heat-set inserts

Every insert in the case is the same size, **M2.5**. The holes are 3.0 mm wide, or 3.1 mm in the posts copied from v5 (the Pi's and the knobs'), and 4.5 mm deep, except the four corner bosses, which are 6.5 mm deep so the cover screws' tips have room. An insert about 4 mm long and about 3.5 mm across its knurl suits them all. If yours are 4 mm or more across the knurl, the holes are too small for them: drill the holes out to suit, or the hole size can be raised in the case model (`insert_d`).

**The one possible exception is the PowerBoost (inserts 11 and 12).** Its mounting holes are about 2.4 mm after plating, so an M2.5 screw may not pass through them. Try an M2.5 screw in the bare board before pressing these two inserts. If it will not go through, use M2 inserts there (one about 3.2 mm across the knurl suits the same 3.0 mm hole) and M2 x 5 mm screws.

![Where each heat-set insert goes: the back case seen from the front, and the cover seen from behind](assets/case-insert-map.svg)

| No. | Where | Hole | Insert goes in from | Later holds | Screw |
| --- | --- | --- | --- | --- | --- |
| 1-4 | the Pi's four posts, upper left, at the bottom of the case | 3.1 x 4.5 mm | the front (case on its back) | Raspberry Pi Zero 2 WH | M2.5 x 5 |
| 5-6 | the amp's two posts, inside the speaker chamber, at the bottom | 3.0 x 4.5 mm | the front | MAX98357A amp | M2.5 x 5 |
| 7-10 | the speaker's four bosses, near the front of the speaker chamber | 3.0 x 4.5 mm | the front | Gikfun 2 inch speaker | M2.5 x 5, with an M3 washer |
| 11-12 | the PowerBoost's two posts, at the bottom | 3.0 x 4.5 mm | the front | PowerBoost 1000C | M2.5 x 5 (or M2, above) |
| 13-16 | the USB-C board's four posts, lower right, at the bottom | 3.0 x 4.5 mm | the front | Adafruit 5993 | M2.5 x 5 |
| 17-18 | the Select knob's two posts (8 mm round), under the top wall | 3.1 (17) and 3.0 (18) x 4.5 mm | **below** (case on its top) | KY-040 encoder board | M2.5 x 5 |
| 19-20 | the Volume knob's two posts (8 mm round), under the top wall | 3.1 (19) and 3.0 (20) x 4.5 mm | **below** (case on its top) | KY-040 encoder board | M2.5 x 5 |
| 21-24 | the four corner bosses, near the front | 3.0 x 6.5 mm | the front | the cover | 14 mm on the left (21, 23), 16 mm on the right (22, 24) |
| 25-26 | the NFC reader's two posts, on the inside of the cover | 3.0 x 4.5 mm | the inside of the cover (cover face down) | PN532 NFC reader | M2.5 x 6, with an M2.5 washer |

The knob posts (17-20) are 8 mm round since 16 December. They were 7 mm, and on the first build one insert pulled out of a 7 mm post when its screw went in. A back case printed before then has the 7 mm posts: press those inserts slowly, let them cool before driving the screw, and don't overtighten.

The posts at the bottom of the case (1-6 and 11-16) are about 65 mm down from the open front, so the iron has to reach in; the speaker's bosses and the corner bosses are within about 12 mm of the front. The knobs' posts hang from the top wall with their holes facing down, so for those four stand the case on its top, with the open front toward you, and press them in with the iron pointing at the top wall.

Pressing an insert:

1. Lay the part so the hole faces straight up.
2. Set the insert on the hole, small end down, and put the hot tip into it.
3. Let it sink under light pressure, keeping the iron straight. Stop when the insert is about 0.5 mm proud of the post.
4. Take the iron away and at once press the insert flush with the flat metal piece. Hold it for a few seconds while it sets.
5. Check that it went in straight; a screw should start easily.

Do all 24 in the back case and the 2 in the cover before fitting any part: they cannot be pressed once the parts are in the way.

## 3. The back case

The order matters in two places: the battery cannot come out once the PowerBoost is over it, and the amp goes in before the speaker, because the speaker's magnet leaves no room for a screwdriver over the amp's terminal block.

1. **Feet.** Stick the four feet into the round recesses under the case.
2. **Power button** (battery build). Take its nut off, feed its cable down through the hole in the top, push the button in until its head sits on the top, and tighten the nut from inside. See [the power button](../hardware/case/DESIGN-NOTES.md#top-wall-the-power-button).
3. **Battery** (battery build). Lower it straight down onto the bottom wall, label up, its left side against the speaker chamber's wall, its lead at the right-hand end, between the three corner brackets. The bay is 1 mm longer than the cell, so the lead can run along that end. See [battery and PowerBoost](../hardware/case/DESIGN-NOTES.md#back-case-battery-and-powerboost).
4. **USB-C board.** Stand it on its side on posts 13-16 with its receptacle pushed into the slot in the back wall, and fasten it with four M2.5 x 5 mm screws. See [the USB-C board](../hardware/case/DESIGN-NOTES.md#back-case-the-usb-c-board).
5. **PowerBoost** (battery build). Lay it on posts 11 and 12 and the plain support, component side toward you, pad row at the top and JST socket at the bottom, and fasten it with two screws. Plug the battery into its JST socket (check the polarity first), and wire it as [battery.md](battery.md) and the install guide describe: the USB-C board to its `USB` and `GND` pads, the button to `EN` and `GND`, and its `5V` wire to the Pi's pin 2 (see the [wiring runs](../hardware/case/DESIGN-NOTES.md#wiring-runs)).
6. **Amp.** Screw the speaker's two wires into its terminal block first. Then fasten it on posts 5 and 6, header edge up and terminal block down, with two screws. Plug the five wires onto its header and pass their other ends through the slot in the wall above the speaker chamber. See [the amplifier and the divider slot](../hardware/case/DESIGN-NOTES.md#back-case-the-amplifier-and-the-divider-slot).
7. **Speaker.** Solder its wires to its lugs if they are not already on. Lower it straight in, face toward the front, its plate into the relief under the wall above it, onto bosses 7-10, and fasten it with four M2.5 x 5 mm screws, each with an M3 washer. See [the speaker](../hardware/case/DESIGN-NOTES.md#back-case-the-speaker).
8. **Pi.** Fasten it on posts 1-4 turned round from v5: its header along the lower edge, its USB and HDMI ports facing the top wall, its microSD card toward the right. Use four M2.5 x 5 mm screws. Plug the amp's five wires onto its header. See [the Pi and its openings](../hardware/case/DESIGN-NOTES.md#back-case-the-pi-and-its-openings).
9. **Knobs.** Fasten each KY-040 board on its two posts under the top wall (17-18 Select, on the left; 19-20 Volume, on the right) with two M2.5 x 5 mm screws, its shaft up through the hole in the top. Push a printed knob onto each shaft. Some KY-040 boards have holes 13.75 mm apart instead of the 17 mm these posts expect; check yours.
10. **Wiring.** Wire the rest to the Pi's header as the [install guide](raspberry-pi-zero-2w-install.md#wire-the-hardware) shows, then seal the slot above the speaker chamber with foam or hot glue.

## 4. The front cover

Lay the cover face down on a soft cloth for these.

1. **NFC reader.** Set its two mode switches to I2C. Lay it on its two posts (25 and 26) and two plain pads, flat back toward the cover and its four I2C pads toward the Pi's side. Fasten it with two M2.5 x 6 mm screws and M2.5 washers, and solder its four wires. See [the card plate and the NFC reader](../hardware/case/DESIGN-NOTES.md#front-cover-the-card-plate-and-the-nfc-reader).
2. **E-paper display.** Slide it into its holder from the bottom edge, glass toward the cover, until it meets the stop; the ribbon folded round its end goes through the gap in the middle of that end wall. Run a small bead of hot glue along its bottom edge and plug in its cable. See [the e-paper display](../hardware/case/DESIGN-NOTES.md#front-cover-the-e-paper-display).
3. **Card plate.** Turn the cover face up. Put a drop of CA glue in each of the two small pin holes near its middle, and press the card plate's two pins into them, so that the plate's two screw holes sit over the cover's right-hand corner holes. Let the glue set, then check that a card still slides in. (To change the plate on a finished player: undo the cover's two right-hand screws, then work a thin blade in behind the plate's left-hand edge, near the two pins, until the glue lets go. Clear old glue or a broken pin out of the two holes, 3.3 mm wide and only 2.2 mm deep, with a 3 mm drill turned by hand; do not go deeper, because the cover is 3 mm thick there. Glue in the new plate the same way. Since 31 December its slot has a mouth twice as deep, so a card is easier to start.)

There is no power LED to fit. In the battery build the PowerBoost's own LEDs show the power state. The small hole under the card plate sits in front of the PowerBoost's red `LOW` LED, which lights when the battery runs low.

## 5. Close the case

1. Test everything first: the display, both knobs, the speaker, the NFC reader, Wi-Fi and playback (the install guide's First Boot section).
2. Tuck the wires away from the four corners and the edges, so none can be pinched.
3. Lower the cover straight on, the card plate on the right as seen from the front.
4. Start all four screws by hand, two 14 mm ones on the left and two 16 mm ones through the card plate on the right, then tighten them in turn until the cover sits on the case's edge all round. Do not overtighten: the inserts are in plastic.

To open it again, undo the four screws and lift the cover straight off; the reader and the display stay on the cover, so lift it gently or unplug their cables.

## Not tried yet

The guide follows the case model. These numbers were assumed, and have not been measured on the finished build:

- the insert size: 4 mm long and about 3.5 mm across the knurl is assumed (the holes are 3.0 and 3.1 mm wide);
- whether an M2.5 screw passes through the PowerBoost's plated holes;
- the KY-040 boards' hole spacing (17 mm assumed);
- the cable plugs' sizes in the top openings;
- the power button's sizes, which come from search results, not a drawing;
- how well a card reads through the cover (it sits about 9 mm from the reader).

The [case notes](../hardware/case/README.md) say where each of these numbers came from.
