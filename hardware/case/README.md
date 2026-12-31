# playBOX case

![v1 (left) and v2b (right) at the same scale, each with its card plate in blue](images/case-v2-vs-v1.jpg)

v1 was called v7 until 31 December 2026. Only the name changed: a part printed as v7 is a v1 part.

## Which files to print

| Case | Files | Status | Guide |
| --- | --- | --- | --- |
| **v1, as printed** | [print/v1-as-printed/](print/v1-as-printed/) | The first set, from early December 2026. The player in use was printed from these files. | [v1 guide](../../docs/case-build-guide.md) |
| **v1, with fixes** | [back case](print/playbox-v1-back-case.stl), [front cover](print/playbox-v1-front-cover.stl), [card plate](print/playbox-v1-card-plate.stl) | Not printed yet. See the changes below. | [v1 guide](../../docs/case-build-guide.md) |
| **v2b, the smaller case, for the Witty Pi** | [back shell](print/playbox-v2b-back-shell.stl), [front plate](print/playbox-v2b-front-plate.stl), [card plate](print/playbox-v2b-card-plate.stl) | Not printed yet. | [v2b guide](../../docs/case-build-guide-v2.md) |
| **v2a, the smaller case, for the PowerBoost** | [back shell](print/playbox-v2a-back-shell.stl), [front plate](print/playbox-v2a-front-plate.stl), [card plate](print/playbox-v2a-card-plate.stl) | An early print led to fixes; the files as they are now have not been printed. | [v2a guide](../../docs/case-build-guide-v2a.md) |

You also need two knobs: ones you buy, or [playbox-case-knob-v5.stl](stl/playbox-case-knob-v5.stl) printed twice.

Every file in `print/` is already turned the way it prints, and none needs supports. Use at least three perimeters. PETG suits v2a and v2b better than PLA, because their card holders are printed springs. Do not mix parts from different sets. The one exception: the v2a and v2b card plates each fit both.

**Choose the case by the power board:** v1 and v2a are made for the PowerBoost 1000C, v2b for the Witty Pi 4 L3V7. v2b's mount was drawn from the maker's outline and the photo in the board's manual, so check the real board's holes against a Pi Zero's before you print the back shell.

v2b has icons on its top instead of words: a check mark for the Select knob, a speaker for the Volume knob and the power sign for the button.

![The top of v2b, with an icon in front of each knob and the button](images/case-v2-top-icons.jpg)

## What changed in v1 since it was printed

- The four posts under the knobs are 8 mm round instead of 7. On the first build a heat-set insert pulled out of one.
- The battery bay is 1 mm longer, for the battery's lead.
- The display sits 1.7 mm lower, and its holder has gaps at the ends, so the ribbon and cable have room.
- The card is held 1 mm tighter at each side.
- The mouth at the top of the card slot is twice as deep (6 mm), so cards are easier to slide in. The new card plate also fits the cover of the older set.
- The separate power light is gone; the hole under the card shows the PowerBoost's low-battery light.

If you print the older set, press the inserts into the knob posts slowly and let them cool before you drive the screws.

**Fitting the PowerBoost in v1:** it only goes one way round, with its micro-USB end on the right and its battery socket facing down. Its holes are about 2.4 mm across, so an M2.5 screw may not fit; use M2.

## The other folders

- `stl/`: the same parts where they sit in the assembled player, and the original v5 case (made for an OLED display that the software no longer drives).
- `solidcraft/`: the parametric models as scripts, and the programs that turn them into STLs ([notes](solidcraft/README.md)).
- `blender/`: the program that built the first v1 from the v5 files, and the checks that every part fits.
- [DESIGN-NOTES.md](DESIGN-NOTES.md): every measurement, where it came from, and what was checked.
