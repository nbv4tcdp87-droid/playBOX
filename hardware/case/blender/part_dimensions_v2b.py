# v2b, the layout the builder chose on 15 Dec 2026, since 29 Dec with the Witty Pi 4 L3V7 power board in place of the PowerBoost 1000C (that
# version is part_dimensions_v2a.py): the speaker, the NFC reader and every board live in the back shell, and the front plate carries
# only the display and a 3 mm LED. Run check_parts_fit_v2.py with DIMS_FILE=part_dimensions_v2b.py CASE_NAME=v2b.
#
# Sizes (mm) and places of every part of the playBOX in the v2 case, for check_parts_fit_v2.py, which supplies the helpers used below
# (box, ycyl, zcyl, yprism, zprism) and runs this file.
#
# One frame for everything, the case model's own: X across (0 at the left face seen from the front), Y depth (0 at the front plate's
# outside face, 52 at the back face; the card plate is in front, at Y -2.4 to 0), Z up (0 at the bottom face).
#
# The parts' own sizes are the ones part_dimensions_v1.py gives, with the same sources and the same assumptions (see its header):
# the Pi Zero 2 W's mechanical drawing, Waveshare's e-Paper HAT pages, the Gikfun speaker's drawing, the KY-040 drawings, the
# Adafruit board files (MAX98357A, USB-C 5993), the builder's PN532 photo, the TimesKey card listing and the
# button seller's listing. Only the places are new, and they follow the case model's parameters
# (solidcraft/playbox-case-v2b.json). The Witty Pi's size is its maker's; where its parts sit was measured from the photo in its manual.
import math

W, H, D, T = 132.0, 101.0, 60.0, 2.5     # H was 96 until 15 Dec      # D was 52 until the builder asked for room for the Pi's and the knobs' wires
WIRE_ROOM_PI = 15.0                  # in front of the Pi's header plugs (since 15 Dec, when the power button moved out of the way)
WIRE_ROOM = 8.0                      # room kept free in front of every Dupont plug, for the wires to bend away (v1 gave the knobs' plugs 8.6 mm)
BACK_IN = D - T                      # the back wall's inner face
SHANK_R = 0.9                        # screws are drawn 1.8 mm thick, inside the 2.2 mm pilot holes they cut their thread in

# ---- Raspberry Pi Zero 2 W on four 4 mm posts on the back wall, turned round: header along its lower edge, ports up -------------------
PI_X0, PI_Z1, PI_POST_H, PI_T = 4.0, H - 5.0, 4.0, 1.4
PI_BACK = BACK_IN - PI_POST_H        # its underside
PI_FACE = PI_BACK - PI_T             # its component side, toward the front
PI_CONN = dict(hdmi=(7.0, 17.8, -0.5, 7.0, 3.3), usb=(37.65, 45.15, -0.7, 5.3, 2.7), pwr=(50.25, 57.75, -0.7, 5.3, 2.7),
               sd=(1.6, 13.1, 10.9, 22.9, 1.8), csi=(61.6, 65.0, 6.9, 23.1, 1.5))     # u0, u1, v0, v1 (the drawing), height
PI_PLUG = dict(usb=(12.0, 8.0), hdmi=(17.0, 11.0))
PI_SD_OVERHANG, PI_SD_CARD, PI_SD_FINGER = 2.0, (11.0, 1.0), 8.0
DUPONT_H = 14.0                      # a Dupont housing on a header pin, boot included, standing on the header's 2.54 mm plastic


def pi_x(u):
    return PI_X0 + 65.0 - u


def pi_z(v):
    return PI_Z1 - v


def _pi_conn(key):
    def build(bm):
        u0, u1, v0, v1, h = PI_CONN[key]
        box(bm, pi_x(u1), pi_x(u0), PI_FACE - h, PI_FACE, pi_z(v1), pi_z(v0))
    return build


def _pi_plug(key):
    def build(bm):
        u0, u1, v0, v1, h = PI_CONN[key]
        w, t = PI_PLUG[key]
        uc, yc = (u0 + u1) / 2, PI_FACE - h / 2
        box(bm, pi_x(uc) - w / 2, pi_x(uc) + w / 2, yc - t / 2, yc + t / 2, pi_z(v0), pi_z(v0) + 25.0)
    return build


def _pi_sd_card(bm):
    u0, u1, v0, v1, h = PI_CONN["sd"]
    vc = (v0 + v1) / 2
    box(bm, pi_x(u0), pi_x(-PI_SD_OVERHANG), PI_FACE - (h + PI_SD_CARD[1]) / 2, PI_FACE - (h - PI_SD_CARD[1]) / 2, pi_z(vc + 5.5), pi_z(vc - 5.5))


