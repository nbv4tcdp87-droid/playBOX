# The case in SolidCraft

(v1 was called v7 until 31 December 2026. Its files, scripts and models were renamed that day; only names changed, not one size or shape.)

Parametric models of both v1 case parts, made in SolidCraft 0.53.0 (design format `solidcraft/76`) on 1 and 2 December 2026.
Since 2 December they are the source of the printable v1 STLs in `../stl/`, which `make_stls.py` exports. Before that, the STLs
came from the Blender builder (`../blender/build_case_v1.py`). Its output is kept in `../blender/v1-output/` as the reference
the models were checked against; running the builder recreates it byte for byte. Pin SolidCraft at 0.53.0: a script exported
by one release is not promised to replay on another. (The app here is 0.76.0 since 28 December, after 0.68.0 from 24 December. 0.68.0 rebuilt all the models of 0.53.0 to the same
volumes, and 0.76.0 rebuilds v2a's to the thousandth of a mm³, with slightly different facets. `make_stls_v2.py` and
`playbox-case-v2b.json` have moved to 0.76.0, `playbox-case-v2a.json` was saved by 0.68.0, and `make_stls.py`, for v1, still asks for 0.53.0.)

Later on 2 December the models were changed, so they now differ from the Blender reference by design:

- the amp's posts are 7.5 mm instead of 15, and the divider's slot follows (h 23.5 to 27.0);
- the reader's four corner brackets are gone;
- the cover is held by four corner screws, and its snap beads are off;
- since 3 December the card is held by a separate card plate (a second body, `CardPlate`, in the cover's design; the print `Filler` is gone), the Pi's openings fit the plugs, the divider's slot is twice the size and one battery bracket is gone;
- `make_assembly.py` puts the whole player, with every stand-in part, into one SolidCraft design.

The case README's "What was checked" has the checks.

| File | What it is |
| --- | --- |
| `playbox-case-front-v1.json` | the front cover as a command script: 116 parameters, 54 features, two bodies (`Cover` and, since 3 December, `CardPlate`; the print `Filler` is gone). The source |
| `playbox-case-front-v1.sc` | the same design saved by the app |
| `playbox-case-back-v1.json` | the back case as a command script: 152 parameters, 94 features (sketches included), one body (`Back`). The source |
| `make_stls.py` | makes the three v1 STLs in `../stl/` (each part where it sits) and the same three laid flat for printing in `../print/`, from the two scripts |
| `make_assembly.py` | makes the whole player as one SolidCraft design in `assembly/` (below) |
| `shift_stl.py` | moves a raw export into the repo's coordinates, for the Blender fit check and probes |
| `pilot-reader-mount.*` | the first test (the cover's reader-mount region only), kept for the record |
| `playbox-case-v2b.json` | the **v2 case in its v2b layout**, the one the builder chose on 15 December 2026, since 29 December with the Witty Pi 4 L3V7 power board: 221 parameters, 191 features, three bodies (`Back`, `Front`, `CardPlate`) in the assembled player's frame. Every board is in the back shell; the front plate carries only the display and a small LED. The source of the v2b STLs. See [v2b below](#v2b-the-chosen-layout) |
| `playbox-case-v2a.json` | the same layout with the PowerBoost 1000C, as v2b was until 29 December 2026: 206 parameters, 178 features. The source of the v2a STLs. See [v2a below](#v2a-the-powerboost-version) |
| `playbox-case-v2.json` | v2's first layout (13 December 2026), with the speaker and the NFC reader on the front plate: 174 parameters, 144 features, in the same frame. Kept for comparison. See [the v2 case below](#the-v2-case) |
| `make_stls_v2.py` | makes a v2 model's three STLs in `../stl/` and three print files in `../print/`: v2b by default, `--model v2a` for the PowerBoost version, `--model v2` for the first layout |

The back case's saved design is 18.6 MB, so it is not kept; `--save` (below) writes it.

## Axes

Each model is drawn in its part's own frame. The repo's STLs carry v5's offsets, and `make_stls.py` shifts its exports by these
amounts:

| Part | SolidCraft axes | Shift to the repo's coordinates |
| --- | --- | --- |
| Front cover | X = x, Y = d (depth from the plate's inner face toward the case), Z = z | 1105.2494, 570.0522, 0 |
| Back case | X = x, Y = -h (h = height above the rear wall's inner face; the opening is at h 72), Z = z | 662.4629, 406.4236, 0 |

The back case uses Y = -h (not h) so that the model is the real part, not its mirror image: a straight shift then lines it up.

## What is in the models, and where the numbers come from

Front cover:

| Feature | Model | Source |
| --- | --- | --- |
| Plate | 170 x 100 x 3 mm, corners R12 | v5 mesh |
| Rim and snap beads | 3 mm wall, 6 mm deep, 3 mm in from the edge, corners R9 / R6; a ridge on the top and bottom rim, x 22 to 148 (the ridges, `SnapBeads`, are suppressed since 2 December: the cover is screwed on) | v5 mesh |
| Speaker grille | 108 holes, 3 mm, on a 5 mm grid, 12 columns (x 21 to 76) by 9 rows (z 10 to 50), through a 1.5 mm recess x 13.93 to 82.93, z 7.565 to 52.565 (v5 had 14 columns, its top and bottom rows 2 short; the outer columns went on 2 December) | v5 mesh |
| LED hole | 3.2 mm hole (with a 5.5 mm tube 8 mm tall behind it until 11 December, when the LED was dropped: `LedTube`, `led_tube_d` and `led_tube_h` were removed), centred under the card slot, level with the grille's second row: (`xc`, `grille_z0 + grille_pitch`) = (125, 15) since 2 December (v5 had it at (158, 12)) | v5 mesh, moved |
| Display window and holder, reader mount | as in the builder (since 13 December the window and holder 1.7 mm lower, `win_cz` 70.7, and an `ep_notch` 18 mm gap in the middle of each end wall, `EpNotchLeft` and `EpNotchRight`), but the reader mount is its two posts and two pads only (the builder's four L brackets were removed on 2 December) | builder |
| Card plate | the body `CardPlate`, since 3 December: from x `cp_x0` = `2 * xc - cover_w` (80) to 170 and the cover's full height, `cp_t` = `lip_t + card_t + depth_clear` (2.4 mm) thick, in front of the cover's face; right-hand corners R12 like the cover, left-hand `cp_r` 2 mm; `CardChannel` (the builder's pocket outline) cut 1.2 mm into its back, `CardWindow` through its 1.2 mm lips (`lip_t`), `card_w - 2 * lip_over_side` (48 mm) wide since 11 December; the LED's hole; the two right-hand screw holes with `lid_cbore_d` counterbores `cp_cbore` 1.5 mm deep; two pins `pin_d` 3 x `pin_len` 2 mm at (`pin_x`, 50 ± `pin_dz`) = (85, 25 and 75) | 3 December |
| Cover, under the card plate | flat: the slot's pocket and opening, the filler and the two right-hand counterbores are gone (`CardPocket`, `CardOpening`, `FillerBlock`, `FillerCorners`, `LidCounterboreBR`, `LidCounterboreTR`, the `fill_*` parameters); two pin holes, `pin_hole_d` 3.3 x `pin_hole_depth` 2.2 mm | 3 December |
| Cover screws | in each corner a 5.4 mm boss, 8.5 mm deep from the plate's inner face (it merges with the rim's corner), with a 2.9 mm hole and a 5.4 mm counterbore 1.7 mm deep in the outside face; axes 7.75 mm in from both edges (`lid_inset`, `lid_cover_d`, `lid_boss_d`, `lid_screw_d`, `lid_cbore_d`, `lid_cbore_depth`); since 3 December the two right-hand counterbores are in the card plate | 2 December |

Back case:

| Feature | Model | Source |
| --- | --- | --- |
| Shell | 170 x 100 outside, corners R12, walls 3 mm, 72 mm deep inside, inside corners R9 | v5 mesh |
| Snap grooves | triangular, 1.5 mm deep, in the top and bottom walls at h 67.5 to 70.5, x 22 to 148 (for v5's cover beads; kept so a v5 cover still snaps in) | v5 mesh |
| Underside | four 13 mm foot recesses 1 mm deep; three 3 x 1 x 2 mm notches at the opening's bottom edge | v5 mesh |
| Right wall | 150 holes, 3 mm, on a 5 mm grid (14 rows, 11 columns, corners left out) | v5 mesh |
| Speaker chamber | right wall x 78 to 81 and divider z 55 to 58, 64 mm tall (v5's tab and hook above the divider were removed on 2 December: nothing used them) | v5 mesh |
| Pi posts | four D-shaped 7 mm posts, 7 mm tall, on a 58 x 23 mm pattern, flat 2.55 mm from the centre; 3.1 mm holes 4.5 deep | v5 mesh |
| Encoder mounts (2) | two trimmed 7 mm posts and a 5 x 22 mm block under the top wall, holes 3.1 and 3.0 mm | v5 mesh |
| Knob openings (2) | 21 mm counterbore 1.5 deep over a 13.5 mm hole | v5 mesh |
| Labels | "SELECT" and "VOLUME", 1.5 mm deep: 13 outlines (620 points) traced from the mesh, placed by parameters `sel_x`, `vol_x`, `text_h`; "POWER" and "ON/OFF" either side of the power button, Times New Roman capitals 5 mm tall (`btn_lbl_cap`), each word's middle `btn_lbl_dh` = 12 mm from the button's axis, cut `text_depth` deep (`PowerLabelSketch`, `PowerLabel`, 2 December) | v5 mesh (the font is not a CAD font); the power label is SolidCraft text |
| v1 cuts | divider relief, the divider's front edge cut back under the e-paper HAT's socket (`DividerSocketTrim`: x `dtrim_x0` 24.5 to `dtrim_x1` 77.5, from h `dtrim_h0` 60.2 forward; 13 December), the Pi's two top-wall openings (sized from the Pi drawing and plug sizes; since 3 December the plug end plus `port_margin` 0.5 mm, corners `port_r` 1.5 mm, `PortCorners`), the divider's wire slot (x 14.5 to 64.5, h 21.75 to 28.75 since 3 December: twice the builder's 25 x 3.5 mm round the same centre, `dslot_*`), the two-step USB-C opening (turned 90 degrees and moved to (155, 25) on 2 December, `usbc_*`); the power button's 12.2 mm hole in the top wall, between the knobs at (120, h 15) (2 December, `btn_*`; earlier that day the switch was in the back wall: a toggle's D-hole, then rocker cutouts with a thinning pocket, all since filled) | builder |
| v1 solids | speaker bosses and webs (centred behind the cover's grille at (48.5, 30) since 2 December, `spk_cx`, `spk_cz`; the divider relief `rel_*` follows them), battery brackets (three since 3 December: the back-left rib went from `BatterySketch`; the right-hand two moved 1 mm right on 13 December, `bat_end_room`), PowerBoost posts and support, amp posts (7.5 mm since 2 December, `amp_post_h`), USB-C posts (positions from each board's own data) | builder |
| Cover screw bosses | one in each corner, hanging from the two walls: top 63.3 mm above the floor (0.2 mm under the cover's boss), straight for 7 mm, then 45 degrees for 3.4 mm so it prints without support; reaches 3.5 mm past the screw axis (round there), and its corner is cut off along the diagonal so it stays inside the shell's rounded outer corner; M2.5 insert hole 3.0 mm wide and 6.5 mm deep (`lid_*`) | 2 December |

v5's speaker stubs, amp posts, USB-C posts and opening and its divider hole are not in the model: v1 removes them.

In both models every size and position is a parameter or an expression of parameters, and every sketch is fully constrained.
v5's circles are drawn as true circles; v5's mesh has 20- and 24-sided polygons, so the two differ by up to 0.09 mm (on the
21 mm counterbores). Unlike `build_case_v1.py`, the models do not stop a change that makes features collide (on the cover,
moving the window down more than 1.7 mm puts the holder over the grille's recess), so run the fit check after a change.

## Make the STLs

From the repo's top folder:

```bash
python3 hardware/case/solidcraft/make_stls.py
```

It takes about 30 s and writes `playbox-case-front-v1.stl` (the cover), `playbox-case-card-plate-v1.stl` and
`playbox-case-back-v1.stl` to `hardware/case/stl/`, in the repo's coordinates, and the same three parts laid flat for printing
to `hardware/case/print/`: `playbox-v1-back-case.stl` (back wall down), `playbox-v1-front-cover.stl` (outside face down) and
`playbox-v1-card-plate.stl` (front face down), each centred on the origin and standing on z = 0. Each file is checked before it
is written: every edge must be shared by exactly two triangles, and each part must be one piece. It prints each file's
triangles, volume and md5; the same scripts give the same bytes.

- `--out-dir DIR` and `--print-dir DIR` write the two sets somewhere else.
- `--param NAME=EXPR` builds a variant without editing a file, for example `--param card_t=1.0`. Each value goes to whichever
  model has that parameter (`card_t` is the cover's, `bat_len` the back case's), and a name that neither model has stops the run.
- `--chord MM` sets how far a facet may sit from a curved face (default 0.02 mm). At 0.02 a 3 mm hole gets 20 sides, as in
  v5's mesh, which is far finer than a printer can resolve; the three in `../stl/` are 4.7, 0.4 and 13.9 MB (cover, card plate, back case). At 0.01 they are 1.5 to
  1.8 times as big, and at 0.05 a 3 mm hole gets only 13 sides.

Without the script, `solidcraft-cli` exports straight from a model, in the model's own frame (move the file with `shift_stl.py`
to use it with the checks):

```bash
solidcraft-cli run hardware/case/solidcraft/playbox-case-back-v1.json --out /tmp/back-v1.stl --chord 0.02 --save /tmp/back-v1.sc
```

## Check

Since 2 December the models differ from the Blender reference by design. So steps 1 to 3 flag the amp posts, the divider slot, the reader's brackets, the cover's beads, the four corner screws and (since 3 December) the card plate, the Pi's openings and the removed battery bracket, as well as the differences described under the results. The cover is compared without its card plate, against the builder's no-filler cover, so the old slot shows up as a difference too. Step 4 is the acceptance test.

1. Against the Blender STLs (`compare_stl.py`). If `hardware/case/blender/v1-output/` is missing, run the builder first; this
   writes it:

```bash
RENDER=0 /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python hardware/case/blender/build_case_v1.py
```

   The cover:

```bash
OLD_STL=hardware/case/blender/v1-output/playbox-case-front-v1-no-filler.stl NEW_STL=hardware/case/stl/playbox-case-front-v1.stl FRAME=front TOL=0.035 /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python hardware/case/blender/verify/compare_stl.py > /tmp/cmp-front.txt
```

   The back case:

```bash
OLD_STL=hardware/case/blender/v1-output/playbox-case-back-v1.stl NEW_STL=hardware/case/stl/playbox-case-back-v1.stl FRAME=back TOL=0.1 /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python hardware/case/blender/verify/compare_stl.py > /tmp/cmp-back.txt
```

2. The Blender STLs contain faces inside the solid, which `compare_stl.py` flags. v5's encoder posts and blocks are separate
   overlapping shells, and the builder adds every v1 post, web, rib and bracket as its own shell embedded 0.6 mm in its wall.
   `classify_flags.py` (same variables as step 1) says which flagged reference faces are internal:

```bash
OLD_STL=hardware/case/blender/v1-output/playbox-case-back-v1.stl NEW_STL=hardware/case/stl/playbox-case-back-v1.stl FRAME=back TOL=0.1 /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python hardware/case/blender/verify/classify_flags.py
```

3. The model's own flagged triangles are mostly on flat faces that the Blender STLs triangulate as long slivers, where the
   single-precision distance is noisy. `plane_coverage.py` tests them exactly (plain python3):

```bash
python3 hardware/case/blender/verify/plane_coverage.py back hardware/case/blender/v1-output/playbox-case-back-v1.stl hardware/case/stl/playbox-case-back-v1.stl /tmp/cmp-back.txt
```

4. The layout probes (158 since 2 December) and the fit check (65 parts since 2 December), which read `hardware/case/stl/` by default (`BACK_STL` and `FRONT_STL` test
   other files):

```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python hardware/case/blender/verify/probe_back_layout.py
```

```bash
OUT_DIR=/tmp/fit RENDER=0 /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python hardware/case/blender/check_parts_fit_v1.py
```

## The whole player in SolidCraft

```bash
python3 hardware/case/solidcraft/make_assembly.py
```

It takes about a minute and makes `assembly/playbox-v1-assembly.sc`. Open that in SolidCraft. Its contents:

- **The two case parts:** the back case and the cover seated on it, as components linked to `assembly/playbox-case-back-v1.sc` and `assembly/playbox-case-front-v1.sc`. Those two files are saved from the scripts on each run. The cover's design has two bodies, `Cover` and `CardPlate` (since 3 December; the print filler that used to be hidden here is gone).
- **The 63 stand-in parts:**
  - They come from `../blender/part_dimensions_v1.py`, built by the fit check's own code and written as `assembly/playbox-v1-parts.glb`, with a `.json` beside it giving each part's group.
  - They are seated exactly where the posts and openings put them, without the fit check's 0.05 mm lift.
  - Each is named and coloured like the fit check's, and converted from a mesh to a solid (`mesh.convert`). The two Dupont plug keep-outs stay meshes: their plugs touch face to face, which is not a solid.
- **The axes** are the back case model's (X = x, Y = -h, Z = z). The cover is its own model moved by Y -72.

After changing a case script, run it again, or save the part over its `.sc` and use Update Links. A part's size or place is changed in `part_dimensions_v1.py`, then this is run again.

The run also writes `assembly/interference.json`, from SolidCraft's own interference check of every solid against every other. Pairs inside one part's group are skipped (a header and its pins). For the design as of 3 December it finds three overlaps (the same three since 2 December):
- the two encoder bodies on their back-case posts, 2.43 mm³ each (the contact v5 already had, which the fit check also reports);
- the e-paper glass lying on the cover's plate, 0.013 mm³: contact, not overlap.

It could not check the two plug keep-outs (meshes) or the amp board against the back case. The amp board rests exactly on its posts, and the kernel's boolean operation failed there. The fit check covers all three.

The `.sc` files are large (the back case's about 21 MB) and are made from the scripts, so `assembly/` is not meant to be committed. Only the run's inputs are sources.

## Results

The STLs since 16 December, when the knob boards' insert posts went from 7 to 8 mm round (`enc_post_d`; chord 0.02 mm). In `../stl/`, each part where it sits in the player:

| File | Triangles | Volume (mm³) | md5 |
| --- | --- | --- | --- |
| `playbox-case-front-v1.stl` | 89,832 | 51,353.457 | `340b9be9d23a0819f547a76141f25060` |
| `playbox-case-card-plate-v1.stl` (31 December) | 8,324 | 11,577.487 | `f11958d7f5aa295dca8a75656a18ee90` |
| `playbox-case-back-v1.stl` | 277,362 | 188,041.751 | `e5111b7e3a0dd0dd84845da29704c7c5` |

In `../print/`, the same three parts laid flat for a slicer (the same triangles and volumes):

| File | Lies on | Size (mm) | md5 |
| --- | --- | --- | --- |
| `playbox-v1-back-case.stl` | its back wall | 170 x 100 x 75 | `da7d52d01af1284622d2f8ebea7d08e4` |
| `playbox-v1-front-cover.stl` | its outside face | 170 x 100 x 11.5 | `76cc9741208d43b30018d73580e68a1f` |
| `playbox-v1-card-plate.stl` (31 December) | its front face | 90 x 100 x 4.4 | `b805053f1d432290e95a99c8f7729634` |

The changes of 2 December, checked:

- **Volumes:** each change was worked out first, from the parameters, by a separate calculation. The models' volumes then changed by those amounts:
  - cover −2,905.503 mm³ (predicted −2,905.526: the brackets −2,400, the beads −567, the bosses +476.133, the holes and counterbores −414.659);
  - back case +1,100.212 mm³ (predicted +1,099.659: the amp posts −577.268, the slot +187.500, the bosses +1,489.426; the rest is the calculation's 0.004 mm grid, and the tapered part alone matched to 0.001).
  - The first version of the back case's bosses came out 77 mm³ over its prediction. That is how a fault was found: the bosses' square corners reached out through the case's rounded outer corners, by up to 1.6 mm. Their profile's corner is now cut off along the diagonal, and the prediction also checks that nothing reaches outside the shell.
- **Compared with the STLs before:** each file differs only at the amp posts, the slot, the four corners, the reader's brackets and the beads.
- **Layout probes:** all 102 pass, 27 of them new (the amp posts, the slot, the grooves and the four bosses).
- **Fit check (58 parts, with the four screws):** nothing between parts, no keep-out entered, the display's sight lines as required, and only the two encoder bodies touching the back case. The screws clear the cover's holes and the inserts' holes.
- **Cover seated:** each cover boss is 0.200 mm above the back case's boss, so the plate seats on the walls.
- **SolidCraft's interference check of the assembly** agrees (above).

Later on 2 December, in the back case only: v5's tab and hook above the divider were removed (`TabSketch`, `DividerTab` and their five parameters), and the USB-C board was turned on its side and moved to (155, 25) (`usbc_x`, `usbc_z`, the two hole spacings swapped, the opening's two sketches drawn upright).

- **Volume:** −288.000 mm³ in the model, −288.004 in the STL (predicted −288.0: the tab's 97.8 mm² profile times 3 mm, less 5.4 mm³ inside the divider; moving the posts and the opening changes nothing).
- **Compared with the STL before:** it differs only at the old and new USB-C posts, the old and new opening and the tab.
- **Layout probes:** all 112 pass (10 more: the tab's place, the turned posts and opening, the flat board's opening filled).
- **Fit check:** unchanged apart from the USB-C board's distances (the battery is now its nearest part, 6.2 mm away). The cover's STLs are unchanged, byte for byte.

Later still on 2 December, in the back case only: a D-hole for the power switch (an E-Switch 200MSP1T1B1M1QEH on the PowerBoost's `EN` pad) at (110, 45), 5.1 mm across with its flat 4.65 mm from the bottom, and an I and an O engraved 0.6 mm deep 9 mm above and below it (`PowerSwitchHole`, `PowerSwitchFlat`, `MarkOn`, `MarkOffRing`, `MarkOffCentre`; 10 parameters).

- **Volume:** −68.468 mm³ in the model, exactly as predicted (the D-hole 58.67, the I 3.24, the O's ring 6.60), and −68.235 in the STL.
- **Compared with the STL before:** it differs only at the hole and the two marks.
- **Layout probes:** all 134 pass (22 new).
- **Fit check (62 parts, with the switch's body, collar, bushing and lugs):** nothing between parts, no keep-out entered, only the encoder bodies touching the case; the bushing clears the hole by 0.12 mm. The fuse holder's suggested place moved above the switch. SolidCraft's interference check of the rebuilt assembly finds the same three contacts.

Later again on 2 December, in the back case only: the toggle was replaced by a rocker, an NKK CWSA12AANS. Its D-hole became a 19.4 x 13.1 mm cutout (`PowerSwitchCutout`), a 24 x 17 mm pocket 1.5 mm deep in the inner face (`PowerSwitchPocket`) leaves the wall 1.5 mm thick round it for the rocker's snap latches, and the I and the O moved 15 mm either side of the centre, beside the rocker's ends (`MarkOn`, `MarkOffRing`, `MarkOffCentre`). `sw_hole_d`, `sw_hole_flat` and `mark_dz` gave way to `sw_cut_l`, `sw_cut_w`, `sw_panel`, `sw_pocket_l`, `sw_pocket_w` and `mark_dx`.

- **Volume:** −934.579 mm³ in the model, exactly as predicted (the toggle's 68.468 put back; the pocket 612.0, the cutout through the remaining 1.5 mm 381.21 and the marks 9.837 taken out), and −934.775 in the STL.
- **Compared with the STL before:** it differs only at the switch and at the old and new marks.
- **Layout probes:** all 147 pass (the toggle's 22 replaced by 35; one older probe, at v5's PowerBoost support (109.43, 48.2), now expects the cutout).
- **Fit check (63 parts, with the rocker's cap, bezel, neck, body and lugs):** nothing between parts, no keep-out entered, only the encoder bodies touching the case; the switch clears its cutout by 0.1 mm, and the PowerBoost's board and the fuse holder are 3.2 mm from its body. SolidCraft's interference check of the rebuilt assembly finds the same three contacts.

Last on 2 December, at the builder's request, three more changes:

- **Speaker centred behind the grille.** `spk_cx` 42 to 48.5 mm and `spk_cz` 29.5 to 30 mm, so the boss square is centred on the cover's grille (x 16 to 81, z 10 to 50). The two parameters moved up the list so the relief can use them: `rel_x0` and `rel_x1` are now `spk_cx` ± 27.5 mm, and `rel_d` is `spk_cz + 26.5 mm - div_z0` (1.5 mm; it was a plain 1 mm). Volume −155.400 mm³, exactly as predicted (lower webs +57.6, upper webs −48.0, relief −165.0).
- **DaierTek KCD1-101 rocker.** `sw_cut_w` 13.1 to 13.4 mm and `sw_panel` 1.5 to 1.25 mm (the maker gives a 19.2 x 13.2 mm cutout and 1 to 1.5 mm panels); `MarkOn`, `MarkOffRing`, `MarkOffCentre` and the six `mark_*` parameters removed, since the rocker has O and I printed on it. Volume −35.903 mm³, as predicted.
- **Cover: the LED under the card slot.** `led_x` is now `xc` and `led_z` 11 mm (both moved below `xc` in the list). Volume unchanged, as predicted.
- **Compared with the STLs before:** the back case differs only at the speaker's bosses, webs and relief and at the switch (−191.353 mm³); each cover STL only at the old and new LED tube.
- **Layout probes:** all 155 pass (17 new for the speaker; the switch's rewritten). **Fit check (66 parts, with the 10 kΩ resistor, the LED and its legs' room):** nothing between parts, no keep-out entered, only the encoder bodies touching the case. SolidCraft's interference check finds the same three contacts.

Last of all on 2 December the switch moved to the top wall as a 12 mm latching push button (a DMWD, normally open). `PowerSwitchPocket` and `PowerSwitchCutout` and the seven `sw_*` parameters were removed, so the back wall is solid again, and `PowerButtonHole` cuts a 12.2 mm hole through the top wall at `btn_x` = `knob_x + enc_dx / 2` (120 mm, halfway between the knobs) and `btn_h` = 15 mm.

- **Volume:** +688.254 mm³, as predicted (+1,038.95 for the cutout and pocket filled, −350.70 for the hole); the STL differs from the one before only at the old cutout and the new hole.
- **Layout probes:** all 154 pass (the switch's 26 rewritten as 25). **Fit check (66 parts, with the button's head, bushing, nut, body and its wire legs' room):** nothing between parts, no keep-out entered, only the encoder bodies touching the case. SolidCraft's interference check finds the same three contacts.
- **In the open SolidCraft tab** (the assembly): the back case's link was updated from the rebuilt design and the parts were reloaded from the new `playbox-v1-parts.glb`; its interference check finds the same three contacts.
- **No resistor.** The builder then dropped the 10 kΩ resistor: the button is wired straight across `EN` and `GND`, so pushed in is off. The case did not change; the resistor's stand-in left the parts (65 now), the fit check and SolidCraft's interference check (in the repo's assembly and in the open tab) still find only the same three contacts.

Then, for symmetry: the cover's grille lost its outer two columns (`grille_x0` 16 to 21 mm, `grille_cols` 14 to 12; `GrilleHoleEnd` now starts at `grille_x0` and `GrilleHolesEnds` counts `grille_cols`, so all 9 rows match), and `led_z` became `grille_z0 + grille_pitch` (15 mm). In the back case, `PowerLabelSketch` (SolidCraft text, Times New Roman, the font name kept in the script, so a machine without it falls back) and `PowerLabel` cut POWER and ON/OFF either side of the button. The back case's script was written by `timeline.export_script` after the two features were added by command, and keeps every earlier command unchanged and in order.

- **Volume:** cover +148.440 mm³ (14 holes of 3 mm through the 1.5 mm the recess leaves); back case −114.510 mm³, the same as the letters built as solids. Each STL differs from the one before only there.
- **Layout probes:** all 158 pass (4 new round the label). **Fit check (65 parts):** unchanged apart from the LED, now 4.85 mm from the battery. SolidCraft's interference check (the repo's assembly and the open tab) finds the same three contacts.

On 3 December, at the builder's request:

- **Back case.** The Pi's openings fit the plugs: `port_margin` 1 to 0.5 mm, and a new `port_r` (1.5 mm) with `PortCorners`, a fillet of the openings' eight corner edges (2 mm was tried first; the fit check showed a square-cornered plug end catching it by 0.1 mm). The divider's slot is twice the size round the same centre (`dslot_x0` 14.5, `dslot_x1` 64.5, `dslot_h0` 21.75, `dslot_h1` 28.75 mm). The back-left battery rib is gone from `BatterySketch` (its four points and four lines; the remaining constraints renumbered). Volume -733.911 mm³ (predicted -733.912: the openings +173.588, the slot -787.5, the rib -120.0).
- **Cover and card plate.** `CardPocket`, `CardOpening`, `FillerBlock`, `FillerCorners`, `LidCounterboreBR`, `LidCounterboreTR` and the `fill_*` parameters were removed, so the cover's front is flat; the card's two sketches now lie on the cover's outer face. A second body, `CardPlate`, is built in front of it: `CardPlateBlank`, its corners, `CardChannel` (the old pocket outline, 1.2 mm into its back), `CardWindow`, `CardPlateLedHole`, the two right-hand screw holes and counterbores, and the pins `PinLower` and `PinUpper`, which go into `PinHoleLower` and `PinHoleUpper` in the cover. `lip_t` is 1.2 mm (it was 0.6). Volumes: the cover 44,208.447 to 51,820.057 mm³, the card plate 11,431.397 mm³, as predicted.
- **`make_stls.py`** exports `Cover`, `CardPlate` and `Back` and writes the print files; the no-filler STL is gone.
- **Checks.** Each STL differs from the one before only at those places. All 178 layout probes pass (20 more). The fit check (65 parts; the plate joined to the cover, the card against the cover's face, the right-hand screws 16 mm) finds nothing between parts, no keep-out entered and only the encoder bodies touching the case. `make_assembly.py` no longer hides or excludes a filler; SolidCraft's interference check (the repo's assembly and the open tab) finds the same three contacts, and the card plate touches nothing.

On 11 December, at the builder's request: the power LED was dropped, so `LedTube` and its two parameters went and `LedHole` cuts only through the plate (`plate + 1 mm`); and the card is held 1 mm tighter at each side, by a new `lip_over_side` (`lip_over + 1 mm`) that `open_half` now uses. Cover -125.726 mm³ (predicted -125.727), card plate +180.000 mm³ (predicted 180.000). Each STL differs from the one before only there; the back case's only in the name in its header (playBOX since the rename). The fit check (63 parts, without the LED) and SolidCraft's interference check find nothing new. The STLs of 3 December they replace: cover `72dec83658e14647a96438658d108ac6`, card plate `3dfce76d32e7200a2f41abd6b78ff0ac`, back case `2095c586da0162c0d46867b1a2f322b5`; print files `d28e6b8602dd415fd54592795fdabc4e`, `8bcb5631eb5d369af9d73d36ce106c5f`, `b7fc54f080081f11ddf2f499014b23d3`.

On 13 December, at the builder's request: in the back case, the battery's right-hand brackets moved 1 mm right (a new `bat_end_room`, added to the x of the twelve `BatterySketch` points that place them) and the divider's front edge was cut back under the e-paper HAT's 40-pin socket (`DividerSocketTrim` and its three `dtrim_*` parameters); in the cover, `win_cz` went from 72.4 to 70.7 mm, which moves the window, the display and the whole holder down, and `EpNotchLeft` and `EpNotchRight` cut an `ep_notch` (18 mm) gap in the middle of each end wall. Back case -310.650 mm³ (predicted -310.65; the brackets' move changes nothing), cover -345.600 mm³ (predicted -345.6), card plate unchanged. All 188 layout probes pass; the fit check (63 parts) and SolidCraft's interference check find nothing new. The STLs of 11 December they replace: cover `1651e24bc9a72a6a2c4bb09e949ccb34`, back case `d6e330d8f6864a9b15c440102dbc705e`; print files `6975e8d7bd7ffb154b24c8e0acc34bcb`, `de230e89bb015d175507f92813bb9719` (the card plate's files are unchanged).

On 31 December, because the builder's children found it hard to slide a card in: `funnel_h` went from 3 to 6 mm, so the channel's wide mouth with no lips is twice as deep. Card plate -34.272 mm³ (predicted -34.272), cover unchanged, back case not touched. Only the plate was exported again, by SolidCraft 0.76.0 with `make_stls.py`'s own functions (the script itself still asks for 0.53.0, which is no longer on this Mac; 0.76.0 rebuilds the cover's model to 51,348.731 mm³). The plate differs from the one before only in its top 6 mm, its holes and pins are where they are on the plate printed in early December, and the fit check finds nothing new. The plate it replaces: `d3b102cb5506bf9b7a892eba5b96657e`, print file `bfb735d112de03395ed30682ead39bab`.

Later that day, at the builder's request, the mouth's sides became straight, curving into the lips' tops, instead of sloping to a corner there. `PocketSketch` and `OpeningSketch` now run straight up to the top edge, and a cut of its own, `CardFunnelSketch` and `CardFunnel`, makes the mouth: `funnel_flare` (1.4 mm) wider than the channel at each side, `funnel_h` (6 mm) deep, its lower corners rounded by a new `funnel_r` (4.8 mm, which takes the curve right to the lips' edges). `sliver` had no more use and went. Card plate 11,577.125 to 11,577.981 mm³ (worked out: 11,577.981), cover unchanged. Nothing below the top 6 mm moved, and the fit check's report is the same as before.

The STLs of 2 December (replaced by the files above):

| File | Triangles | Volume (mm³) | md5 |
| --- | --- | --- | --- |
| `playbox-case-front-v1.stl` | 97,892 | 51,107.922 | `f4c858dbc8d23809fcefdee1a420460d` |
| `playbox-case-front-v1-no-filler.stl` | 95,708 | 44,212.925 | `343d942f140e1131c2d5666a6d116d81` |
| `playbox-case-back-v1.stl` | 274,630 | 188,694.065 | `272524ce1f8caefdaee490b6fb91170e` |

The printable STLs of the first switch (2 December 2026, chord 0.02 mm; replaced by the files above):

| File | Triangles | Volume (mm³) | md5 |
| --- | --- | --- | --- |
| `playbox-case-front-v1.stl` | 92,420 | 53,865.713 | `77299d3300b033756baabc3c73fe8ef8` |
| `playbox-case-front-v1-no-filler.stl` | 90,236 | 46,970.717 | `07e360eaedba9fa3c858bd5819fd9d9a` |
| `playbox-case-back-v1.stl` | 249,070 | 188,504.016 | `8fa5ccecbd0f538aded593a8813d0b07` |

- Every file is closed and consistently wound and has no zero-area triangles. The Blender back case had 38 edges shared by
  more than two faces (at the knob holes) and 392 zero-area triangles; the Blender cover had 11 zero-area triangles.
- Volumes: the models' exact volumes are 46,965.510 (cover), 6,895.036 (filler) and 188,495.404 (back case). The files hold a
  little more because a faceted hole is slightly smaller than a round one; the Blender cover holds 46,970.5. The Blender back
  case reads 189,088.8 because its overlapping pieces count the volume they share twice.
- Cover, with and without the filler, at 0.035 mm: none of the Blender triangles is off the model. 64 model triangles were
  flagged, all on flat faces, and `plane_coverage.py` finds no point covered by one mesh only (54 patches, 90,774 points).
- Back case at 0.1 mm: 753 Blender triangles are flagged. `classify_flags.py` puts 686 of them inside the solid: the
  overlapping shells of step 2 and the faces between them. The other 66 are real surfaces that run on past where the model's
  surface is. 38 are facets of v5's encoder posts (19 at each mount) that run from outside the block into it. The other 28
  are long slivers on the rear and top walls and the divider that run on under the new posts and blocks. None is a surface
  the model lacks, and the last flagged triangle has no area. 12 model triangles were flagged, all on flat faces, and
  `plane_coverage.py` finds no point covered by one mesh only (7 patches, 11,767 points).
- All 75 layout probes pass.
- The fit check gives the same result as with the Blender parts: 57 parts, nothing between parts, no keep-out entered, the
  display's sight lines as required, and only the two encoder bodies touching the back case, as in v5. The closest distances
  that differ by more than 0.01 mm are the ones explained below: the Select board to the cover (9.25), the card to the back
  case (1.30), the HDMI plug (0.54 against 0.57), the SD card's finger space (3.63 against 3.65) and the encoders' contact.
- `--param card_w=56 --param bat_len=62` built both parts and passed the script's checks. That was a test of the parameter
  handling, not a design: a card wider than 54.6 mm also needs a smaller `xc`.

The models (1 and 2 December 2026, exported at 0.005 mm for the cover and 0.01 mm for the back case):

- Front cover. Volumes stage by stage matched hand calculations made first; the cover is 46,965.510 mm³ (predicted
  46,965.509), the filler 6,895.036. With the Blender mesh's polygons counted in place of circles the same feature list gives its
  exact volume to 0.3 mm³. `compare_stl.py` at 0.035 mm: none of the Blender cover's 15,947 triangles (16,183 with the filler) is
  off the model; 78 model triangles were flagged, all on sliver-triangulated flat faces, and `plane_coverage.py` finds no point
  covered by one mesh only (64 patches, 107,584 points). A 56 x 86 mm card and a 7-row grille rebuilt with no errors and matched
  the predicted volumes to 0.001 mm³.
- Back case. Eight build stages, each against a volume worked out first, all within 0.01 mm³: the shell 160,783.432; grooves,
  recesses, notches and right-wall holes 156,486.641; chamber 181,734.641; Pi posts 182,588.708; encoder mounts 186,476.926
  (predicted 186,476.929 by integrating the outlines); knob openings and labels 184,905.029; v1 cuts 182,790.060; v1 solids
  188,495.404. `compare_stl.py` flags the same 753 Blender triangles as for the printable STL above, and `classify_flags.py` sorts
  them the same way; 13 model triangles were flagged, none covered by one mesh only (8 patches, 13,448 points). Slices through
  the encoder mounts at z 82 and z 90 agree with v5's outlines within 0.03 mm. Compared with v5's own mesh the same way, the
  only other differences are the parts v1 removes. A right wall with 9 columns of holes, 8 mm Pi posts and a 62 mm battery
  rebuilt with no errors (68 features recomputed), and the volume matched the prediction to 0.007 mm³. Headless: 24 s, the
  triangles identical to the app's export, the timeline free of errors and warnings.
- Fit-check distances. The fit check measures from vertices to surfaces, so a coarse mesh can overstate a gap. The Select
  encoder's board to the cover is 9.25 mm on both covers (10.35 reported for the Blender one), and the card to the back case is
  1.30 mm on both back cases (2.28 reported for the Blender one); both surfaces were sampled every 0.1 mm. The HDMI plug and the
  SD card's finger space are 0.02 to 0.03 mm closer because the model's Pi posts are true circles, slightly proud of v5's
  20-sided ones. The encoder bodies' contact was already a contact in v5. No document quotes any of these numbers.

## The v2 case

`playbox-case-v2.json` is the v2 case's first layout, for the same parts in a little over half the size, with no heat-set inserts. The builder chose [v2b](#v2b-the-chosen-layout) on 15 December; this section's notes on the frame and the script hold for both ([the case README's v2 section](../DESIGN-NOTES.md#v2-a-smaller-case-that-needs-no-inserts) and the [v2 building guide](../../../docs/case-build-guide-v2.md)). Unlike the two v1 models it is one design with all three parts in it, each where it sits when assembled, so nothing has to be moved between frames: X across from the left face, Y back from the front plate's outside face (the card plate is at Y -2.4 to 0, the back face at Y 60; 52 until the builder asked for room for the wires), Z up from the bottom.

It was written as plain SolidCraft commands (boxes, cylinders, a shell, fillets, a revolve per corner boss, a cell grid for the grille, three text cuts), run with `solidcraft-cli`, and exported with `solidcraft-cli script`, so it is the same kind of script as the v1 models and opens in the app. It replays with no errors and to the same volumes as the run that made it.

```bash
python3 hardware/case/solidcraft/make_stls_v2.py
```

| File | Triangles | Volume (mm³) | md5 |
| --- | ---: | ---: | --- |
| `stl/playbox-case-back-v2.stl` | 88,888 | 102,984.313 | 2096e22dcd5c263025c57c1b76167020 |
| `stl/playbox-case-front-v2.stl` | 69,704 | 31,855.559 | 55bdbebd3e9726d949b0f8bb65e1c88e |
| `stl/playbox-case-card-plate-v2.stl` | 8,158 | 6,682.273 | aac0d4af1f2e795483cb84904b7569b9 |
| `print/playbox-v2-back-shell.stl` | 88,888 | 102,984.313 | bbeea934d627487533d526ff20aed667 |
| `print/playbox-v2-front-plate.stl` | 69,704 | 31,855.559 | 63238b14651c9cb40bf9fb4aed641fbd |
| `print/playbox-v2-card-plate.stl` | 8,158 | 6,682.273 | 3c8e93067324d11ef663c4c2a1d7ecc0 |

SolidCraft measures the bodies at 102,993.733 (`Back`), 31,853.683 (`Front`) and 6,682.098 mm³ (`CardPlate`); the STLs' volumes differ by the facets (chord 0.02 mm).

`assembly/playbox-case-v2.sc` and `assembly/playbox-v2-assembly.sc` (the case with every stand-in part placed, from the fit check's parts) are made locally and not committed: `solidcraft-cli run playbox-case-v2.json --save assembly/playbox-case-v2.sc`, and for the second, the fit check's `PARTS_GLB` output inserted with `file.insert_mesh`.

## v2b, the chosen layout

**Since 29 December 2026 v2b holds the Witty Pi 4 L3V7 in place of the PowerBoost 1000C** (the builder's request); the model as it was before is [v2a](#v2a-the-powerboost-version).

`playbox-case-v2b.json` is v2 with the speaker, the NFC reader and the power board in the back shell instead of on the front plate, which then carries only the display and, since 29 December, one LED: the speaker's and the reader's wires stay inside the shell and can be short. It was made on 15 December for the builder to compare with v2, and the builder chose it the same day. It has every change v2 has had (60 mm deep, 101 mm tall, the button between the knobs, the battery against the right-hand wall, 5/8 in knob holes, one LED hole in the front), and these of its own:

- **Speaker:** screwed from the front onto three blocks in the back shell (two on the floor, one on the left wall, each with a 45-degree back for printing; three M2.5 x 6 screws with M3 washers). A pad on the front plate stops 0.1 mm short of its upper right corner when the case is closed.
- **NFC reader:** centred at x 98.5 (`rd_x = xc + 3 mm`, 3 mm right of the card's middle), z 61, flat side forward, its I2C pads on its right-hand edge. It stands on two posts from the back wall at its two mounting holes, A at (113.7, 73.2) and B at (85.5, 47.3), each 5.6 mm round near the board with a 7 mm stem behind and a rib under it (`ReaderRibA` 15 mm; `ReaderRibB` 10 mm since 19 December, so that it stopped 1 mm above the room for the battery's plug in v2a; the Witty Pi is 2 mm below it now), clear of both knob boards' screw paths; two M2.5 x 6 screws with washers from the front. Its flat back is 3 mm behind the plate, and two pads on the plate stop 0.1 mm short of its other two corners.
- **Witty Pi:** flat on the back wall under the Pi, x 50.1 to 115.1 and z 5.2 to 35.2 (`wp_x1`, `wp_z1`), component side toward the front (`wp_face`, 4 mm posts, `wp_post_h`), its 40-pin socket along the top edge, so its pin 1 is 2 mm to the left of the Pi's and 37 mm below it. `WittyPost1` and `WittyPost2` at the right-hand end take M2.5 x 6 screws; `WittyPost3` and `WittyPost4` are plain rests behind the speaker, where no screwdriver gets past, and two hooks from the back wall (`WittyHookTop`, `WittyHookBottom`, 4 mm wide, `wp_hook_w`) hold that end, their lips 1 mm over the board's edge (`wp_lip_over`) and 0.5 mm in front of its face (`wp_lip_gap`). The board goes in tilted up to 24 degrees, left end first. The place comes from three things: the battery's plug needs 5.6 mm to the battery bay's wall (`wp_x1`), its unused USB-C socket hangs 2 mm below its edge and must clear the floor (`wp_z1`), and its first jumper plugs just pass the speaker's basket. The hole pattern is a Pi Zero's, 58 x 23 mm.
- **Power light:** a 3 mm LED on the front plate, lying along it right of the light hole and pointing at it. The hole is where it was (`led_x` = `xc`, `led_z` = `(z_b + lip_over) / 2`: 95.5, 11.5). `LightBox` covers the hole with a roof 5.3 mm behind the plate (`lh_roof`) that comes down to the plate at 45 degrees on the far side (`lh_x0`), so what shows in the hole is lit plastic. Its two outlines (`LightBoxSketch`, `LightBoxInsideSketch`) hold their points as numbers. The LED snaps into `LedHolder` through a 2.8 mm opening (`lh_grip` sets it; `LedBore` is 3.2 mm, `lh_bore`), its flange in the groove `LedSeat`. The PowerBoost's own LED did this job in v2a.
- **USB-C board:** on its side on the back wall, right above the Witty Pi's right-hand end, x 89.4 to 119.9 and z 36.2 to 51.4 (`uc_x0`, `uc_z1`), its pads at the right-hand end over the Witty Pi's `5V` and `GND`; two pins and two M2.5 x 6 screws; its receptacle through a level slot at (104.64, 43.78). The posts, pins, slot and recess follow the two parameters. On its header it has room for jumper plugs and 13 mm of wire in front of them (`usbc_plugs_keepout`, `usbc_wire_room`).
- **Amp:** on the back wall at x 86 to 103.8, z 56 to 75 (`amp_x0` 103.78, `amp_z0` 75; 70 until 29 December, raised for the USB-C board), component side forward, between the two knob boards' screw paths and 3.8 mm under the boards themselves.
- **Display tabs:** the right-hand tab that holds the display's top edge is at x 50.5 to 56 (was 58 to 68), off the Pi's upper right screw, which a screwdriver now reaches with 2.5 mm to spare. On 19 December, after the builder asked whether the display sat securely, it was held tighter: both tabs come 0.3 mm above the display's top edge instead of 0.5 (`tab_z0`; the tabs' sketches hold their points as numbers, so their two lower points were moved too), a 2 mm, 45-degree lead-in on each tab's lower front edge (`DisplayTabLeadIn`, a chamfer; `tab_lead`) pushes a display that has slid up back onto its stops as the case closes, and the ribbon end's wall is 0.3 mm from the board instead of 1 mm (`ep_flex_clr`; the wall stops 1.7 mm below the ribbon). Back -13.050 mm³ (the tabs 0.2 mm longer, +4.95; the lead-ins, -18.0), Front -7.354 (the shorter lip and stop at the ribbon end).
- **Card plate's strip: a screw and a peg** (27 December, the builder's choice): the first v2b's two pegs were 2 mm long in 3.3 mm holes, and on the builder's print the card plate's left-hand strip lifted off the front plate and let the card out. From 19 to 24 December the model had a flat-head screw at z 47 instead, and until 27 December two 6 mm pegs. Since the spring arm pushes the card against this strip all the time, a screw now holds its top: an M2.5 x 6 pan head at `pin_x` = `(cp_x0 + xc - cav_half) / 2` (64.61, the middle of the strip's solid part) and `cp_top_z` = `tab_z0 + 1.5 mm` (86.6). It passes through `CardPlateHoleTop` and `CardPlateCounterboreTop` (`cs_clear`, `cs_cbore_d` and `cp_cbore`, as the plate's other holes) into `CardTopScrewPilot`, a plain `pilot` hole through the front plate: a boss there would block the display's way into its holder. Its end stops the display sliding up. The peg that is left, `CardPlatePeg1`, is 3 mm across (`pin_d`) and 6 mm long (`pin_len`) in a 3.1 mm hole (`pin_hole_d`, a push fit), with 0.5 mm chamfers on its tip and the hole's mouth (`pin_lead`; `CardPlatePegTips`, `CardPegHoleMouths`). It is at `pin_z1` = `ep_zs - cp_boss_d / 2 - 2.6 mm` (47), in a 7 mm socket behind the plate (`CardPegSocket`, 4 mm long, `pin_socket_len`; open at its end, 2.95 mm in front of the speaker's plate). The plate's left edge stays at the display window's outer edge, where the builder asked for it on 19 December (`cp_x0` = `win_cx + win_w / 2 + win_bev`, 61.025; it was 63.5).
- **Card slot's mouth** (31 December, at the builder's request): `CardFunnel` widens the channel by `funnel_flare` (1.4 mm) at each side over the top `funnel_h`, 6 mm instead of 3. Its sides slope now, as v1's do (`CardFunnelSketch`, an extruded cut; it was a box): square ones would break into the recess of the upper right screw at that depth. 0.81 mm of plastic is left there. Later the same day, also at the builder's request, the cut was made as deep as the whole plate (`cp_t`), so it takes the lips away over those 6 mm as well: a card can lie against the front plate before it has to go behind them. On the right this leaves a lip 5 mm tall between the mouth and the spring arm's slot. `SpringLedges` also bevels the inner edges of the lips' new tops by 0.5 mm, so a card going in cannot catch on them. Plate -57.633 mm³ (6,811.087 to 6,753.454), as worked out: 57.600 for the lips, less 0.750 that the left one's bevel had already taken, and 0.783 for the new bevels. Last, the same day and again at the builder's request, the sides became straight, curving into the lips' tops (`funnel_r`, 4.8 mm) instead of sloping to a corner there; v1's plate has the same shape. The curve is that large because a smaller one comes too near the upper right screw's recess: 0.80 mm is left there now. Plate 6,753.358 mm³ (-0.096; worked out to within 0.01). With the springs pressed back, as a card presses them, the fit check finds nothing touching.
- **Icons on the top** (31 December, at the builder's request, in place of the words POWER, SELECT and VOLUME): a broken ring with a bar in front of the button (`IconPower`), a check mark in front of the Select knob (`IconSelect`) and a speaker with two waves in front of the Volume knob (`IconVolume`), cut `icon_depth` (0.6 mm) deep. Each sketch is one rigid group, so its shape is fixed; two dimensions place its middle: `btn_x` and `icon_power_y` (7.25 mm from the front face), and the knob's axis and `icon_knob_dy` (15.4 mm in front of it). The strokes are 1.2 mm wide (the check mark's 1.4) with about 0.9 mm or more between them, so a 0.4 mm nozzle can draw them. They take 40.364 mm³ away (40.365 by hand); the words took 51.244. The word VOLUME ran onto the rounded corner; the speaker does not. `label_h` is gone and `label_depth` is now `icon_depth`.
- **Card pocket** (26 December, at the builder's request): on the shell's left side, for one to three spare cards on end. `st_gap` 3.2 mm is the room across (0.9 mm a card); `st_leaf_t` and `st_leaf_l` are the leaf spring's thickness and its length to the nose (its force goes with the thickness cubed), `st_bite` how far the nose rests past the wall's face, in `StoreGroove`, and `st_room` how far it can go past three cards. The leaf is drawn in the shape a straight one takes when bent, so three cards push it straight. `StoreBack` and `StoreTab` stop the cards at the back; the front lip's depth `st_lip` follows from the case's depth, `card_w` and the play `st_play` (3.4 mm now): 0.9 mm of it is joined to the shell's rim (`StoreLip`), and the rest stands beside the front plate, `st_plate_gap` away (`StoreLipFront`). Everything is straight along Y, so it prints standing on the bed. Do not make `st_lip` less than `t` + 0.6 mm, or the lip loses its hold on the shell.
- **Card plate's spring arm** (26 December, at the builder's request): `SpringOpening` cuts away the channel's right side and its lip from `sp_z0` to `sp_z1` (30 to 90), and `SpringArm` puts back an arm `sp_t` (1.2 mm) thick, held at both ends, whose middle stands `sp_bite` (1.5 mm) into the channel; `SpringLip` is the lip on it. To change the grip change `sp_bite` first: the force goes with `sp_bite` - 0.6 mm (the card's side play). `sp_slot` (1.6 mm) stops the arm, and `sp_relief` keeps its back 0.2 mm off the front plate.
- **`st_push` and `sp_push`** draw the two springs pushed back by cards. They are 0 in the model and in the print files; the fit check uses STLs made with 3 mm and 1 mm. Leave them at 0 for printing.
- **Knob boards' posts:** each of the four posts under the board is 5.4 mm along it (`enc_stub_half` 2.7 mm) and 5.15 mm across (`enc_fin_out` 3 mm on the side away from the encoder, `enc_fin_in` 2.15 mm toward it, which the encoder's body limits), round its 2.2 mm pilot. They were 4.4 by 4.65 mm until 16 December, when an insert pulled out of one of v1's knob posts on the builder's build.
- The display stays on the front plate, so its 8-pin cable is the only one between the two halves.

```bash
python3 hardware/case/solidcraft/make_stls_v2.py
```

| File | Triangles | Volume (mm³) | md5 |
| --- | ---: | ---: | --- |
| `stl/playbox-case-back-v2b.stl` | 124,644 | 119,679.807 | 2b126be6b2e0d92be7268854da2f0c1d |
| `stl/playbox-case-front-v2b.stl` | 62,044 | 31,220.150 | 8d48c8b9243ab8c0619fbd781ccde870 |
| `stl/playbox-case-card-plate-v2b.stl` | 11,050 | 6,753.712 | 93ae7c9b549261d4040fce60faf3b0ab |
| `print/playbox-v2b-back-shell.stl` | 124,644 | 119,679.808 | 9f33d3f0be2fbd98750c58cb41055905 |
| `print/playbox-v2b-front-plate.stl` | 62,044 | 31,220.150 | 1854122a144ea548f6273985521b1c0b |
| `print/playbox-v2b-card-plate.stl` | 11,050 | 6,753.712 | 119c77157d2e27eb8fc84f5f95f76fae |

SolidCraft measures `Back` 119,704.564, `Front` 31,215.474 and `CardPlate` 6,753.358 mm³ (157.7 cm³ in all, against v2a's 161.7 and v2's 141.5); the STLs' volumes differ by the facets (chord 0.02 mm). The fit check (`check_parts_fit_v2.py` with `CASE_NAME=v2b DIMS_FILE=part_dimensions_v2b.py` and v2b's STLs made with the springs holding cards, `--param "st_push=3 mm" --param "sp_push=1 mm"`) places 92 items: the stand-in parts, their plugs' and wires' rooms, and a 5 mm screwdriver path from every screw head out past the shell's opening (`driver` items, checked against the back shell only and reported `ok` or `BLOCKED`). Nothing touches and no path is blocked; the closest path is the Volume board's, 0.48 mm from the reader's post. None of 12,000 sight lines from the LED gets out through the light hole, and every line looking in through it ends on the lit slope. The Witty Pi's way in and out was stepped through the back shell's STL with every other part in place, and touches nothing. `assembly/playbox-case-v2b.sc` and `assembly/playbox-v2b.sc` (local, not committed) have the model alone and with every part in place.

While the model builds, SolidCraft 0.76 warns that a joined piece does not touch `Back` yet (a step of the card pocket). A later step joins it: each finished part is one piece.

### v2a, the PowerBoost version

`playbox-case-v2a.json` is v2b as it was until 29 December 2026, when the builder asked to save it under this name before the power board changed. It is the same as v2b except for these, for the words on its top (v2b has icons), and for the card slot's mouth, which is 3 mm deep with square sides, behind lips that run up to the top edge:

- **PowerBoost:** at the front, under the reader, component side toward the plate, on two posts joined by a fin and a support, all from the back wall; two M2 x 6 screws from the front. Since 19 December the posts are 10% shorter (41.76 mm, were 46.4; `pb_face` = `t + 11.64 mm`, was `t + 7 mm`), and the one 3.2 mm light hole is centred under the card (`led_x` = `xc`, `led_z` = `(z_b + lip_over) / 2`: 95.5, 11.5) instead of right in front of the blue PWR LED, which the builder found too bright. The LED (106.2, 9.6) is now 13.5 mm behind the front face and 10.9 mm to the side of the hole's axis, so it is never in sight through the 4.9 mm-long hole; the hole shows its glow. The battery's plug goes into its JST socket from above.
- **USB-C board:** since 24 December upright on the back wall behind the PowerBoost, midway between its posts and its support (`uc_x0` = `pb_x0 + (2.54 mm + pb_post_d / 2 + 27.8 mm - pb_thick / 2) / 2 - 7.62 mm`, 79.55, so it follows the PowerBoost; `uc_z0` 5: x 79.6 to 94.8, z 5 to 35.5, its top 1.8 mm under the reader's `ReaderRibB`), its receptacle through an upright slot at x 87.17, z 20.24. The posts, pins, slot and recess all follow those two parameters. Until then it was behind the speaker (30, 10), where the builder found no room for its pins: the magnet stood 8.6 mm in front of the board, and a jumper plug on a header pin takes 16.5 mm. Until the screwdriver check on 15 December it stood beside the battery's bay (x 105), where its upper post was under the Volume board's screws. The parts file now has header plugs and 13 mm of wire room on both of its pad rows (`usbc_plugs_keepout`, `usbc_wire_room`), which it did not have before; in the old place they run into the speaker's magnet and basket, in the new one the nearest thing is the PowerBoost's solder tails, 1.35 mm from the end of the wire room.
- **Amp:** on the back wall at x 86 to 103.8, z 51 to 70 (`amp_x0` 103.78, `amp_z0` 70), component side forward, between the two knob boards' screw paths and above the reader's lower post.
- **No LED holder:** the light hole shows the glow of the PowerBoost's own PWR LED.

| File | Triangles | Volume (mm³) | md5 |
| --- | ---: | ---: | --- |
| `stl/playbox-case-back-v2a.stl` | 144,360 | 123,899.093 | 44fd3f91cbef1d87de41e58269717100 |
| `stl/playbox-case-front-v2a.stl` | 59,840 | 30,946.564 | a0505c57b1f7b98e56a3419077fae567 |
| `stl/playbox-case-card-plate-v2a.stl` | 11,630 | 6,811.322 | 0c76280c1d86b7b7a20e21efd15631cc |
| `print/playbox-v2a-back-shell.stl` | 144,360 | 123,899.095 | 75f1ee8359aa6718d4c6e24cbd771a3b |
| `print/playbox-v2a-front-plate.stl` | 59,840 | 30,946.563 | dbce7396f4a4d63584ec8cf0b8aa1a57 |
| `print/playbox-v2a-card-plate.stl` | 11,630 | 6,811.322 | e5238ad9bd612b080dd664078a4a4f6e |

These hold the same triangles as v2b's files of 27 December, made by SolidCraft 0.68.0; only the name in their headers is new. `make_stls_v2.py --model v2a` makes the same shapes with 0.76.0's facets, so other checksums. SolidCraft measures `Back` 123,931.464, `Front` 30,942.039 and `CardPlate` 6,811.087 mm³. The fit check with `CASE_NAME=v2a DIMS_FILE=part_dimensions_v2a.py` places 85 items; nothing touches and no path is blocked. The PowerBoost's PWR LED is out of sight through the light hole (none of 960 sight lines). `assembly/playbox-case-v2a.sc` and `assembly/playbox-v2a.sc` (local, not committed) have the model alone and with every part in place.

## Notes

- `classify_flags.py` tests inside and outside by the winding number. An earlier version counted ray crossings, and a ray that
  grazed an edge of a finely faceted export misjudged a few faces (683 internal, 2 "model lacks it", 67 elsewhere at 0.01 mm;
  678, 3 and 71 at 0.02 mm). The winding number gives 686 internal and 66 elsewhere for both.
- The MCP server writes only inside its own temporary folder (`--allow-path` widens it), and `batch` reads a script file only
  from there; the files here were copied out.
- On the `XZ` sketch plane, sketch y is -Z; with the back case's Y = -h, a point at height h is written as `-h`. A point
  written as an expression over parameters is fixed and follows them; a plain number is not fixed.
- Every feature that stands on a wall starts 0.6 mm inside it (`embed`), as in the builder, so no join meets a face flush.
- The case README gives the knob hole as 13.6 mm; the v5 mesh's hole is 13.5 mm (24-sided, its corners on a 6.75 mm radius).
