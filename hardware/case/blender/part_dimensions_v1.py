# Sizes (mm) and places of every part of the playBOX, for check_parts_fit_v1.py. It is read by that script, which supplies the
# helpers used below (sbox, cbox, obox, ocyl, zcyl, hcyl, hprism, fit_board, board_to_case) and the frames:
#   shell frame (the back case): x across, z up, h = height above the floor toward the cover (the opening is at h = 72)
#   cover frame: x across, z up, d = depth from the plate's inner face (the outside face is at d = -3)
#
# WHERE THE NUMBERS COME FROM. D = dimensioned drawing or CAD file, T = spec table, R = retailer text, M = measured off the case STL files, A = assumed.
#   case anchors (post centres, hole centres, wall faces)      M  measured from playbox-case-*-v5.stl
#   Gikfun 2 inch 4 ohm 3 W speaker (EK1725, Amazon B01CHYIU26)  D  the maker's dimension drawing https://gikfun.com/cdn/shop/products/EK1725_900x.jpg (plate 52.6, holes 5.4 on a 42 square, magnet 39.5 x 8, overall height 30) and its photos; hole centres re-measured off the drawing (42.4 +/- 0.3 mm); A  plate thickness 1.0, surround stands 5 mm above the plate, basket diameter 44
#   KY-040 board outline and hole/shaft positions              D  scaled from https://components101.com/sites/default/files/inline-images/KY-040-Rotary-Encoder-Dimensions_0.jpg (+/-0.5 mm; no maker drawing exists)
#   KY-040 encoder body, bushing and shaft                     D  Alps EC11 drawing, http://class.ece.iastate.edu/cpre288/resources/docs/EC11.pdf (the clone is not confirmed to match; shaft tip taken at 28.5 above the board as the retail height suggests)
#   KY-040 header (right-angle, pins run outward)              R  https://joy-it.net/files/files/Produkte/COM-KY040RE/COM-KY040RE-Datasheet20201026.pdf, https://www.handsontec.com/dataspecs/module/Rotary%20Encoder.pdf
#   MAX98357A breakout (Adafruit 3006)                         D  board outline 17.78 x 19.05, mounting holes (12.7 apart, 2.54 from the terminal-block edge), the 7-pad header (y_b 2.54, pitch 2.54: VIN, GND, SD, GAIN, DIN, BCLK, LRC from x_b 16.51 down to 1.27) and the terminal block's pads (x_b 7.09 and 10.59): https://raw.githubusercontent.com/adafruit/Adafruit-MAX98357-I2S-Amp-Breakout/master/Adafruit%20MAX98357%20Breakout.brd (read 2026-11-27); terminal block (Adafruit 724, 8.5 tall) https://cdn-shop.adafruit.com/datasheets/19963.pdf; A  the header's plastic body (2.5 tall) and the Dupont housings (8.5 tall) plugged on it, a straight header on the component side
#   USB-C vertical breakout (Adafruit 5993)                    D  board outline 30.48 x 15.24, the four mounting holes (25.4 x 10.16 apart, 2.54 mm in from each edge), the two 8-pad rows JP1 and JP2 (y_b 2.54 and 12.7; GND is pad 1 at x_b 24.13 and VBUS pad 2 at x_b 21.59 in both) and the receptacle at the centre: https://raw.githubusercontent.com/adafruit/Adafruit-USB-Type-C-Vertical-Breakout-PCB/main/Adafruit%20USB%20Type%20C%20Vertical%20Breakout.brd (read 2026-11-27)
#   Raspberry Pi Zero 2 W board, holes and connector positions D  https://pip-assets.raspberrypi.com/categories/584-raspberry-pi-zero-2-w/documents/RP-008358-DS-1-raspberry-pi-zero-2-w-mechanical-drawing.pdf (the drawing gives the connectors' outlines and their centres 12.4, 41.4 and 54.0 mm from the left edge; their HEIGHTS above the board, the SD card's overhang and the cable plugs' sizes are A) ; 40-pin header: https://cdn-shop.adafruit.com/product-files/2822/C4114.CP25412-40G-S116-A.pdf
#   PowerBoost 1000C board outline, holes, JP2 pad row, part bodies  D  the PowerBoost 1000C's PCB data (millimetres to three decimals) as given for this change; A  the board's thickness 1.6, the heights of its parts above the board and the lengths of the solder tails under it
#   PowerBoost 1000C, MAX17048, LiPo 2500 mAh (sizes, prices)  R  https://www.adafruit.com/product/2465 , /5580 , /328 (read 2026-11-25)
#   PN532 V3 reader: board size, mounting holes, pads          D  the builder's own photo of the board's component side with cm and inch rulers beside it (18.35 px/mm, measured with the ruler): 43.2 x 41.2 mm (the spec says 42.7 x 40.4), two plated holes with a 3.35 mm bore and a 5.7 mm pad ring, each about 7.5 mm in from its two nearest edges; a second measurement of the same photo agreed within 0.25 mm. A  the board's thickness 1.6, the height of its parts 4.8 (the old stand-in was a 6.4 mm slab), the screw and washer sizes
#   NFC card (TimesKey NTAG215 cards)                          R  54 x 85 x 0.8 mm: the dimension picture of the builder's own listing (3.35 x 2.13 x 0.03 in)
#   Power button: DMWD 12 mm latching                          A  the seller's listing (Amazon B0C2GBN5MX, read through search results): 12 mm mounting hole, 1NO, latching, pre-soldered cable; a reviewer measured the barrel at about 3/4 in and the wire legs at about 1/4 in. The head (15 x 4.5), nut (16.2 x 3) and body (12.5 across, 21 below the wall) are assumed, a little larger than that
#   Waveshare 2.13 inch e-Paper HAT (V4, Amazon B0D22JJ18B)    D  board 65 x 30.2, glass 59.2 x 29.2 x 1.0, active area 48.55 x 23.7046, viewing area 49.35 x 24.50, border 50.15 x 25.30: https://www.waveshare.com/wiki/2.13inch_e-Paper_HAT_Manual and the panel specification https://files.waveshare.com/upload/4/4e/2.13inch_e-Paper_V4_Specification.pdf (pp. 5-9); glass and connector positions measured off Waveshare's front and back photos (https://www.waveshare.com/img/devkit/LCD/2.13inch-e-Paper-HAT/2.13inch-e-Paper-HAT-details-size.jpg and -details-5.jpg, +/-0.3 mm); A  board thickness 1.6, tape 0.2, connector heights (8-pin 7.0, socket 8.5 standard, flex connector 2.0, chip 1.5, inductor 3.0), the plug and the cable stub
#   (the 2.08 inch OLED of v5 is no longer in the v1 cover; its holder was cut out)
import math