PLACE = [
    dict(name="pi_zero_pcb", builder=lambda bm: yplate(bm, rect(PI_X0, PI_X0 + 65.0, PI_Z1 - 30.0, PI_Z1), [(pi_x(u), pi_z(v), 1.375) for u in (3.5, 61.5) for v in (3.5, 26.5)], PI_FACE, PI_BACK),
         group="pi", color=(0.2, 0.6, 0.3, 1), lift=(0, -0.05, 0)),
    dict(name="pi_zero_header", builder=lambda bm: box(bm, PI_X0 + 7.1, PI_X0 + 57.9, PI_FACE - 8.6, PI_FACE, pi_z(26.5) - 2.54, pi_z(26.5) + 2.54), group="pi", color=(0.1, 0.1, 0.1, 1)),
    dict(name="pi_header_plugs_keepout", builder=lambda bm: box(bm, PI_X0 + 7.1, PI_X0 + 57.9, PI_FACE - 2.54 - DUPONT_H, PI_FACE - 2.54, pi_z(26.5) - 2.54, pi_z(26.5) + 2.54),
         group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="pi_header_wire_room", builder=lambda bm: box(bm, PI_X0 + 7.1, PI_X0 + 57.9, PI_FACE - 2.54 - DUPONT_H - WIRE_ROOM_PI, PI_FACE - 2.54 - DUPONT_H, pi_z(26.5) - 2.54, pi_z(26.5) + 2.54),
         group="pi", role="wire_room", color=(1.0, 0.6, 0.8, 1)),
    dict(name="pi_hdmi_mini", builder=_pi_conn("hdmi"), group="pi", color=(0.62, 0.64, 0.68, 1)),
    dict(name="pi_usb_data", builder=_pi_conn("usb"), group="pi", color=(0.62, 0.64, 0.68, 1)),
    dict(name="pi_usb_power", builder=_pi_conn("pwr"), group="pi", color=(0.62, 0.64, 0.68, 1)),
    dict(name="pi_sd_socket", builder=_pi_conn("sd"), group="pi", color=(0.70, 0.72, 0.76, 1)),
    dict(name="pi_csi_connector", builder=_pi_conn("csi"), group="pi", color=(0.9, 0.9, 0.88, 1)),
    dict(name="pi_sd_card_end", builder=_pi_sd_card, group="pi", color=(0.15, 0.15, 0.17, 1)),
    dict(name="pi_usb_plug_keepout", builder=_pi_plug("usb"), group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="pi_hdmi_plug_keepout", builder=_pi_plug("hdmi"), group="pi", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="pi_screws", builder=lambda bm: [(ycyl(bm, pi_x(u), pi_z(v), 2.25, PI_FACE - 1.75, PI_FACE - 0.05), ycyl(bm, pi_x(u), pi_z(v), SHANK_R, PI_FACE - 0.05, PI_FACE + 5.95))
                                              for u, v in ((3.5, 3.5), (61.5, 26.5))], group="pi", color=(0.55, 0.56, 0.60, 1)),   # two M2.5 x 6, the other two holes on pins
]

# ---- Gikfun 2 inch speaker on the front plate's four bosses, its surround 2 mm behind the plate ----------------------------------
SPK = dict(plate=52.6, plate_t=1.0, chamfer=4.37, crest_d=46.0, crest_h=5.0, flange_d=50.8, flange_h=2.0, basket_d=44.0, magnet_d=39.5, magnet_h=8.0, depth=30.0)
SPK_X, SPK_Z, SPK_FRONT = 35.125, 29.3, T + 7.0          # the plate's back face rests on the back shell's three blocks
_a, _c = SPK["plate"] / 2, SPK["plate"] / 2 - SPK["chamfer"]
_spk_pts = [(SPK_X + dx, SPK_Z + dz) for dx, dz in ((_c, -_a), (_a, -_c), (_a, _c), (_c, _a), (-_c, _a), (-_a, _c), (-_a, -_c), (-_c, -_a))]


