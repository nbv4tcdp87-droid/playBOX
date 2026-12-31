# Building the v2 case

The v2 case holds the same parts as the [v1 case](case-build-guide.md) in about 60% of the space, and goes together with no heat-set inserts and no glue. This guide builds **v2b**, the layout the builder chose on 15 December 2026: every board is fitted in the back shell, and the front plate carries only the e-paper display and one small light. Since 29 December v2b holds the **Witty Pi 4 L3V7** power board in place of the PowerBoost 1000C. The version for the PowerBoost is now called **v2a** and has [its own guide](case-build-guide-v2a.md). It covers printing, fitting every part and closing. Which wire goes to which pin is in two places: the power board, the battery, the button and the card reader in [Witty Pi 4 L3V7 wiring](witty-pi-wiring.md), and the display, the knobs and the amp in the [install guide](raspberry-pi-zero-2w-install.md#wire-the-hardware). The model and its notes are in [hardware/case/](../hardware/case/DESIGN-NOTES.md#v2-a-smaller-case-that-needs-no-inserts).

It is written from the case model. An early v2b print led to some of the fixes, but the case as it is now has not been printed or built, and nobody has run this power board in a player yet, so treat the first build as a test fit. The section [Not tried yet](#not-tried-yet) lists what to check.

![The v1 case (left) and the v2 case (right) at the same scale, each with its card plate in blue](../hardware/case/images/case-v2-vs-v1.jpg)

## What changed from v1

| | v1 | v2 (v2b layout) |
| --- | --- | --- |
| Outside size (with the card plate) | 170 x 100 x 80.4 mm, 1.37 litres | 132 x 101 x 62.4 mm, and a 7 mm wide card pocket on the left side: 0.85 litres (62%) |
| Plastic in the three printed parts | 251.0 cm³ | 157.7 cm³ (63%) |
| Heat-set inserts | 26, some pressed 65 mm down inside the case and four upside down | none: every screw cuts its own thread in a plain pilot hole |
| Screws | 26, in four lengths | 22: seventeen M2.5 x 6, five M2.5 x 10 |
| Glue | CA glue on the card plate's pins, hot glue on the display, foam or glue in the speaker chamber's wire slot | none |
| What hangs on wires when the case is open | the display and the reader on the cover | the display on its 8-pin cable, and the power light on two thin wires |
| Fitting order | the battery before the PowerBoost, the amp before the speaker, the amp's wires through the slot before the Pi | back to front: the boards on the back wall before the speaker and the reader in front of them |
| How deep you reach | posts 65 mm down from the open front | about 52 mm at most |
| Room for the wires | | 15 mm clear in front of the Pi's header plugs, 13 mm in front of the Witty Pi's and the USB-C board's, 8 mm in front of the amp's; the knob boards' wires bend up into the space in front of their plugs, 8.5 mm deep and 10 mm tall; the display's cable has 13.7 mm above the board for its plug and bend |
| Room for the screwdriver | | every screw can be reached straight on with the parts behind it fitted; the knob boards' screws, driven up from below, have 45 mm of clear room under them, enough for a short driver |

What stays the same: the card slides into a card plate on the front, the e-paper display shows through a window above the speaker grille, the two knobs and the power button are on the top, the USB-C charging port is on the back, and the Pi's USB and HDMI ports can be reached through two openings in the top.

![The v2 case closed, with a card in its slot, the knobs and the power button on top](../hardware/case/images/case-v2-outside.jpg)

What is different to use: the power button is between the two knobs, toward the front. The knobs are 32 mm apart, not 35, and further back on the top. One small hole in the front, centred below the card, glows while the player is on. The light is a small LED lying behind the front plate, to one side of the hole: you see the plastic it lights, never the LED. The power button is now one you press and let go; it no longer stays in. The battery stands against the right-hand wall, opposite the speaker, so the player is balanced.

**The card in the slot** is held by a spring: a thin arm cut into the card plate's right-hand strip presses on the card's edge. Push the card down past a light resistance, and pull it straight up to take it out.

**Spare cards**, one to three of them, stand on end in a pocket on the left side. A springy leaf inside it presses them flat against the case, so one card is held as well as three. Push them down between the leaf and the case; about 48 mm of each card stands above the pocket to grip.

![The empty case: the pocket with its leaf spring on the left side, and the spring arm in the card plate's right-hand strip](../hardware/case/images/case-v2-card-springs.jpg)

## What you need

Printed parts (files in [hardware/case/print/](../hardware/case/print/), each already turned the way it prints):

| Part | File | How it prints |
| --- | --- | --- |
| Back shell | [playbox-v2b-back-shell.stl](../hardware/case/print/playbox-v2b-back-shell.stl) | on its back wall, open side up, no supports (139 x 101 mm, 60 mm tall) |
| Front plate | [playbox-v2b-front-plate.stl](../hardware/case/print/playbox-v2b-front-plate.stl) | on its outside face, no supports (9.5 mm tall) |
| Card plate | [playbox-v2b-card-plate.stl](../hardware/case/print/playbox-v2b-card-plate.stl) | on its front face, its peg pointing up, no supports (8.4 mm tall) |
| Two knobs | the ones you bought (the knob holes are 5/8 in, 15.9 mm), or [playbox-case-knob-v5.stl](../hardware/case/stl/playbox-case-knob-v5.stl) printed twice | |

The `playbox-v2a-*` files in the same folder are the version for the PowerBoost 1000C. Do not mix their back shells and front plates with v2b's. (Either card plate fits both. v2b's has a deeper mouth at the top of the slot, open to the front, which makes a card easier to start.)

Print with at least three perimeters (four is better), so every screw has solid plastic to cut its thread in. PETG is the better choice, because two parts of the case are now springs: PLA is more brittle and loses its spring sooner when it is kept bent. The longest bridges are the two port openings in the top (13 and 18 mm) and the card pocket's front lip (5 mm); the only overhangs are small 45-degree slopes and 1 mm lips.

Fasteners and supplies:

| Item | How many | Where |
| --- | ---: | --- |
| M2.5 x 6 mm screws, pan head | 17 | the two knob boards 4, the Pi 2, the Witty Pi 2, the USB-C board 2, the amp 1, the NFC reader 2, the speaker 3, the top of the card plate's left-hand strip 1 |
| M2.5 x 10 mm screws, button or pan head | 5 | the four corners of the case, and the card plate's lower left-hand corner |
| M3 flat washers, about 7 mm across | 3 | under the speaker's screw heads |
| M2.5 flat washers, about 5 mm across | 2 | under the NFC reader's screw heads |
| Adhesive feet, 13 mm | 4 | the four round recesses under the case |
| Momentary push button, 12 mm | 1 | the power button. Not the latching one the PowerBoost needed: this one must spring back |
| Male-to-female jumper leads, about 10 cm | 8 | from the Witty Pi's socket to the Pi's header |
| 3 mm LED, diffused, any colour, and a 1 kΩ resistor | 1 each | the power light behind the small hole in the front. The PowerBoost had a light of its own there; the Witty Pi's are out of sight. You can leave it out: the hole then stays dark |

Tools: a small Phillips or hex driver to suit your screws, and a short one (45 mm or less from tip to end, such as a bit in a finger driver) for the knob boards; a soldering iron for the power wires; a hobby knife; a multimeter.

**Screws into plastic.** Every hole a screw goes into is a 2.2 mm pilot hole. The first time, drive the screw in slowly and straight: it cuts its own thread. Stop as soon as the part is held; one more firm quarter turn strips the thread. To take a screw out and put it back, turn it backwards first until you feel it drop into its thread. If a thread does strip, a drop of CA glue in the hole, left to set, gives it a new one.

## 1. Check the prints

- Hold your micro-USB adapter and mini-HDMI plug against the two openings in the top (13 x 9 and 18 x 12 mm, the same as v1). They leave 0.5 mm round the plug sizes the design assumes.
- Try the power button in its 12.2 mm hole and your knobs on the 5/8 in holes. If the button's hole is tight, open it with a 12 mm drill.
- Free the two springs if their first layers have stuck to what is beside them: run a thin blade down the slot behind the card plate's arm, and between the pocket's leaf and the case (0.4 mm apart at the narrowest). Each should move with a light push of a finger.
- Slide an NFC card into the card plate's channel from the top, with the plate face down on the table and a finger on the card to keep it flat: it should go in freely at first, then push the spring arm aside, and stay put when you let go.
- Clean any strings out of the pilot holes and the port openings with the hobby knife.

## 2. The back shell

Lay the shell on its back, open side up, with the top wall (the one with the knob holes) away from you. Work from the back wall forward: the boards on the back wall first, then the speaker and the reader, which stand in front of them.

![The boards on the back wall, with the speaker and the reader left out: the Pi top left, the knob boards and the power button top right with the amp under them, the USB-C board under the amp, the Witty Pi along the bottom, the battery on edge against the right-hand wall](../hardware/case/images/case-v2-boards.jpg)

![The same with the speaker, lower left, and the NFC reader, right, in place](../hardware/case/images/case-v2-inside.jpg)

1. **Feet.** Stick the four feet into the round recesses under the case.
2. **Power button.** Use a momentary one. Take its nut off, feed its wires in through the hole between the two knob holes, push the button in until its head sits on the top, and tighten the nut from inside. The power sign is cut into the top in front of it.
3. **Knob boards.** Each KY-040 hangs under the top wall from a hanger with two posts, each with a pilot hole. Put its shaft up through the knob hole (5/8 in), with its 5-pin header toward the open front, and fasten it with two M2.5 x 6 screws driven up from below, with the short driver. Select is the left knob, with the check mark cut into the top in front of it, and Volume the right one, with the speaker. Push a knob onto each shaft. The two holes are 16.9 mm apart and 8.3 mm to the left of the shaft, as v5's and v1's posts were; some KY-040 boards have holes 13.75 mm apart instead, so check yours.
4. **Pi.** Its component side faces you, its USB and HDMI ports face the top wall and its header runs along its lower edge, as in v1. Lay it on its four posts, so the pins on two of them go through its upper-left and lower-right holes, and fasten its upper-right and lower-left holes with M2.5 x 6 screws. Nothing stands in front of its header, so the jumper wires can bend away from their plugs. Its microSD card is at its right-hand end; to change the card later, use tweezers, because the Select knob's board is close beside it.
5. **USB-C board.** It lies on its side on the back wall, low on the right, **component side down**, its `VBUS` and `GND` pads at the right-hand end. If you use jumper wires, first solder its header pins on so they stand up from the side that will face you. Push its receptacle into the slot in the back wall, so its two pins go through two of its holes, and fasten the other two with M2.5 x 6 screws. In front of it there is room for a plug standing straight on its pin and 13 mm for its wire to bend.
6. **Amp.** On the back wall above the USB-C board, component side up (toward you), header along its top edge and terminal block at the bottom. Lay it on its two posts, the pin through its left-hand hole, and fasten the right-hand one with an M2.5 x 6 screw (before the reader, which covers it). Leave its speaker terminals open for now.
7. **Battery.** It stands on edge against the right-hand wall. Slide it into its bay from the open front, between the wall and the bay's inner wall, until it stands against the back wall on the bay's shelf, its lead at the top, where the bay leaves 1.5 mm for it. When the case is closed, a pad on the front plate stops just short of its front edge, so it cannot slide out.
8. **Witty Pi.** It lies flat along the bottom of the back wall, **component side up** (toward you), its 40-pin socket along the top edge and its battery socket at the right-hand end.
   - *On the table, first:* find pin 1 with a meter as the [wiring page](witty-pi-wiring.md#find-pin-1-first) shows, and try the board alone with the battery (its first test, step 2). Unplug the battery again. Solder two wires to the `5V` and `GND` pads on its back for the USB-C board (about 8 cm, with jumper plugs on their other ends), two to `SWITCH` and `GND` in its row of seven pads for the button (about 13 cm), and two to `VOUT` and `CATHODE` for the power light (about 15 cm).
   - *Into the case:* tilt the board and put its left-hand end in first (the end with the tiny side switch), past the speaker's lower right block. With its right-hand end still at the case's open front, push the eight leads into its socket and onto the Pi's header, and last of all the battery's plug into its socket, **red to `+`**. There is no room to push that plug in once the board is down.
   - *Down:* slide the left-hand end under the two small hooks on the back wall, lay the board flat on its four posts, and fasten its right-hand end with two M2.5 x 6 screws. The leads to the Pi are right above: the two boards' pins 1 to 14 stand almost over each other, 37 mm apart.
   - Plug the two USB-C wires onto `VBUS` and `GND`, just above the board's right-hand end, passing them round that end of the board. Use only the USB-C port in the case's back, never the Witty Pi's own socket, which faces the floor.

   To take it out again, for example to unplug the battery, pull the eight leads off, undo the two screws, lift the right-hand end and slide the board out. The speaker and the reader can stay where they are.
9. **NFC reader.** Set its two mode switches to I2C and solder its four wires to its I2C pads first. It sits on two long posts from the back wall, **flat side up** (toward you), its I2C pads on the right-hand edge: lay it on the posts and fasten it with two M2.5 x 6 screws, each with an M2.5 washer, through its two mounting holes. Its flat back is then 3 mm behind the front plate, so a card in the slot is about 6 mm from it (9 mm in v1). Take its wires round the side of the board to the Pi.
10. **Speaker.** Screw its two wires into the amp's terminal block (about 10 cm, twisted). Lower the speaker face up onto its three blocks, two on the floor and one on the left wall, and fasten it with three M2.5 x 6 screws, each with an M3 washer, through its lower left, lower right and upper left holes. Its fourth corner is held by a pad on the front plate when the case is closed.
11. **Wiring.** Wire the rest to the Pi's header as the [install guide](raspberry-pi-zero-2w-install.md#wire-the-hardware) shows, with the card reader's two data wires on pins 15 and 13 as the [wiring page](witty-pi-wiring.md#move-the-card-reader) says. The runs are short: the amp's five wires about 5 cm; the knobs' plugs face the front and their wires bend up under the top wall and back to the Pi, about 12 to 15 cm; the reader's about 12 cm; the button's two down to the Witty Pi about 13 cm.

## 3. The front plate

Lay the front plate face down on a soft cloth, its top edge (the one beside the window) away from you. You are looking at its back, so its left and right are swapped: the display is on your right.

![The back of the front plate, with the e-paper display in its holder](../hardware/case/images/case-v2-front-plate-inside.jpg)

1. **E-paper display.** Glass down, its 8-pin connector toward the plate's top edge and the flex ribbon, folded round one end, on your left. Slide it in from the top edge until its bottom edge stands on the two stops. Its right-hand end (as you look at it) runs under the lip of the long end wall, which has a gap in its middle; its left-hand end, with the ribbon, drops past the short end wall, which stops just below the ribbon, and goes under that wall's lip. Both end walls stand 0.3 mm from the board, so it can shift only about half a millimetre sideways. Nothing else holds it yet: when the case is closed, two tabs on the shell's top wall, one toward each end, come down just above its top edge and reach behind it, so it cannot slide out. Plug its cable in.
2. **Power light** (if you want it). Solder the 1 kΩ resistor to one leg of the 3 mm LED, then the two wires from the Witty Pi: `VOUT` on the side of the long leg, `CATHODE` on the side of the short one. Cover the bare joints with heat-shrink. The holder is just right of the small round hole when the plate is upright in front of you, so on your left now: lay the LED in it with its round end toward the hole and the rim at its other end in the groove, and press until it snaps in. It needs no glue. To free the plate completely later, press the LED out again.
3. **Card plate.** Fit the display first, because the card plate's top screw comes through the plate just above it. Turn the front plate face up and set the card plate on its right-hand part, its holes over the front plate's. Start its peg in the hole beside the display window's lower corner, a snug fit, and press the strip down over it with a finger behind the plate, on the peg's socket, until the strip lies flat. Then drive two screws from the front: an M2.5 x 6 in the recessed hole at the top of the strip, beside the display window's upper corner, and an M2.5 x 10 in the plate's lower left-hand corner, into the boss on the back of the front plate. The top one cuts its thread in the front plate alone, which is only 2.5 mm thick, so stop as soon as the strip is tight against the plate. If the peg will not start, sand it lightly or clear the hole with a 3.2 mm drill bit. The end of the top screw stops the display sliding up while the case is open; to take the display out later, take that one screw out first. The card plate's two right-hand holes take two of the case screws when you close the case.

The plate's other pads (for the speaker's corner, the reader's two free corners and the battery) only meet those parts when the case is closed.

## 4. Close the case

1. Test everything first, with the front plate laid face down in front of the shell and the display's cable connected to the Pi: the display, both knobs, the speaker, the NFC reader (with a card held against the reader), Wi-Fi and playback (the install guide's First Boot section).
2. Tuck the wires away from the four corners and the edges.
3. Lower the front plate straight on: the low rim on its back goes inside the shell's walls, and the display's top edge goes under the two tabs on the top wall. If the display has slid up in its holder, the tabs' sloping front edges push it back down onto its stops as the plate goes on; if the plate still will not sit down, lift it off and push the display down.
4. Fit the four M2.5 x 10 screws in the corners, two on the left through the front plate and two on the right through the card plate as well, and tighten them in turn until the plate sits on the shell's edge all round.

To open the case again, undo the four corner screws and lift the front plate straight off. Only the display comes with it, on its cable, and the power light, on its two wires. The display stays in its holder while the case is open: the end walls' lips hold its back, and the end of the card plate's top screw stands just above its top edge.

## Not tried yet

The guide follows the case model; nothing below has been checked on a real build:

- the screws cutting their own threads: 2.2 mm pilots are the usual size for M2.5, but how tight they feel depends on your plastic and your printer;
- the display holder: it is held in by its lips and, once the case is closed, the two tabs on the top wall. Since 19 December both end walls are 0.3 mm from the board and the tabs come 0.3 mm above it. How snug it is front to back depends on the glass, its tape and the board being 2.8 mm thick together, as the model assumes: if it rattles under the lips, say so, and the lips can come closer to the plate;
- the speaker's surround, 2 mm from the front plate (6 mm in v1); at high volume, listen for it touching. The speaker no longer has a closed chamber of its own; the whole case is its enclosure, which can change the sound a little;
- the reader on long, thin posts from the back wall: check that it sits firmly once screwed, and that a card reads with the reader 3 mm behind the plate and 3 mm to the right of the card's middle;
- the Witty Pi's sizes. The maker gives only the board's outline, 65 x 30 x 7 mm. Its holes and the places of its parts were measured from the photo in its manual, and the heights of its parts are estimates. Before you print the back shell, hold the board against a Pi Zero: the four corner holes should line up. Its battery plug has 5.6 mm to turn in, and its unused USB-C socket clears the floor by 0.7 mm;
- the two hooks over the Witty Pi's left-hand end: they leave the board 0.5 mm of play, and should hold that end down while you push the leads in;
- male jumper leads in the Witty Pi's socket: check that they grip, because the socket was made for a Pi's pins coming from the other side;
- the power light: how bright it looks through the hole depends on your plastic and your LED. A smaller resistor (470 Ω) makes it brighter, a bigger one dimmer. The LED should snap into its holder; if it is too tight, sand the edges of the slot a little;
- the sizes of the parts, which are the same assumptions as in v1 (the KY-040 hole spacing, the power button's sizes, the cable plugs in the top openings, the speaker plate's cut corners);
- the USB-C board's and the amp's mounting holes taking a 2.2 mm and a 2.0 mm printed pin;
- the two card springs. By calculation the slot's arm presses on a 54 mm wide card with about 1.1 N in PETG (1.6 N in PLA), and the pocket's leaf with 2.1 N on one card and 5.3 N on three (3.1 and 8.0 N in PLA); at a guessed friction that holds a card with at least ten times its own weight, so it should not fall out upside down. Print the card plate first: it is small, and it shows whether the grip suits you. If it is too loose or too tight, say so: one number in the model sets it;
- how well the springs keep their grip after months with a card in them, since plastic that stays bent slowly relaxes;
- the card pocket's sizes: a card has 1 mm of play front to back, and there is room for three at 0.9 mm each (a card and its label). The nearest stored card is 78 mm from the NFC reader, well out of its usual range, but check once with the pocket full that the player reads only the card in its slot;
- the card plate's left-hand strip held down by a screw at its top: on the first v2b print two short, loose pegs held the strip, and it lifted off the front plate and let the card out. The spring arm also pushes the card against that strip all the time. By calculation the screw keeps the strip flat even if the peg below it is loose. Its thread is only as long as the front plate is thick (2.5 mm): plenty for the pull on it, which is a few newtons at most, but easy to strip by overtightening. If it does strip, a drop of CA glue on the peg holds the strip instead.

The fit check that placed every part, the room for the wires and the screwdriver's path to every screw is described in the [case notes](../hardware/case/DESIGN-NOTES.md#v2-a-smaller-case-that-needs-no-inserts).