from mathutils import geometry

# ---- anchors measured from the v5 case file -----------------------------------------------------------------------------------------------------------
PI_POSTS = [(12.7, 65.9), (71.4, 65.9), (12.7, 88.9), (71.4, 88.9)]                 # 7.0 mm tall posts
SPK_HOLES = [(27.5, 9.0), (69.5, 9.0), (27.5, 51.0), (69.5, 51.0)]                  # the v1 back case's four speaker bosses, a 42 mm square centred (48.5, 30.0) behind the cover's grille since 2 Dec (it was (42.0, 29.5); v5's four stubs for a Visaton FRWS 5 were removed); tops at h 60.0
SPK_TOP_H = 60.0
SEL_HOLES = [(111.0, 31.0), (111.0, 48.0)]                                          # encoder posts (x, h); the board's top face touches their ends at z = 79.5
VOL_HOLES = [(146.0, 31.0), (146.0, 48.0)]
KNOB_CENTRES = {"select": (102.5, 42.0), "volume": (137.5, 42.0)}                   # knob holes in the top wall: counterbore 21 mm wide, through-hole 13.6 mm, wall z 97 to 100
PCB_TOP_Z = 79.45                                                                   # the post ends are at z = 79.5; 0.05 mm clear so touching faces do not count

# ---- my additions ----------------------------------------------------------------------------------------------------------------------------------------
# The back case's new layout (build_case_v1.py has the same numbers; frames: shell x across, z up, h out from the back wall):
BAT_X0, BAT_H0, BAT_H1, BAT_Z0 = 81.2, 9.0, 59.0, 3.0                               # the battery lies FLAT on the bottom wall: x 81.2 to 141.2 (0.2 mm from the speaker chamber's wall, x 81.0), h 9.0 to 59.0, z 3.0 to 10.3
BATTERY = (7.3, 60.0, 50.0)                                                         # thickness (z), length (x), width (h)
# The PowerBoost 1000C lies flat on two posts and one support, component side toward the cover, turned 180 degrees from the board's own frame: x = PB_X0 - x_b, z = PB_Z0 - y_b (the micro-USB end at the right,
# the pad row on the top edge, the JST socket at the bottom, toward the battery). Board frame (the PCB data, seen from the component side): x_b along the long edge from the micro-USB end, y_b across from the pad-row edge.
PB_L, PB_W, PB_T, PB_CORNER = 36.068, 22.86, 1.6, 2.54
PB_X0, PB_Z0, PB_POST_H = 129.0, 36.0, 7.0
PB_PARTS = {                                  # x_b0, x_b1, y_b0, y_b1, height above the board's component face (A)
    "usba": (29.8, 44.1, 4.35, 19.15, 5.8),
    "jst": (6.67, 14.67, 14.8, 22.3, 6.0),
    "microusb": (-0.58, 5.37, 7.08, 15.4, 2.7),
    "inductor": (21.9, 26.9, 13.4, 18.4, 4.5),
}
PB_TAILS = ((1.8, 5.8, 7.2, 15.6, 2.6), (30.6, 35.1, 4.0, 19.5, 2.6), (11.9, 31.5, 0.3, 2.3, 1.5))     # keep-out volumes under the board: x_b0, x_b1, y_b0, y_b1, depth below the underside (A)
# The amplifier sits inside the speaker chamber directly behind the speaker's magnet, on two 7.5 mm posts (15.0 until 2 December 2026, copied from v5's;
# halving them moved the Dupont plugs from 0.54 to 5.5 mm off the magnet): component side toward the cover, header edge toward the divider, terminal block toward the bottom wall:
# x = AMP_X0 - x_b, z = AMP_ZH - y_b (a turn of 180 degrees). Board frame: x_b across the 17.78 mm width, y_b from the header edge (0) to the terminal-block edge (19.05).
AMP_X0, AMP_ZH, AMP_POST_H = 42.0 + 17.78 / 2, 53.5, 7.5     # the header edge is 1.5 mm from the divider's face (z 55.0): as near as it goes
AMP_HOLES_B = ((2.54, 16.51), (15.24, 16.51))                                      # 12.7 apart (v5's old posts were 13.0 apart)
# The USB-C breakout, turned 90 degrees on 2 Dec (long side up the rear wall) and moved to (155, 25): component side toward the back wall,
# receptacle through the rear wall's opening; x = USBC_X + (y_b - 7.62), z = USBC_Z + (x_b - 15.24), so its GND and VBUS pads are at the top end.
# Until then it lay flat at (149, 18.875) with x = 149 + 15.24 - x_b, z = 18.875 + (y_b - 7.62).
USBC_X, USBC_Z, USBC_POST_H = 155.0, 25.0, 8.3
USBC_HOLES_B = ((2.54, 2.54), (27.94, 2.54), (2.54, 12.7), (27.94, 12.7))
READER_Z = 62.5
# The reader lies with its component side toward the case and its flat back toward the card, on two posts (at its two mounting holes) and two plain pads, READER_POST_H off the plate (build_case_v1.py has the same numbers).
# Photo frame (u right, v up, origin at the board's bottom-left, component side up) -> cover frame: x = XC + PN532[0] / 2 - v, z = READER_Z + PN532[1] / 2 - u (the I2C edge, the photo's top, is on the left as seen from the front).
PN532 = (43.2, 41.2)
PN532_T, PN532_PARTS_H = 1.6, 4.8
PN532_HOLES = ((33.75, 35.77), (7.89, 7.62))
PN532_BORE, PN532_CHAMFER = 3.35, 1.5
READER_POST_H = 6.0
READER_SCREW = (6.0, 0.5, 5.0, 1.6, 4.7)               # M2.5 x 6 mm with an M2.5 washer: length under the head, washer thickness, washer diameter, head height, head diameter
CARD = (54.0, 85.0, 0.8)
Z_B = 20.0
XC = 125.0