def _disc(cx, cz, r, n=48):
    return [(cx + r * math.cos(2 * math.pi * k / n), cz + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


_mag_back = SPK_FRONT + SPK["depth"]
PLACE += [
    dict(name="speaker_plate", builder=lambda bm: yplate(bm, _spk_pts, [(SPK_X + sx * 21.0, SPK_Z + sz * 21.0, 2.7) for sx in (-1, 1) for sz in (-1, 1)], SPK_FRONT, SPK_FRONT + SPK["plate_t"]),
         group="spk", color=(0.45, 0.3, 0.1, 1), lift=(0, -0.05, 0)),
    dict(name="speaker_surround", builder=lambda bm: (yprism(bm, _disc(SPK_X, SPK_Z, SPK["crest_d"] / 2), SPK_FRONT - SPK["crest_h"], SPK_FRONT),
                                                      yprism(bm, _disc(SPK_X, SPK_Z, SPK["flange_d"] / 2), SPK_FRONT - SPK["flange_h"], SPK_FRONT)), group="spk", color=(0.1, 0.1, 0.1, 1)),
    dict(name="speaker_basket", builder=lambda bm: yprism(bm, _disc(SPK_X, SPK_Z, SPK["basket_d"] / 2), SPK_FRONT + SPK["plate_t"], _mag_back - SPK["magnet_h"]), group="spk", color=(0.55, 0.38, 0.14, 1)),
    dict(name="speaker_magnet", builder=lambda bm: yprism(bm, _disc(SPK_X, SPK_Z, SPK["magnet_d"] / 2), _mag_back - SPK["magnet_h"], _mag_back), group="spk", color=(0.2, 0.2, 0.22, 1)),
]
# its three screws (lower left, lower right, upper left), M2.5 x 6 pan head with an M3 washer, from the front into the blocks' pilots
SPK_SCREWS = [(SPK_X - 21.0, SPK_Z - 21.0), (SPK_X + 21.0, SPK_Z - 21.0), (SPK_X - 21.0, SPK_Z + 21.0)]


def _spk_screws(bm):
    y = SPK_FRONT - 0.05                                       # the plate's front face, as lifted
    for x, z in SPK_SCREWS:
        ycyl(bm, x, z, 3.5, y - 0.55, y - 0.05)                # M3 washer, 7 mm
        ycyl(bm, x, z, 2.25, y - 2.25, y - 0.55)               # pan head 4.5 x 1.7
        ycyl(bm, x, z, SHANK_R, y - 0.55, y - 0.55 + 6.0)       # M2.5 x 6 shank (drawn inside the 2.2 mm pilot)
PLACE += [dict(name="speaker_screws", builder=_spk_screws, group="spk", color=(0.55, 0.56, 0.60, 1))]

# ---- the e-paper HAT in the front plate's holder, glass against the plate (Y = T) -------------------------------------------------
EPD = dict(pcb=(65.0, 30.2, 1.6), glass=(59.2, 29.2, 1.0), tape=0.2, glass_x0=2.6, aa_x0=5.35, aa=(48.55, 23.7046), va=(49.35, 24.50),
           x0=5.5, z0=54.6, flex_fold=3.0,
           connector=(21.7, 43.0, 0.3, 7.5, 7.0), socket=(6.2, 58.1, 1.5, 7.5, 8.5), zif=(56.6, 62.3, 6.6, 22.9, 2.0), ic=(29.5, 36.8, 13.0, 20.2, 1.5),
           coil=(42.2, 46.6, 18.5, 21.8, 3.0), plug_beyond=3.0, plug_stub=3.0, plug_wider=0.5)
_xl, _zb = EPD["x0"], EPD["z0"]
_xr, _zt = _xl + EPD["pcb"][0], _zb + EPD["pcb"][1]
_zc = (_zb + _zt) / 2
EPD["win_cx"], EPD["zc"] = _xl + EPD["aa_x0"] + EPD["aa"][0] / 2, _zc
_y_pcb0 = T + EPD["tape"] + EPD["glass"][2]
_y_pcb1 = _y_pcb0 + EPD["pcb"][2]


def _epd_part(key, from_top):
    x0, x1, a, b, h = EPD[key]
    z0, z1 = (_zt - b, _zt - a) if from_top else (_zb + a, _zb + b)
    return _xl + x0, _xl + x1, z0, z1, h


def _epd_box(key, from_top):
    def build(bm):
        x0, x1, z0, z1, h = _epd_part(key, from_top)
        box(bm, x0, x1, _y_pcb1, _y_pcb1 + h, z0, z1)
    return build


def _plug(bm):
    x0, x1, z0, z1, h = _epd_part("connector", True)
    box(bm, x0 - EPD["plug_wider"], x1 + EPD["plug_wider"], _y_pcb1, _y_pcb1 + h, z1, _zt + EPD["plug_beyond"])
    box(bm, x0, x1, _y_pcb1 + 1.7, _y_pcb1 + h - 1.0, _zt + EPD["plug_beyond"], _zt + EPD["plug_beyond"] + EPD["plug_stub"])


PLACE += [
    dict(name="epaper_glass", builder=lambda bm: box(bm, _xl + EPD["glass_x0"], _xl + EPD["glass_x0"] + EPD["glass"][0], T, _y_pcb0, _zc - EPD["glass"][1] / 2, _zc + EPD["glass"][1] / 2), group="epaper", color=(0.93, 0.93, 0.90, 1), lift=(0, 0.05, 0.05)),
    dict(name="epaper_pcb", builder=lambda bm: box(bm, _xl, _xr, _y_pcb0, _y_pcb1, _zb, _zt), group="epaper", color=(0.10, 0.28, 0.62, 1), lift=(0, 0.05, 0.05)),
    dict(name="epaper_flex_fold", builder=lambda bm: box(bm, _xr - 0.5, _xr + EPD["flex_fold"], T + 0.4, _y_pcb1 + 0.4, _zc - 7.3, _zc + 7.3), group="epaper", color=(0.85, 0.55, 0.15, 1), lift=(0, 0.05, 0.05)),
    dict(name="epaper_connector_8pin", builder=_epd_box("connector", True), group="epaper", color=(0.95, 0.95, 0.92, 1)),
    dict(name="epaper_socket_40pin", builder=_epd_box("socket", False), group="epaper", color=(0.08, 0.08, 0.09, 1)),
    dict(name="epaper_flex_connector", builder=_epd_box("zif", True), group="epaper", color=(0.75, 0.62, 0.30, 1)),
    dict(name="epaper_chip", builder=_epd_box("ic", True), group="epaper", color=(0.15, 0.15, 0.15, 1)),
    dict(name="epaper_inductor", builder=_epd_box("coil", True), group="epaper", color=(0.25, 0.25, 0.28, 1)),
    dict(name="epaper_plug_keepout", builder=_plug, group="epaper", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="epaper_cable_room", builder=lambda bm: box(bm, _epd_part("connector", True)[0], _epd_part("connector", True)[1], _y_pcb1 + 1.7, _y_pcb1 + 6.0,
                                                          _zt + EPD["plug_beyond"] + EPD["plug_stub"], _zt + EPD["plug_beyond"] + EPD["plug_stub"] + 7.0),
         group="epaper", role="wire_room", color=(1.0, 0.6, 0.8, 1)),   # 7 mm above the plug's stub for the cable to bend back (since 15 Dec)
]

# ---- the two KY-040 boards under the top wall, header and plug toward the front, and their knobs ------------------------------
KY = dict(pcb=(26.2, 18.63, 1.6), holes_uv=[(4.4, 2.5), (21.8, 2.5)], shaft_uv=(16.4, 11.2), body=(12.0, 11.7, 4.5), bushing=(7.0, 7.0), shaft=(6.0, 17.0),
          header_v=(1.9, 12.1), knob=(19.4, 14.2))
KNOBS = {"select": (83.5, D - 14.6), "volume": (115.5, D - 14.6)}
ENC_TOP = H - 20.55                  # the boards' top face


def _ky(xk, yk):
    """board frame -> case: u (from the header end) runs to +Y, v runs to +X; the shaft (16.4, 11.2) lands on (xk, yk)"""
    return lambda u, v: (xk + (v - KY["shaft_uv"][1]), yk + (u - KY["shaft_uv"][0]))


def _ky_box(xk, yk, u0, u1, v0, v1, z0, z1):
    f = _ky(xk, yk)
    (xa, ya), (xb, yb) = f(u0, v0), f(u1, v1)
    return lambda bm: box(bm, min(xa, xb), max(xa, xb), min(ya, yb), max(ya, yb), z0, z1)


for tag, (xk, yk) in KNOBS.items():
    L_, W_, T_ = KY["pcb"]
    su, sv = KY["shaft_uv"]
    bu, bv, bh = KY["body"]
    hv0, hv1 = W_ - KY["header_v"][1], W_ - KY["header_v"][0]
    zt = ENC_TOP
    PLACE += [
        dict(name="ky040_%s_pcb" % tag, builder=_ky_box(xk, yk, 0, L_, 0, W_, zt - T_ - 0.05, zt - 0.05), group="ky_" + tag, color=(0.1, 0.5, 0.2, 1)),
        dict(name="ky040_%s_encoder" % tag, builder=_ky_box(xk, yk, su - bu / 2, su + bu / 2, sv - bv / 2, sv + bv / 2, zt, zt + bh), group="ky_" + tag, color=(0.7, 0.7, 0.7, 1)),
        dict(name="ky040_%s_bushing" % tag, builder=lambda bm, xk=xk, yk=yk: zcyl(bm, xk, yk, KY["bushing"][0] / 2, zt + bh, zt + bh + KY["bushing"][1]), group="ky_" + tag, color=(0.8, 0.8, 0.3, 1)),
        dict(name="ky040_%s_shaft" % tag, builder=lambda bm, xk=xk, yk=yk: zcyl(bm, xk, yk, KY["shaft"][0] / 2, zt + bh + KY["bushing"][1], zt + bh + KY["bushing"][1] + KY["shaft"][1]), group="ky_" + tag, color=(0.9, 0.9, 0.9, 1)),
        dict(name="ky040_%s_header" % tag, builder=_ky_box(xk, yk, 0.3, 3.0, hv0 - 1.3, hv1 + 1.3, zt, zt + 6.0), group="ky_" + tag, color=(0.05, 0.05, 0.05, 1)),
        dict(name="ky040_%s_connector_keepout" % tag, builder=_ky_box(xk, yk, -18.0, 0.3, hv0 - 1.3, hv1 + 1.3, zt + 3.0, zt + 7.5), group="ky_" + tag, role="keepout", color=(1.0, 0.0, 0.5, 1)),
        dict(name="ky040_%s_wire_room" % tag, builder=_ky_box(xk, yk, -18.0 - WIRE_ROOM, -18.0, hv0 - 1.3, hv1 + 1.3, zt + 3.0, H - T - 0.5), group="ky_" + tag, role="wire_room", color=(1.0, 0.6, 0.8, 1)),   # in front of the plug and up to the top wall: the wires bend up
        dict(name="knob_%s" % tag, builder=lambda bm, xk=xk, yk=yk: zcyl(bm, xk, yk, KY["knob"][0] / 2, H - 1.1, H - 1.1 + KY["knob"][1]), group="ky_" + tag, color=(0.85, 0.65, 0.4, 1), lift=(0, 0, 0.05)),
    ]

    def _ky_screws(bm, xk=xk, yk=yk):
        for x, y in ((xk - 8.3, yk - 11.09), (xk - 8.3, yk + 5.79)):     # the case's hangers follow v5's posts (16.88 mm apart), not the drawing's 17.4
            zcyl(bm, x, y, 2.25, zt - T_ - 1.75, zt - T_ - 0.05)    # pan head under the board
            zcyl(bm, x, y, SHANK_R, zt - T_ - 0.05, zt - T_ + 5.95)  # M2.5 x 6 shank
    PLACE += [dict(name="ky040_%s_screws" % tag, builder=_ky_screws, group="ky_" + tag, color=(0.55, 0.56, 0.60, 1))]

# ---- the power button in the top wall --------------------------------------------------------------------------------------------
BUTTON = dict(head=(15.0, 4.5), bushing=12.0, nut=(16.2, 3.0), body=(12.5, 21.0), legs=(12.0, 8.0))
BTN_X, BTN_Y, TOP_IN, TOP_OUT = 99.5, 19.5, H - T, H      # between the knobs since 15 Dec (it was at x 19, y 21, in front of the Pi's header)
_bh, _bn, _bb, _bl = BUTTON["head"], BUTTON["nut"], BUTTON["body"], BUTTON["legs"]
PLACE += [
    dict(name="power_button_head", builder=lambda bm: zcyl(bm, BTN_X, BTN_Y, _bh[0] / 2, TOP_OUT + 0.05, TOP_OUT + 0.05 + _bh[1]), group="switch", color=(0.12, 0.12, 0.12, 1)),
    dict(name="power_button_bushing", builder=lambda bm: zcyl(bm, BTN_X, BTN_Y, BUTTON["bushing"] / 2, TOP_IN, TOP_OUT), group="switch", color=(0.6, 0.6, 0.62, 1)),
    dict(name="power_button_nut", builder=lambda bm: zcyl(bm, BTN_X, BTN_Y, _bn[0] / 2, TOP_IN - 0.05 - _bn[1], TOP_IN - 0.05), group="switch", color=(0.6, 0.6, 0.62, 1)),
    dict(name="power_button_body", builder=lambda bm: zcyl(bm, BTN_X, BTN_Y, _bb[0] / 2, TOP_IN - _bb[1], TOP_IN - 0.05 - _bn[1]), group="switch", color=(0.2, 0.2, 0.22, 1)),
    dict(name="power_button_legs_keepout", builder=lambda bm: zcyl(bm, BTN_X, BTN_Y, _bl[0] / 2, TOP_IN - _bb[1] - _bl[1], TOP_IN - _bb[1]), group="switch", role="keepout", color=(1.0, 0.0, 0.5, 1)),
]

# ---- the battery in its bay on the back wall, behind the speaker's magnet ------------------------------------------------------
BATTERY = (7.3, 50.0, 60.0)                 # across (X), front to back (Y), tall (Z): on edge against the right-hand wall since 15 Dec (balance)
BAT_ZB = 9.5                                # the shelf it stands on
PLACE += [dict(name="battery_2500mAh", builder=lambda bm: box(bm, W - T - 0.05 - BATTERY[0], W - T - 0.05, BACK_IN - 0.05 - BATTERY[1], BACK_IN - 0.05, BAT_ZB + 0.05, BAT_ZB + 0.05 + BATTERY[2]), color=(0.15, 0.35, 0.95, 1))]

# ---- Witty Pi 4 L3V7 flat on the back wall under the Pi, component side toward the front plate (since 29 Dec): x = WP_X1 - u, z = WP_Z1 - v,
# u from the battery socket's end, v from the 40-pin socket's edge. The board is 65 x 30 mm (its maker's figure) and its holes are the Pi
# Zero's. The places of its parts were measured from the top and bottom photos in the maker's manual (page 8; 21.9 pixels to the mm, the
# holes and the 2.54 mm pin rows agree with the Pi Zero's to 0.3 mm). Their heights are estimates: the maker gives 7 mm for the whole board.
WP_X1, WP_Z1, WP_POST_H, WP_T = 115.1, 35.2, 4.0, 1.6
WP_BACK = BACK_IN - WP_POST_H
WP_FACE = WP_BACK - WP_T
WP_PARTS = {"battery_socket": (0.0, 7.9, 11.4, 20.6, 6.0), "usbc_unused": (6.6, 15.6, 24.6, 32.0, 3.4), "inductor": (19.5, 26.6, 22.0, 30.0, 4.6),
            "socket_40pin": (7.1, 57.9, 0.96, 6.04, 5.0), "switch": (59.0, 65.0, 13.2, 17.6, 3.6), "switch_lever": (65.0, 66.4, 14.0, 16.6, 2.2),
            "small_parts": (8.5, 58.5, 7.0, 21.9, 2.8)}      # u0, u1, v0, v1, height
WP_COL1 = 56.63                              # u of pins 1 and 2; pins 13 and 14 are six columns on. Leads go to pins 2, 3, 5, 7, 8, 9, 11, 14
WP_SOCKET_H = WP_PARTS["socket_40pin"][4]
WIRE_ROOM_WP = 13.0
WP_PLUG = 5.5                                # room beyond the board's end for the battery's PH plug and the bend of its wires


def _wp(u0, u1, v0, v1, y0, y1):
    return lambda bm: box(bm, WP_X1 - max(u0, u1), WP_X1 - min(u0, u1), y0, y1, WP_Z1 - max(v0, v1), WP_Z1 - min(v0, v1))


def _wp_screws(bm):
    for u, v in WP_SCREWS:
        ycyl(bm, WP_X1 - u, WP_Z1 - v, 2.25, WP_FACE - 1.75, WP_FACE - 0.05)
        ycyl(bm, WP_X1 - u, WP_Z1 - v, SHANK_R, WP_FACE - 0.05, WP_FACE + 5.95)


def _wp_solder(bm):
    """solder and wires on the back's 5V and GND pads (P2), on both sides of the SWITCH, GND, VOUT and CATHODE pads (P3), and the ends of the leads' pins"""
    _wp(0.8, 3.8, 13.0, 20.4, WP_BACK, WP_BACK + 3.0)(bm)
    _wp(26.6, 44.4, 27.0, 29.6, WP_BACK, WP_BACK + 2.0)(bm)
    _wp(26.7, 44.4, 27.0, 29.6, WP_FACE - 3.0, WP_FACE)(bm)
    _wp(WP_COL1 - 15.24 - 0.5, WP_COL1 + 0.5, 1.7, 5.3, WP_BACK, WP_BACK + 2.0)(bm)


WP_SCREWS = ((3.5, 3.5), (3.5, 26.5))        # M2.5 x 6; the other end is held by the shell's two hooks
_wp_u = (WP_COL1 - 15.24 - 1.27, WP_COL1 + 1.27)
PLACE += [
    dict(name="witty_pcb", builder=lambda bm: yplate(bm, rect(WP_X1 - 65.0, WP_X1, WP_Z1 - 30.0, WP_Z1), [(WP_X1 - u, WP_Z1 - v, 1.375) for u in (3.5, 61.5) for v in (3.5, 26.5)], WP_FACE, WP_BACK),
         group="witty", color=(0.12, 0.14, 0.2, 1), lift=(0, -0.05, 0)),
    dict(name="witty_screws", builder=_wp_screws, group="witty", color=(0.55, 0.56, 0.60, 1)),
    dict(name="witty_solder_keepout", builder=_wp_solder, group="witty", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=(0, -0.05, 0)),
    dict(name="witty_battery_plug_keepout", builder=_wp(-WP_PLUG, 0.0, 11.4, 20.6, WP_FACE - 6.0, WP_FACE), group="witty", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="witty_plugs_keepout", builder=_wp(*_wp_u, 0.96, 6.04, WP_FACE - WP_SOCKET_H - DUPONT_H, WP_FACE - WP_SOCKET_H), group="witty", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="witty_wire_room", builder=_wp(*_wp_u, 0.96, 6.04, WP_FACE - WP_SOCKET_H - DUPONT_H - WIRE_ROOM_WP, WP_FACE - WP_SOCKET_H - DUPONT_H), group="witty", role="wire_room", color=(1.0, 0.6, 0.8, 1)),
] + [dict(name="witty_" + k, builder=_wp(*WP_PARTS[k][:4], WP_FACE - WP_PARTS[k][4], WP_FACE), group="witty",
          color={"socket_40pin": (0.08, 0.08, 0.09, 1), "battery_socket": (0.93, 0.92, 0.86, 1), "small_parts": (0.3, 0.32, 0.38, 1)}.get(k, (0.72, 0.74, 0.78, 1)), lift=(0, -0.05, 0)) for k in WP_PARTS]

# ---- the power light: a 3 mm LED (3.0 mm body, 3.8 mm flange, 5.3 mm long) lying in its holder on the front plate, right of the light hole -------
LED_HOLE = (95.5, 11.5)                      # the light hole, centred under the card
LED_AXIS_Y, LED_SEAT_X = T + 2.2, LED_HOLE[0] + 5.0 + 4.5       # its axis, and the front of its flange


def _xcyl(bm, y, z, rad, x0, x1, seg=40):
    pts = [(y + rad * math.cos(2 * math.pi * k / seg), z + rad * math.sin(2 * math.pi * k / seg)) for k in range(seg)]
    _prism(bm, pts, lambda p: (x0, p[0], p[1]), lambda p: (x1, p[0], p[1]))


def _led(bm):
    x, y, z = LED_SEAT_X + 0.1, LED_AXIS_Y, LED_HOLE[1]
    _xcyl(bm, y, z, 1.9, x, x + 1.0)
    _xcyl(bm, y, z, 1.5, x - 2.8, x)
    for k in range(4):                                       # the dome
        a, b = math.pi / 2 * k / 4, math.pi / 2 * (k + 1) / 4
        _xcyl(bm, y, z, 1.5 * math.cos(a), x - 2.8 - 1.5 * math.sin(b), x - 2.8 - 1.5 * math.sin(a))


PLACE += [
    dict(name="led_3mm", builder=_led, group="led", color=(0.75, 0.9, 1.0, 1)),
    dict(name="led_wires_keepout", builder=lambda bm: box(bm, LED_SEAT_X + 1.2, LED_SEAT_X + 16.0, LED_AXIS_Y - 0.6, LED_AXIS_Y + 2.0, LED_HOLE[1] - 1.6, LED_HOLE[1] + 1.6), group="led", role="keepout", color=(1.0, 0.0, 0.5, 1)),
]

# ---- the USB-C board (Adafruit 5993), component side toward the back wall, receptacle through it: x = UC_X0 + x_b, z = UC_Z1 - y_b -----
UC_X0, UC_Z1, UC_POST_H = 89.4, 51.4, 7.8       # v2b: on its side above the Witty Pi's right-hand end (since 29 Dec; upright behind the PowerBoost before)
UC_FACE = BACK_IN - UC_POST_H
UC_C = (UC_X0 + 15.24, UC_Z1 - 7.62)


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


def _uc_screws(bm):
    for xb, yb in ((2.54, 2.54), (27.94, 12.7)):
        x, z = UC_X0 + xb, UC_Z1 - yb
        ycyl(bm, x, z, 2.25, UC_FACE - 1.57 - 1.75, UC_FACE - 1.57 - 0.05)
        ycyl(bm, x, z, SHANK_R, UC_FACE - 1.57 - 0.05, UC_FACE - 1.57 + 5.95)


PLACE += [
    dict(name="usbc_pcb", builder=lambda bm: yplate(bm, rect(UC_X0, UC_X0 + 30.48, UC_Z1 - 15.24, UC_Z1), [(UC_X0 + xb, UC_Z1 - yb, 1.25) for xb in (2.54, 27.94) for yb in (2.54, 12.7)], UC_FACE - 1.57, UC_FACE),
         group="usbc", color=(0.8, 0.2, 0.2, 1), lift=(0, -0.05, 0)),
    dict(name="usbc_receptacle", builder=lambda bm: yprism(bm, _stadium(UC_C[0], UC_C[1], 8.94, 3.16), UC_FACE, UC_FACE + 9.3), group="usbc", color=(0.7, 0.7, 0.7, 1), lift=(0, -0.05, 0)),
    dict(name="usbc_screws", builder=_uc_screws, group="usbc", color=(0.55, 0.56, 0.60, 1)),
]
# since 24 Dec: header pins on the board's front face, in both of its 8-pad rows (y_b 2.54 and 12.7, x_b 6.35 to 24.13), each with a
# Dupont plug, and the room for their wires to bend. The builder found no room for them behind the speaker, where they were not checked.
WIRE_ROOM_UC = 13.0


def _uc_rows(y0, y1):
    return lambda bm: [box(bm, UC_X0 + 6.35 - 1.27, UC_X0 + 24.13 + 1.27, y0, y1, UC_Z1 - yb - 1.27, UC_Z1 - yb + 1.27) for yb in (2.54, 12.7)]


_uc_plug = UC_FACE - 1.57 - 2.54 - DUPONT_H
PLACE += [
    dict(name="usbc_plugs_keepout", builder=_uc_rows(_uc_plug, UC_FACE - 1.57), group="usbc", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=(0, -0.05, 0)),
    dict(name="usbc_wire_room", builder=_uc_rows(_uc_plug - WIRE_ROOM_UC, _uc_plug), group="usbc", role="wire_room", color=(1.0, 0.6, 0.8, 1), lift=(0, -0.05, 0)),
]

# ---- the amp (MAX98357A), component side toward the front: x = AMP_X0 - x_b, z = AMP_Z0 - y_b (header along the top edge) ---------------
AMP_X0, AMP_Z0, AMP_POST_H = 103.78, 75.0, 4.0     # v2b (since 15 Dec): between the knob boards' screw paths; 5 mm higher since 29 Dec, for the USB-C board under it
AMP_BACK = BACK_IN - AMP_POST_H
AMP_FACE = AMP_BACK - 1.57
AMP = dict(pcb=(17.78, 19.05), terminal=(5.39, 12.39, 12.4, 19.4, 8.5), header=(0.0, 17.78, 1.27, 3.81, 2.5))
AMP_PADS_XB = {"VIN": 16.51, "GND": 13.97, "SD": 11.43, "GAIN": 8.89, "DIN": 6.35, "BCLK": 3.81, "LRC": 1.27}
AMP_USED = ("VIN", "GND", "DIN", "BCLK", "LRC")


def _amp(xb0, xb1, yb0, yb1, y0, y1):
    return lambda bm: box(bm, AMP_X0 - max(xb0, xb1), AMP_X0 - min(xb0, xb1), y0, y1, AMP_Z0 - max(yb0, yb1), AMP_Z0 - min(yb0, yb1))


_t = AMP["terminal"]
_h = AMP["header"]
PLACE += [
    dict(name="amp_pcb", builder=lambda bm: yplate(bm, rect(AMP_X0 - 17.78, AMP_X0, AMP_Z0 - 19.05, AMP_Z0), [(AMP_X0 - xb, AMP_Z0 - 16.51, 1.25) for xb in (2.54, 15.24)], AMP_FACE, AMP_BACK),
         group="amp", color=(0.2, 0.4, 0.8, 1), lift=(0, -0.05, 0)),
    dict(name="amp_terminal", builder=_amp(_t[0], _t[1], _t[2], _t[3], AMP_FACE - _t[4], AMP_FACE), group="amp", color=(0.1, 0.1, 0.1, 1)),
    dict(name="amp_header", builder=_amp(_h[0], _h[1], _h[2], _h[3], AMP_FACE - _h[4], AMP_FACE), group="amp", color=(0.05, 0.05, 0.05, 1)),
    dict(name="amp_connectors_keepout", builder=lambda bm: [_amp(AMP_PADS_XB[n] - 1.27, AMP_PADS_XB[n] + 1.27, 2.54 - 1.27, 2.54 + 1.27, AMP_FACE - _h[4] - DUPONT_H, AMP_FACE - _h[4])(bm) for n in AMP_USED],
         group="amp", role="keepout", color=(1.0, 0.0, 0.5, 1)),
    dict(name="amp_wire_room", builder=lambda bm: [_amp(AMP_PADS_XB[n] - 1.27, AMP_PADS_XB[n] + 1.27, 2.54 - 1.27, 2.54 + 1.27, AMP_FACE - _h[4] - DUPONT_H - WIRE_ROOM, AMP_FACE - _h[4] - DUPONT_H)(bm) for n in AMP_USED],
         group="amp", role="wire_room", color=(1.0, 0.6, 0.8, 1)),
    dict(name="amp_screw", builder=lambda bm: (ycyl(bm, AMP_X0 - 2.54, AMP_Z0 - 16.51, 2.25, AMP_FACE - 1.75, AMP_FACE - 0.05), ycyl(bm, AMP_X0 - 2.54, AMP_Z0 - 16.51, SHANK_R, AMP_FACE - 0.05, AMP_FACE + 5.95)),
         group="amp", color=(0.55, 0.56, 0.60, 1)),
]


# ---- the PN532 reader in the back shell (v2b): on two posts from the back wall, turned a quarter turn from v2, its flat back 3 mm
# behind the front plate, two screws from the front; the front plate's two pads stand just clear of its other two corners ------------
PN532, PN532_T, PN532_PARTS_H, PN532_CHAMFER = (43.2, 41.2), 1.6, 4.8, 1.5
PN532_HOLES = ((33.75, 35.77), (7.89, 7.62))
XC, READER_Z, READER_POST_H = 95.5, H - 40.0, 3.0
READER_X = XC + 3.0                          # the reader sits 3 mm right of the card's middle (since 15 Dec)
_rd_y0 = T + READER_POST_H


def _reader_xz(u, v):
    """photo frame -> case (since 15 Dec): its I2C pads on the right, neither post under a knob board's screws"""
    return READER_X - PN532[1] / 2 + v, READER_Z - PN532[0] / 2 + u


READER_HOLES_XZ = [_reader_xz(*h) for h in PN532_HOLES]


def _reader_outline(inset=0.0):
    x0, x1 = READER_X - PN532[1] / 2 + inset, READER_X + PN532[1] / 2 - inset
    z0, z1 = READER_Z - PN532[0] / 2 + inset, READER_Z + PN532[0] / 2 - inset
    c = PN532_CHAMFER
    return [(x0 + c, z0), (x1 - c, z0), (x1, z0 + c), (x1, z1 - c), (x1 - c, z1), (x0 + c, z1), (x0, z1 - c), (x0, z0 + c)]


def _reader_body(bm):
    yplate(bm, _reader_outline(), [(x, z, 3.35 / 2) for x, z in READER_HOLES_XZ], _rd_y0, _rd_y0 + PN532_T)
    yplate(bm, _reader_outline(1.0), [(x, z, 3.0) for x, z in READER_HOLES_XZ], _rd_y0 + PN532_T, _rd_y0 + PN532_T + PN532_PARTS_H)   # parts, with a 6 mm well round each hole


def _reader_screw(bm):
    y = _rd_y0 - 0.05                                     # its flat back, as lifted
    for x, z in READER_HOLES_XZ:
        ycyl(bm, x, z, 2.5, y - 0.55, y - 0.05)           # M2.5 washer
        ycyl(bm, x, z, 2.35, y - 2.15, y - 0.55)          # pan head
        ycyl(bm, x, z, SHANK_R, y - 0.55, y - 0.55 + 6.0)  # M2.5 x 6 shank, into the post


PLACE += [
    dict(name="pn532_reader", builder=_reader_body, group="pn532", color=(0.95, 0.55, 0.1, 1), lift=(0, -0.05, 0)),
    dict(name="pn532_screw", builder=_reader_screw, group="pn532", color=(0.55, 0.56, 0.60, 1)),
]

# ---- the NFC card in the card plate's channel, against the front plate's face ------------------------------------------------------------
CARD = (54.0, 85.0, 0.8)
Z_B = H + 5.0 - CARD[1]


def _card(bm):                                # since 26 Dec against the channel's left side, where the card plate's spring arm holds it
    r = 3.18
    x0, x1, z0, z1 = XC - 0.25 - CARD[0] / 2, XC - 0.25 + CARD[0] / 2, Z_B + 0.05, Z_B + 0.05 + CARD[1]
    pts = []
    for cx, cz, a0 in ((x1 - r, z1 - r, 0.0), (x0 + r, z1 - r, 0.5), (x0 + r, z0 + r, 1.0), (x1 - r, z0 + r, 1.5)):
        for k in range(11):
            a = math.pi * (a0 + 0.5 * k / 10)
            pts.append((cx + r * math.cos(a), cz + r * math.sin(a)))
    yprism(bm, pts, -0.05 - CARD[2], -0.05)


PLACE += [dict(name="nfc_card", builder=_card, color=(0.16, 0.36, 0.72, 1))]

# ---- since 26 Dec: three spare cards standing in the pocket on the shell's left side, against its wall, 0.9 mm apart (the card plate's card_t:
# a 0.8 mm card and its label), and the way they come out, straight up by a card's height (stored_cards_keepout). The pocket's leaf spring and
# the card plate's spring arm press on the cards, so check with STLs made holding cards: make_stls_v2.py --param st_push=3mm --param
# sp_push=1mm --out-dir DIR --print-dir DIR. In the STLs as printed, nfc_card touches card_plate and stored_cards touches back: the springs' grip.
STORE_N, STORE_PITCH = 3, 0.9                # the pocket is 3.2 mm across
STORE_Y0 = 3.4 + 0.5                         # the lip's inner face and half the 1 mm play
STORE_Z0 = 8.0 + T                           # the pocket's floor


def _stored(spans, z0, z1, r=3.18):
    y0, y1 = STORE_Y0, STORE_Y0 + CARD[0]
    pts = []
    for cy, cz, a0 in ((y1 - r, z1 - r, 0.0), (y0 + r, z1 - r, 0.5), (y0 + r, z0 + r, 1.0), (y1 - r, z0 + r, 1.5)):
        for k in range(11):
            a = math.pi * (a0 + 0.5 * k / 10)
            pts.append((cy + r * math.cos(a), cz + r * math.sin(a)))

    def build(bm):
        for x0, x1 in spans:
            _prism(bm, pts, lambda p: (x0, p[0], p[1]), lambda p: (x1, p[0], p[1]))
    return build


PLACE += [
    dict(name="stored_cards", builder=_stored([(-0.05 - k * STORE_PITCH - CARD[2], -0.05 - k * STORE_PITCH) for k in range(STORE_N)], STORE_Z0, STORE_Z0 + CARD[1]), group="store", color=(0.16, 0.36, 0.72, 1), lift=(0, 0, 0.05)),
    dict(name="stored_cards_keepout", builder=_stored([(-0.05 - STORE_N * STORE_PITCH, -0.05)], STORE_Z0 + CARD[1] + 0.1, STORE_Z0 + 2 * CARD[1]), group="store", role="keepout", color=(1.0, 0.0, 0.5, 1), lift=(0, 0, 0.05)),
]

# ---- the six screws through the front: four case screws in the corners (two through the card plate) and the card plate's own two: M2.5 x 10
# in its lower left corner and, since 27 Dec, M2.5 x 6 at the top of its left-hand strip, just above the display, into the front plate alone ----
CS = 5.5
CASE_SCREWS = [(CS, CS, 1.7), (CS, H - CS, 1.7), (W - CS, CS, -0.9), (W - CS, H - CS, -0.9), (68.5, 8.0, -0.9), (64.6125, 86.6, -0.9, 6.0)]     # x, z, the head's seat (Y), length if not 10


def _case_screws(bm):
    for x, z, seat, *length in CASE_SCREWS:
        ycyl(bm, x, z, 2.2, seat - 1.45, seat - 0.05)          # button head 4.4 x 1.4
        ycyl(bm, x, z, SHANK_R, seat - 0.05, seat - 0.05 + (length[0] if length else 10.0))     # M2.5


PLACE += [dict(name="front_screws", builder=_case_screws, group="front_screws", color=(0.55, 0.56, 0.60, 1))]


# ---- screwdriver paths (since 15 Dec): a 5 mm round path from each screw's head out to where the driver comes from, checked against
# the back shell only (the front plate and the card plate are off while the inside is fitted). Screws driven from the front run out
# past the shell's opening; the knob boards' screws are driven up from below, with a stubby driver: 45 mm of room is asked for. ---------
DRIVER_R, STUBBY = 2.5, 45.0


def _front_paths(points, head_y):
    return lambda bm: [ycyl(bm, x, z, DRIVER_R, -5.0, head_y) for x, z in points]


PLACE += [
    dict(name="driver_pi", builder=_front_paths([(pi_x(3.5), pi_z(3.5)), (pi_x(61.5), pi_z(26.5))], PI_FACE - 1.8), role="driver", color=(0.2, 0.9, 0.9, 1)),
    dict(name="driver_usbc", builder=_front_paths([(UC_X0 + xb, UC_Z1 - yb) for xb, yb in ((2.54, 2.54), (27.94, 12.7))], UC_FACE - 1.57 - 1.8), role="driver", color=(0.2, 0.9, 0.9, 1)),
    dict(name="driver_amp", builder=_front_paths([(AMP_X0 - 2.54, AMP_Z0 - 16.51)], AMP_FACE - 1.8), role="driver", color=(0.2, 0.9, 0.9, 1)),
    dict(name="driver_witty", builder=_front_paths([(WP_X1 - u, WP_Z1 - v) for u, v in WP_SCREWS], WP_FACE - 1.8), role="driver", color=(0.2, 0.9, 0.9, 1)),
    dict(name="driver_reader", builder=_front_paths(READER_HOLES_XZ, _rd_y0 - 2.25), role="driver", color=(0.2, 0.9, 0.9, 1)),
    dict(name="driver_speaker", builder=_front_paths(SPK_SCREWS, SPK_FRONT - 2.35), role="driver", color=(0.2, 0.9, 0.9, 1)),
]
for tag, (xk, yk) in KNOBS.items():
    PLACE += [dict(name="driver_ky040_" + tag, builder=lambda bm, xk=xk, yk=yk: [zcyl(bm, xk - 8.3, y, DRIVER_R, ENC_TOP - KY["pcb"][2] - 1.8 - STUBBY, ENC_TOP - KY["pcb"][2] - 1.8)
                                                                               for y in (yk - 11.09, yk + 5.79)], role="driver", color=(0.2, 0.9, 0.9, 1))]