# ---- the original parts ----------------------------------------------------------------------------------------------------------------------------------
SPK = dict(plate=52.6, plate_t=1.0, chamfer=4.37, hole=5.4, pitch=42.0, crest_d=46.0, crest_h=5.0, flange_d=50.8, flange_h=2.0, basket_d=44.0, magnet_d=39.5, magnet_h=8.0, depth=30.0)
# Gikfun 2": a 52.6 mm square steel plate (corners cut 4.37 mm each way) with four 5.4 mm holes on a 42 mm square; the rubber surround (50.8 across, the crest 46 across) stands about 5 mm above it;
# behind it a basket (44 across to be safe) and a 39.5 x 8 magnet; 30 mm from the plate's front to the back of the magnet
KY = dict(pcb=(26.2, 18.63, 1.6), holes_uv=[(4.4, 2.5), (21.8, 2.5)], shaft_uv=(16.4, 11.2), body=(12.0, 11.7, 4.5),
          bushing=(7.0, 7.0), shaft=(6.0, 17.0), header_v=(1.9, 12.1), knob=(19.4, 14.2))   # PCB thickness is assumed; shaft = 28.5 above the board top - 11.5 (body + bushing)
PI = dict(pcb=(65.0, 30.0, 1.4), post_h=7.0, header=(50.8, 5.08, 8.6))              # 40-pin header: 2.54 plastic + 6.06 pins above the board
AMP = dict(pcb=(17.78, 19.05, 1.57), terminal=(5.39, 12.39, 12.4, 19.4, 8.5), header=(0.0, 17.78, 1.27, 3.81, 2.5), plug_h=14.0)   # x_b0, x_b1, y_b0, y_b1, height above the board; the terminal block overhangs the board's edge by 0.35; header body and the Dupont connectors standing on it, 14 mm tall with their boots (A)
USBC = dict(pcb=(30.48, 15.24, 1.57), receptacle=(8.94, 3.16, 9.3))                 # the receptacle stands 9.3 above the board's component side, which faces the back wall here; the stand-in has fully rounded ends
BUTTON = dict(head=(15.0, 4.5), bushing=12.0, nut=(16.2, 3.0), body=(12.5, 21.0), legs=(12.0, 8.0))   # across, tall: head above the top face; bushing through the wall; nut on the wall's inner face (across its corners); body below the wall; room for the wire legs and their sleeves below the body (assumed, see above)
BTN_X, BTN_H, TOP_IN, TOP_OUT = 120.0, 15.0, 97.0, 100.0                       # the button's axis in the top wall, centred between the knobs, 15 mm from the back wall; the top wall's inner and outer faces (z)

pi_c = (sum(p[0] for p in PI_POSTS) / 4, sum(p[1] for p in PI_POSTS) / 4)
spk_c = (sum(p[0] for p in SPK_HOLES) / 4, sum(p[1] for p in SPK_HOLES) / 4)
print("[dims] speaker pattern centre", [round(v, 2) for v in spk_c], "| pi centre", [round(v, 2) for v in pi_c], "| amp centre", (AMP_X0 - AMP["pcb"][0] / 2, AMP_ZH - AMP["pcb"][1] / 2), "| usb-c centre", (USBC_X, USBC_Z))

PLACE = []

# ---- Raspberry Pi Zero 2 WH on its four 7 mm posts, TURNED 180 degrees: its 40-pin header is on the lower edge and its three connectors face the top wall ----------------------------------------
# (u, v) is a point of the board as the Raspberry Pi mechanical drawing shows it (u from the left edge, v from the bottom edge; header along the top edge, the ports along the bottom edge);
# turned 180 degrees about the board's centre (the four posts are 58.7 x 23.0 apart and the board's holes 58 x 23, so the pattern fits either way round) it lies at x = pi_c[0] + 32.5 - u, z = pi_c[1] + 15 - v
def pi_x(u):
    return pi_c[0] + PI["pcb"][0] / 2 - u


def pi_z(v):
    return pi_c[1] + PI["pcb"][1] / 2 - v


PI_CONN = dict(          # u0, u1, v0, v1 from the drawing (D), height above the board (A)
    hdmi=(7.0, 17.8, -0.5, 7.0, 3.3),       # mini-HDMI receptacle, centre u 12.4
    usb=(37.65, 45.15, -0.7, 5.3, 2.7),     # micro-USB data port (the middle one), centre u 41.4; v -0.7 is its flange
    pwr=(50.25, 57.75, -0.7, 5.3, 2.7),     # micro-USB power port, centre u 54.0 (no opening in the case: the power comes in on the 5 V pin)
    sd=(1.6, 13.1, 10.9, 22.9, 1.8),        # microSD socket, mouth toward u = 0 (the turned board's right edge)
    csi=(61.6, 65.0, 6.9, 23.1, 1.5),       # camera connector on the board's far short edge
)
PI_PLUG = dict(usb=(12.0, 8.0), hdmi=(17.0, 11.0))      # width, thickness of the moulded end of a typical cable plug (A); the plug's keep-out runs 25 mm straight out of the receptacle's mouth
PI_SD_OVERHANG, PI_SD_CARD = 2.0, (11.0, 1.0)            # how far a seated microSD card sticks out past the board's edge (A), and the card's width and thickness
PI_SD_FINGER = 8.0                                       # keep this much free in front of the card's end, over the card's width, so it can be pinched and pulled out
_pi_top = PI["post_h"] + PI["pcb"][2]
print("[dims] Pi turned 180 degrees: ports at x %.2f (HDMI), %.2f (USB data), %.2f (power); microSD socket x %.2f..%.2f z %.2f..%.2f, card tip x %.2f; pin 1 at (x %.2f, z %.2f)" % (
    pi_x(12.4), pi_x(41.4), pi_x(54.0), pi_x(13.1), pi_x(1.6), pi_z(22.9), pi_z(10.9), pi_x(-PI_SD_OVERHANG), pi_x(8.4), pi_z(25.2)))


def _pi_box(key):
    def build(bm):
        u0, u1, v0, v1, ht = PI_CONN[key]
        sbox(bm, pi_x(u1), pi_x(u0), pi_z(v1), pi_z(v0), _pi_top, _pi_top + ht)
    return build


def _pi_plug(key):
    def build(bm):
        u0, u1, v0, v1, ht = PI_CONN[key]
        w, t = PI_PLUG[key]
        uc, hc = (u0 + u1) / 2, _pi_top + ht / 2
        sbox(bm, pi_x(uc) - w / 2, pi_x(uc) + w / 2, pi_z(v0), pi_z(v0) + 25.0, hc - t / 2, hc + t / 2)
    return build


def _pi_sd_card(bm):
    u0, u1, v0, v1, ht = PI_CONN["sd"]
    vc = (v0 + v1) / 2
    sbox(bm, pi_x(u0), pi_x(-PI_SD_OVERHANG), pi_z(vc + PI_SD_CARD[0] / 2), pi_z(vc - PI_SD_CARD[0] / 2), _pi_top + (ht - PI_SD_CARD[1]) / 2, _pi_top + (ht + PI_SD_CARD[1]) / 2)


def _pi_sd_finger(bm):
    u0, u1, v0, v1, ht = PI_CONN["sd"]
    vc = (v0 + v1) / 2
    sbox(bm, pi_x(-PI_SD_OVERHANG), pi_x(-PI_SD_OVERHANG) + PI_SD_FINGER, pi_z(vc + PI_SD_CARD[0] / 2), pi_z(vc - PI_SD_CARD[0] / 2), _pi_top, 30.0)


PLACE += [
    dict(name="pi_zero_pcb", builder=lambda bm: sbox(bm, pi_c[0] - PI["pcb"][0] / 2, pi_c[0] + PI["pcb"][0] / 2, pi_c[1] - PI["pcb"][1] / 2, pi_c[1] + PI["pcb"][1] / 2, PI["post_h"], PI["post_h"] + PI["pcb"][2]),
         group="pi", color=(0.2, 0.6, 0.3, 1), lift=True),
    dict(name="pi_zero_header", builder=lambda bm: sbox(bm, pi_c[0] - PI["header"][0] / 2, pi_c[0] + PI["header"][0] / 2, pi_c[1] - 11.5 - PI["header"][1] / 2, pi_c[1] - 11.5 + PI["header"][1] / 2,
                                                         PI["post_h"] + PI["pcb"][2], PI["post_h"] + PI["pcb"][2] + PI["header"][2]), group="pi", color=(0.1, 0.1, 0.1, 1)),
    dict(name="pi_hdmi_mini", builder=_pi_box("hdmi"), group="pi", color=(0.62, 0.64, 0.68, 1), lift=True),
    dict(name="pi_usb_data", builder=_pi_box("usb"), group="pi", color=(0.62, 0.64, 0.68, 1), lift=True),
    dict(name="pi_usb_power", builder=_pi_box("pwr"), group="pi", color=(0.62, 0.64, 0.68, 1), lift=True),
    dict(name="pi_sd_socket", builder=_pi_box("sd"), group="pi", color=(0.70, 0.72, 0.76, 1), lift=True),
    dict(name="pi_csi_connector", builder=_pi_box("csi"), group="pi", color=(0.9, 0.9, 0.88, 1), lift=True),
    dict(name="pi_sd_card_end", builder=_pi_sd_card, group="pi", color=(0.15, 0.15, 0.17, 1), lift=True, mine=True),
    dict(name="pi_usb_plug_keepout", builder=_pi_plug("usb"), group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=True),
    dict(name="pi_hdmi_plug_keepout", builder=_pi_plug("hdmi"), group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=True),
    dict(name="pi_sd_finger_keepout", builder=_pi_sd_finger, group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=True),
]

# ---- Gikfun 2": the plate on the four boss tops, the surround standing above it, the basket and the magnet behind it ---------------------------------------------------
_a, _c = SPK["plate"] / 2, SPK["plate"] / 2 - SPK["chamfer"]
_plate_pts = [(spk_c[0] + dx, spk_c[1] + dz) for dx, dz in ((_c, -_a), (_a, -_c), (_a, _c), (_c, _a), (-_c, _a), (-_a, _c), (-_a, -_c), (-_c, -_a))]
_front = SPK_TOP_H + SPK["plate_t"]                                         # the plate's front face
_back = _front - SPK["depth"]                                               # the back of the magnet
_mag_top = _back + SPK["magnet_h"]


def _disc(r, n=40):
    return [(spk_c[0] + r * math.cos(2 * math.pi * k / n), spk_c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def _surround(bm):
    hprism(bm, _disc(SPK["crest_d"] / 2), _front, _front + SPK["crest_h"])
    hprism(bm, _disc(SPK["flange_d"] / 2), _front, _front + SPK["flange_h"])


PLACE += [
    dict(name="speaker_plate", builder=lambda bm: hprism(bm, _plate_pts, SPK_TOP_H, _front), group="spk", color=(0.45, 0.3, 0.1, 1), lift=True),
    dict(name="speaker_surround", builder=_surround, group="spk", color=(0.1, 0.1, 0.1, 1), lift=True),
    dict(name="speaker_basket", builder=lambda bm: hprism(bm, _disc(SPK["basket_d"] / 2), _mag_top, SPK_TOP_H), group="spk", color=(0.55, 0.38, 0.14, 1), lift=True),
    dict(name="speaker_magnet", builder=lambda bm: hprism(bm, _disc(SPK["magnet_d"] / 2), _back, _mag_top), group="spk", color=(0.2, 0.2, 0.22, 1), lift=True),
]

# ---- the two KY-040 modules and their knobs -------------------------------------------------------------------------------------------------------------------
L, W, T = KY["pcb"]
bu, bv, bh = KY["body"]
bd, bhh = KY["bushing"]
sd, shl = KY["shaft"]
su, sv = KY["shaft_uv"]
for tag, case_holes in (("select", SEL_HOLES), ("volume", VOL_HOLES)):
    best = None
    for order in (0, 1):
        holes = KY["holes_uv"] if order == 0 else KY["holes_uv"][::-1]
        th, org = fit_board(holes, case_holes)
        sx, sh = board_to_case(th, org, su, sv)
        kx, kh = KNOB_CENTRES[tag]
        err = math.hypot(sx - kx, sh - kh)
        if best is None or err < best[0]:
            best = (err, th, org, order)
    err, th, org, order = best
    print("[dims] ky040 %s: board angle %.0f deg, shaft lands %.2f mm from the knob-hole centre" % (tag, math.degrees(th), err))
    z_top, z_bot = PCB_TOP_Z, PCB_TOP_Z - T
    PLACE += [
        dict(name="ky040_%s_pcb" % tag, builder=lambda bm, th=th, org=org: obox(bm, org, th, 0, L, 0, W, z_bot, z_top), group="ky_" + tag, color=(0.1, 0.5, 0.2, 1)),
        dict(name="ky040_%s_encoder" % tag, builder=lambda bm, th=th, org=org: obox(bm, org, th, su - bu / 2, su + bu / 2, sv - bv / 2, sv + bv / 2, z_top, z_top + bh), group="ky_" + tag, color=(0.7, 0.7, 0.7, 1)),
        dict(name="ky040_%s_bushing" % tag, builder=lambda bm, th=th, org=org: ocyl(bm, org, th, su, sv, bd / 2, z_top + bh, z_top + bh + bhh), group="ky_" + tag, color=(0.8, 0.8, 0.3, 1)),
        dict(name="ky040_%s_shaft" % tag, builder=lambda bm, th=th, org=org: ocyl(bm, org, th, su, sv, sd / 2, z_top + bh + bhh, z_top + bh + bhh + shl), group="ky_" + tag, color=(0.9, 0.9, 0.9, 1)),
    ]
    # right-angle header on the short edge opposite the encoder (u = 0): plastic body on the board, pins and a plugged-in connector running outward (-u).
    # Only this orientation of the pin row (nearer the edge away from the screw holes) is consistent with the case: the other collides with the encoder post.
    v0, v1 = W - KY["header_v"][1], W - KY["header_v"][0]
    PLACE += [
        dict(name="ky040_%s_header" % tag, builder=lambda bm, th=th, org=org, v0=v0, v1=v1: obox(bm, org, th, 0.3, 3.0, v0 - 1.3, v1 + 1.3, z_top, z_top + 6.0), group="ky_" + tag, color=(0.05, 0.05, 0.05, 1)),
        dict(name="ky040_%s_connector_keepout" % tag, builder=lambda bm, th=th, org=org, v0=v0, v1=v1: obox(bm, org, th, -18.0, 0.3, v0 - 1.3, v1 + 1.3, z_top + 3.0, z_top + 7.5), group="ky_" + tag, role="keepout", color=(1.0, 0.0, 0.5, 1)),
    ]
    kx, kh = KNOB_CENTRES[tag]
    PLACE += [dict(name="knob_%s" % tag, builder=lambda bm, kx=kx, kh=kh: zcyl(bm, kx, kh, KY["knob"][0] / 2, 98.9, 98.9 + KY["knob"][1]), group="ky_" + tag, color=(0.85, 0.65, 0.4, 1))]

# ---- the amplifier: ONE place now (v5's two posts were cut away and the board moved into the speaker chamber), so the two orientations "A" and "B" of the earlier tables are gone ------------------------------------
def amp_xz(xb, yb):
    return AMP_X0 - xb, AMP_ZH - yb


def amp_box(bm, x0, x1, y0, y1, h0, h1):
    xa, za = amp_xz(x0, y0)
    xb, zb = amp_xz(x1, y1)
    sbox(bm, min(xa, xb), max(xa, xb), min(za, zb), max(za, zb), h0, h1)


AMP_PADS_XB = {"VIN": 16.51, "GND": 13.97, "SD": 11.43, "GAIN": 8.89, "DIN": 6.35, "BCLK": 3.81, "LRC": 1.27}   # the 7-pad header (board frame x_b, at y_b 2.54), from the board file
AMP_USED = ("VIN", "GND", "DIN", "BCLK", "LRC")                                    # the five the install guide wires
AMP_PI_PINS = {"VIN": 4, "BCLK": 12, "LRC": 35, "DIN": 40, "GND": 39}              # the Pi header pin each one plugs onto (GND may use pin 20 instead)
DUPONT = (2.54, 2.54, 14.0)                                                         # a Dupont jumper's female end on a pin: width, depth, height on the header's plastic, boot included (A)
_amp_top = AMP_POST_H + AMP["pcb"][2]
_hx0, _hx1, _hy0, _hy1, _hh = AMP["header"]
PLACE += [
    dict(mine=True, name="amp_pcb", builder=lambda bm: amp_box(bm, 0, AMP["pcb"][0], 0, AMP["pcb"][1], AMP_POST_H, _amp_top), group="amp", color=(0.2, 0.4, 0.8, 1), lift=True),
    dict(mine=True, name="amp_terminal", builder=lambda bm: amp_box(bm, AMP["terminal"][0], AMP["terminal"][1], AMP["terminal"][2], AMP["terminal"][3], _amp_top, _amp_top + AMP["terminal"][4]), group="amp", color=(0.1, 0.1, 0.1, 1)),
    dict(mine=True, name="amp_header", builder=lambda bm: amp_box(bm, _hx0, _hx1, _hy0, _hy1, _amp_top, _amp_top + _hh), group="amp", color=(0.05, 0.05, 0.05, 1)),
    dict(mine=True, name="amp_header_pins", builder=lambda bm: [amp_box(bm, xb - 0.32, xb + 0.32, 2.54 - 0.32, 2.54 + 0.32, _amp_top + _hh, _amp_top + _hh + 6.0) for xb in AMP_PADS_XB.values()], group="amp", color=(0.8, 0.7, 0.2, 1)),
    dict(mine=True, name="amp_connectors_keepout", builder=lambda bm: [amp_box(bm, AMP_PADS_XB[n] - DUPONT[0] / 2, AMP_PADS_XB[n] + DUPONT[0] / 2, 2.54 - DUPONT[1] / 2, 2.54 + DUPONT[1] / 2, _amp_top + _hh, _amp_top + _hh + DUPONT[2]) for n in AMP_USED], group="amp", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(mine=True, name="pi_amp_connectors_keepout", builder=lambda bm: [sbox(bm, pi_x(_u) - DUPONT[0] / 2, pi_x(_u) + DUPONT[0] / 2, pi_z(_v) - DUPONT[1] / 2, pi_z(_v) + DUPONT[1] / 2, _pi_top + 2.54, _pi_top + 2.54 + DUPONT[2])
                                                                       for _u, _v in [(8.4 + 2.54 * ((AMP_PI_PINS[n] - 1) // 2), 25.2 if AMP_PI_PINS[n] % 2 else 27.74) for n in AMP_USED]], group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1)),
]

# ---- the USB-C board: component side toward the back wall, receptacle through the rear wall's opening --------------------------------------------------------------------------
def _stadium(cx, cz, w, h, n=14):
    r = h / 2
    pts = []
    for k in range(n + 1):
        a = -math.pi / 2 + math.pi * k / n
        pts.append((cx + w / 2 - r + r * math.cos(a), cz + r * math.sin(a)))
    for k in range(n + 1):
        a = math.pi / 2 + math.pi * k / n
        pts.append((cx - w / 2 + r + r * math.cos(a), cz + r * math.sin(a)))
    return pts


def _turned(pts, cx, cz):
    """The outline turned 90 degrees about (cx, cz), keeping its winding."""
    return [(cx - (z - cz), cz + (x - cx)) for x, z in pts]


PLACE += [
    dict(mine=True, name="usbc_pcb", builder=lambda bm: sbox(bm, USBC_X - USBC["pcb"][1] / 2, USBC_X + USBC["pcb"][1] / 2, USBC_Z - USBC["pcb"][0] / 2, USBC_Z + USBC["pcb"][0] / 2, USBC_POST_H, USBC_POST_H + USBC["pcb"][2]), group="usbc", color=(0.8, 0.2, 0.2, 1), lift=True),
    dict(mine=True, name="usbc_receptacle", builder=lambda bm: hprism(bm, _turned(_stadium(USBC_X, USBC_Z, USBC["receptacle"][0], USBC["receptacle"][1]), USBC_X, USBC_Z), USBC_POST_H - USBC["receptacle"][2], USBC_POST_H), group="usbc", color=(0.7, 0.7, 0.7, 1)),
]

# ---- the power button: a 12 mm latching push button (DMWD, normally open) in the top wall between the knobs; pushed in, it joins the PowerBoost's EN pad to GND,
# which turns the PowerBoost off (so pushed in is off and popped out is on; no resistor). Its head is built 0.05 off the top face and its nut 0.05 off the wall's inner face, so nothing is lifted.
_bh, _bn, _bb, _bl = BUTTON["head"], BUTTON["nut"], BUTTON["body"], BUTTON["legs"]
PLACE += [
    dict(mine=True, name="power_button_head", builder=lambda bm: zcyl(bm, BTN_X, BTN_H, _bh[0] / 2, TOP_OUT + 0.05, TOP_OUT + 0.05 + _bh[1]), group="switch", color=(0.12, 0.12, 0.12, 1)),
    dict(mine=True, name="power_button_bushing", builder=lambda bm: zcyl(bm, BTN_X, BTN_H, BUTTON["bushing"] / 2, TOP_IN, TOP_OUT), group="switch", color=(0.6, 0.6, 0.62, 1)),
    dict(mine=True, name="power_button_nut", builder=lambda bm: zcyl(bm, BTN_X, BTN_H, _bn[0] / 2, TOP_IN - 0.05 - _bn[1], TOP_IN - 0.05), group="switch", color=(0.6, 0.6, 0.62, 1)),
    dict(mine=True, name="power_button_body", builder=lambda bm: zcyl(bm, BTN_X, BTN_H, _bb[0] / 2, TOP_IN - _bb[1], TOP_IN - 0.05 - _bn[1]), group="switch", color=(0.2, 0.2, 0.22, 1)),
    dict(mine=True, name="power_button_legs_keepout", builder=lambda bm: zcyl(bm, BTN_X, BTN_H, _bl[0] / 2, TOP_IN - _bb[1] - _bl[1], TOP_IN - _bb[1]), group="switch", role="keepout", color=(1.0, 0.0, 0.5, 1)),
]

# ---- no power LED since 11 Dec 2026: the PowerBoost's own LEDs show the power state, and the cover keeps only its 3.2 mm hole at (125, 15),
# with no tube behind it. The hole is in front of the PowerBoost's red LOW LED (board LED1 at x_b 5.429, y_b 20.861 -> x 123.57, z 15.14);
# its blue PWR LED (LED2, x_b 33.723, y_b 1.556) is at x 95.28, z 34.44 (Adafruit PowerBoost 1000C Rev B .brd).

# ---- my additions --------------------------------------------------------------------------------------------------------------------------------------------------


def pb_xz(xb, yb):
    return PB_X0 - xb, PB_Z0 - yb


def _pb_box(x0, x1, y0, y1, h0, h1):
    def build(bm):
        xa, za = pb_xz(x0, y0)
        xb2, zb2 = pb_xz(x1, y1)
        sbox(bm, min(xa, xb2), max(xa, xb2), min(za, zb2), max(za, zb2), h0, h1)
    return build


def _pb_board(bm):
    x0, x1, z0, z1, r = PB_X0 - PB_L, PB_X0, PB_Z0 - PB_W, PB_Z0, PB_CORNER
    pts = []
    for cx, cz, a0 in ((x1 - r, z1 - r, 0.0), (x0 + r, z1 - r, 0.5), (x0 + r, z0 + r, 1.0), (x1 - r, z0 + r, 1.5)):
        for k in range(15):
            a = math.pi * (a0 + 0.5 * k / 14)
            pts.append((cx + r * math.cos(a), cz + r * math.sin(a)))
    hprism(bm, pts, PB_POST_H, PB_POST_H + PB_T)


def _pb_part(key):
    x0, x1, y0, y1, ht = PB_PARTS[key]
    return _pb_box(x0, x1, y0, y1, PB_POST_H + PB_T, PB_POST_H + PB_T + ht)


def _pb_tails(bm):
    for x0, x1, y0, y1, depth in PB_TAILS:
        _pb_box(x0, x1, y0, y1, PB_POST_H - depth, PB_POST_H)(bm)


print("[dims] PowerBoost lies flat, turned 180 degrees: board x %.2f..%.2f, z %.2f..%.2f, underside h %.1f; pad row at z %.2f (top edge), JST edge at z %.2f (bottom), micro-USB end at x %.2f" % (PB_X0 - PB_L, PB_X0, PB_Z0 - PB_W, PB_Z0, PB_POST_H, PB_Z0 - 1.27, PB_Z0 - PB_W, PB_X0))


def _reader_xz(u, v):
    return XC + PN532[0] / 2 - v, READER_Z + PN532[1] / 2 - u


READER_HOLES_XZ = [_reader_xz(*h) for h in PN532_HOLES]


def _reader_outline(inset=0.0):
    x0, x1, z0, z1 = XC - PN532[0] / 2 + inset, XC + PN532[0] / 2 - inset, READER_Z - PN532[1] / 2 + inset, READER_Z + PN532[1] / 2 - inset
    c = PN532_CHAMFER
    return [(x0 + c, z0), (x1 - c, z0), (x1, z0 + c), (x1, z1 - c), (x1 - c, z1), (x0 + c, z1), (x0, z1 - c), (x0, z0 + c)]


def _plate_with_holes(bm, outline, holes, d0, d1, seg=32):
    """a closed slab in the cover frame: the outline (x, z) from depth d0 to d1 with a round hole (cx, cz, r) through it for each entry of holes"""
    loops = [list(outline)] + [[(cx + r * math.cos(2 * math.pi * k / seg), cz + r * math.sin(2 * math.pi * k / seg)) for k in range(seg)] for cx, cz, r in holes]
    tris = geometry.tessellate_polygon([[Vector((x, z, 0.0)) for x, z in loop] for loop in loops])
    flat = [p for loop in loops for p in loop]
    lo = [bm.verts.new((CX0 + x, CY_PLATE + d0, z)) for x, z in flat]
    hi = [bm.verts.new((CX0 + x, CY_PLATE + d1, z)) for x, z in flat]
    for a, b, c in tris:
        bm.faces.new((lo[a], lo[b], lo[c]))
        bm.faces.new((hi[a], hi[b], hi[c]))
    start = 0
    for loop in loops:
        n = len(loop)
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((lo[start + i], lo[start + j], hi[start + j], hi[start + i]))
        start += n


def _reader_body(bm):
    """the board (its two 3.35 mm holes through it) on the posts and pads, and over it the envelope of its parts: a block pulled in 1 mm from the edges with a 6 mm well round each screw"""
    _plate_with_holes(bm, _reader_outline(), [(x, z, PN532_BORE / 2) for x, z in READER_HOLES_XZ], READER_POST_H, READER_POST_H + PN532_T)
    _plate_with_holes(bm, _reader_outline(1.0), [(x, z, 3.0) for x, z in READER_HOLES_XZ], READER_POST_H + PN532_T, READER_POST_H + PN532_T + PN532_PARTS_H)


def _reader_screws(bm):
    """an M2.5 x 6 mm screw with a washer through each hole of the board: the shank ends inside the post's insert hole"""
    length, wt, wd, hh, hd = READER_SCREW
    top = READER_POST_H + PN532_T
    for x, z in READER_HOLES_XZ:
        for r, a, b in ((1.25, top + wt - length, top + wt), (wd / 2, top, top + wt), (hd / 2, top + wt, top + wt + hh)):
            pts = [(x + r * math.cos(2 * math.pi * k / 32), z + r * math.sin(2 * math.pi * k / 32)) for k in range(32)]
            lo = [bm.verts.new((CX0 + px, CY_PLATE + a, pz)) for px, pz in pts]
            hi = [bm.verts.new((CX0 + px, CY_PLATE + b, pz)) for px, pz in pts]
            bm.faces.new(lo[::-1])
            bm.faces.new(hi)
            for i in range(32):
                j = (i + 1) % 32
                bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


PLACE += [
    dict(mine=True, name="battery_2500mAh", builder=lambda bm: sbox(bm, BAT_X0, BAT_X0 + BATTERY[1], BAT_Z0, BAT_Z0 + BATTERY[0], BAT_H0, BAT_H1), color=(0.15, 0.35, 0.95, 1), lift=(0.0, 0.0, 0.05)),   # lies on the bottom wall: lifted 0.05 mm in z
    dict(mine=True, name="powerboost_1000c", builder=_pb_board, group="powerboost", color=(0.9, 0.2, 0.2, 1), lift=True),
    dict(mine=True, name="powerboost_usba", builder=_pb_part("usba"), group="powerboost", color=(0.72, 0.74, 0.78, 1), lift=True),
    dict(mine=True, name="powerboost_jst", builder=_pb_part("jst"), group="powerboost", color=(0.96, 0.96, 0.92, 1), lift=True),
    dict(mine=True, name="powerboost_microusb", builder=_pb_part("microusb"), group="powerboost", color=(0.72, 0.74, 0.78, 1), lift=True),
    dict(mine=True, name="powerboost_inductor", builder=_pb_part("inductor"), group="powerboost", color=(0.25, 0.25, 0.28, 1), lift=True),
    dict(mine=True, name="powerboost_tails", builder=_pb_tails, group="powerboost", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=True),
    dict(mine=True, name="pn532_reader", builder=_reader_body, frame="cover", group="pn532", color=(0.95, 0.55, 0.1, 1), lift=True),
    dict(mine=True, name="pn532_screws", builder=_reader_screws, frame="cover", group="pn532", color=(0.55, 0.56, 0.60, 1), lift=True),
]


# The cover is held by four M2.5 screws, one in each corner (the SolidCraft models' lid_* parameters): through a 2.9 mm hole in the cover's plate
# and boss, into a heat-set insert at the top of a boss in the back case. Button head (ISO 7380, A: 4.4 mm across, 1.4 mm tall) seated on the floor
# of a 5.4 mm counterbore 1.7 mm deep, so the head's top is 0.3 mm below the cover's face; shank M2.5 x 14 mm.
LID_SCREW_AXES = [(7.75, 7.75), (162.25, 7.75), (7.75, 92.25), (162.25, 92.25)]
LID_SCREW = (14.0, 4.4, 1.4)                  # length under the head, head diameter, head height (A)
LID_CBORE_FLOOR_D = -3.0 + 1.7                # the counterbore's floor, depth from the plate's inner face
LID_SCREW_RIGHT = (16.0, -3.0 - 2.4 + 1.5)    # the two right-hand screws (since 3 Dec): 16 mm long, their heads on the card plate's counterbores (plate 2.4 thick in front of the cover, 1.5 deep)


def _lid_screws(bm):
    """the four cover screws, as assembled (cover frame): head on the counterbore's floor, shank into the back case's insert"""
    _, hd, hh = LID_SCREW
    for x, z in LID_SCREW_AXES:
        length, floor = (LID_SCREW_RIGHT if x > 85 else (LID_SCREW[0], LID_CBORE_FLOOR_D))
        for r, a, b in ((1.25, floor, floor + length), (hd / 2, floor - hh, floor)):
            pts = [(x + r * math.cos(2 * math.pi * k / 32), z + r * math.sin(2 * math.pi * k / 32)) for k in range(32)]
            lo = [bm.verts.new((CX0 + px, CY_PLATE + a, pz)) for px, pz in pts]
            hi = [bm.verts.new((CX0 + px, CY_PLATE + b, pz)) for px, pz in pts]
            bm.faces.new(lo[::-1])
            bm.faces.new(hi)
            for i in range(32):
                j = (i + 1) % 32
                bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


PLACE += [dict(mine=True, name="cover_screws", builder=_lid_screws, frame="cover", color=(0.55, 0.56, 0.60, 1), lift=(0.0, -0.05, 0.0))]   # heads rest on the counterbores: lifted 0.05 outward


def card_builder(bm):
    """the card, with rounded corners, in its slot (cover frame): back 0.05 mm off the pocket's back wall, bottom 0.05 mm above the bottom wall"""
    r = 3.18
    pts = []
    x0, x1, z0, z1 = XC - CARD[0] / 2, XC + CARD[0] / 2, Z_B + 0.05, Z_B + 0.05 + CARD[1]
    for cx, cz, a0 in ((x1 - r, z1 - r, 0.0), (x0 + r, z1 - r, 0.5), (x0 + r, z0 + r, 1.0), (x1 - r, z0 + r, 1.5)):
        for k in range(11):
            a = math.pi * (a0 + 0.5 * k / 10)
            pts.append((cx + r * math.cos(a), cz + r * math.sin(a)))
    n = len(pts)
    d0, d1 = -3.05 - CARD[2], -3.05                               # since 3 Dec the card lies against the cover's flat front (d = -3), in the card plate's channel; its back 0.05 off
    lo = [bm.verts.new((CX0 + x, CY_PLATE + d0, z)) for x, z in pts]
    hi = [bm.verts.new((CX0 + x, CY_PLATE + d1, z)) for x, z in pts]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


PLACE += [dict(mine=True, name="nfc_card", builder=card_builder, frame="cover", color=(0.16, 0.36, 0.72, 1))]


# ---- the display: Waveshare 2.13 inch e-Paper HAT in the front cover (cover frame: x across, z up, d from the plate's inner face; the glass is against the plate) -----------------------------
EPD = dict(pcb=(65.0, 30.2, 1.6), glass=(59.2, 29.2, 1.0), tape=0.2, glass_x0=2.6, aa_x0=5.35, aa=(48.55, 23.7046), va=(49.35, 24.50), border=(50.15, 25.30),
           win_cx=48.5, zc=70.7, flex_fold=3.0,                 # zc 72.4 until 11 Dec (the display moved 1.7 mm down); flex_fold: how far the panel's
                                                              # folded flex stands past the board's end, 0.7 until 11 Dec, when the builder found it
                                                              # blocked by the end wall (3.0 assumed: a 180-degree FPC bend; each end wall now has an 18 mm gap)
           connector=(21.7, 43.0, 0.3, 7.5, 7.0),      # 8-pin PH2.0, side entry: x from the board's end away from the flex (white housing, 21.3 wide with its end tabs, +/-0.3), z down from the top edge (mouth at 0.3, tabs to 7.5), height (assumed)
           socket=(6.2, 58.1, 1.5, 7.5, 8.5),          # 2 x 20 female, up from the bottom edge
           zif=(56.6, 62.3, 6.6, 22.9, 2.0), ic=(29.5, 36.8, 13.0, 20.2, 1.5), coil=(42.2, 46.6, 18.5, 21.8, 3.0),
           plug_beyond=3.0, plug_stub=3.0, plug_wider=0.5)
EPD["xl"] = EPD["win_cx"] - (EPD["aa_x0"] + EPD["aa"][0] / 2)           # the board's end away from the flex (the flex end is on the +x side seen from the front)
_xl, _zc = EPD["xl"], EPD["zc"]
_zb, _zt, _xr = _zc - EPD["pcb"][1] / 2, _zc + EPD["pcb"][1] / 2, _xl + EPD["pcb"][0]
_d_pcb0 = EPD["tape"] + EPD["glass"][2]
_d_pcb1 = _d_pcb0 + EPD["pcb"][2]
print("[dims] e-paper HAT: board x %.2f..%.2f, z %.2f..%.2f; window centre (%.1f, %.1f)" % (_xl, _xr, _zb, _zt, EPD["win_cx"], _zc))


def _epd_part(key, from_top):
    x0, x1, a, b, h = EPD[key]
    z0, z1 = (_zt - b, _zt - a) if from_top else (_zb + a, _zb + b)
    return _xl + x0, _xl + x1, z0, z1, h


def _epd_box(key, from_top):
    def build(bm):
        x0, x1, z0, z1, h = _epd_part(key, from_top)
        cbox(bm, x0, x1, z0, z1, _d_pcb1, _d_pcb1 + h)
    return build


def _plug(bm):
    x0, x1, z0, z1, h = _epd_part("connector", True)
    cbox(bm, x0 - EPD["plug_wider"], x1 + EPD["plug_wider"], z1, _zt + EPD["plug_beyond"], _d_pcb1, _d_pcb1 + h)
    cbox(bm, x0, x1, _zt + EPD["plug_beyond"], _zt + EPD["plug_beyond"] + EPD["plug_stub"], _d_pcb1 + 1.7, _d_pcb1 + h - 1.0)


PLACE += [
    dict(name="epaper_glass", builder=lambda bm: cbox(bm, _xl + EPD["glass_x0"], _xl + EPD["glass_x0"] + EPD["glass"][0], _zc - EPD["glass"][1] / 2, _zc + EPD["glass"][1] / 2, 0.0, _d_pcb0), frame="cover", group="epaper", color=(0.93, 0.93, 0.90, 1), lift=True, mine=True),
    dict(name="epaper_pcb", builder=lambda bm: cbox(bm, _xl, _xr, _zb, _zt, _d_pcb0, _d_pcb1), frame="cover", group="epaper", color=(0.10, 0.28, 0.62, 1), lift=True),
    dict(name="epaper_flex_fold", builder=lambda bm: cbox(bm, _xr - 0.5, _xr + EPD["flex_fold"], _zc - 7.3, _zc + 7.3, 0.4, _d_pcb1 + 0.4), frame="cover", group="epaper", color=(0.85, 0.55, 0.15, 1), lift=True),
    dict(name="epaper_connector_8pin", builder=_epd_box("connector", True), frame="cover", group="epaper", color=(0.95, 0.95, 0.92, 1), lift=True),
    dict(name="epaper_socket_40pin", builder=_epd_box("socket", False), frame="cover", group="epaper", color=(0.08, 0.08, 0.09, 1), lift=True),
    dict(name="epaper_flex_connector", builder=_epd_box("zif", True), frame="cover", group="epaper", color=(0.75, 0.62, 0.30, 1), lift=True),
    dict(name="epaper_chip", builder=_epd_box("ic", True), frame="cover", group="epaper", color=(0.15, 0.15, 0.15, 1), lift=True),
    dict(name="epaper_inductor", builder=_epd_box("coil", True), frame="cover", group="epaper", color=(0.25, 0.25, 0.28, 1), lift=True),
    dict(name="epaper_plug_keepout", builder=_plug, frame="cover", group="epaper", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=True),
]
