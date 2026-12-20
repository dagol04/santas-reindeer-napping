#!/usr/bin/env python3
"""One wordless picture: Santa's reindeer napping on Christmas Eve.

Stdlib-only procedural drawing. Renders at 2x and box-downsamples for
soft edges, then writes a deterministic PNG. No network, no fonts,
no text anywhere in the image.
"""
import math
import os
import struct
import zlib

W = H = 1024
SS = 2
IW, IH = W * SS, H * SS
buf = bytearray(IW * IH * 3)
TX = TY = 0.0
_alpha_tables = {}  # figure translation, set around a figure's drawing


def clamp(v):
    return 0 if v < 0 else 255 if v > 255 else int(v)


def blend(x, y, color, alpha=1.0):
    if x < 0 or y < 0 or x >= IW or y >= IH or alpha <= 0:
        return
    i = (y * IW + x) * 3
    if alpha >= 1.0:
        buf[i], buf[i + 1], buf[i + 2] = color
    else:
        a = alpha
        buf[i] = clamp(buf[i] * (1 - a) + color[0] * a)
        buf[i + 1] = clamp(buf[i + 1] * (1 - a) + color[1] * a)
        buf[i + 2] = clamp(buf[i + 2] * (1 - a) + color[2] * a)


def mix(c1, c2, t):
    return tuple(clamp(c1[i] * (1 - t) + c2[i] * t) for i in range(3))


# ---------- primitive shapes (coords in final-image units) ----------

def span(y, x0, x1, color, alpha=1.0):
    """Fill one internal scanline span, clipped to the canvas."""
    if y < 0 or y >= IH:
        return
    x0 = max(0, int(math.ceil(x0)))
    x1 = min(IW - 1, int(math.floor(x1)))
    if x1 < x0:
        return
    i = (y * IW + x0) * 3
    n = x1 - x0 + 1
    if alpha >= 1.0:
        buf[i:i + n * 3] = bytes(color) * n
    else:
        key = (color, round(alpha, 4))
        tables = _alpha_tables.get(key)
        if tables is None:
            ia = 1.0 - alpha
            tables = [bytes(int(v * ia + c * alpha) for v in range(256))
                      for c in color]
            _alpha_tables[key] = tables
        end = i + n * 3
        for c in range(3):
            buf[i + c:end:3] = bytes(buf[i + c:end:3]).translate(tables[c])


def ellipse(cx, cy, rx, ry, color, alpha=1.0, rot=0.0):
    cx, cy = cx + TX, cy + TY
    if rot:
        # rotated: solve the quadratic per scanline
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        ca, sa = math.cos(rot), math.sin(rot)
        rad = max(rx, ry) + 2
        for y in range(int(cy - rad), int(cy + rad) + 1):
            dy = y - cy
            # (a*dx + b)^2/rx^2 + (c*dx + d)^2/ry^2 <= 1 in dx
            a, b = ca, dy * sa
            c, d = -sa, dy * ca
            qa = a * a / (rx * rx) + c * c / (ry * ry)
            qb = 2 * (a * b / (rx * rx) + c * d / (ry * ry))
            qc = b * b / (rx * rx) + d * d / (ry * ry) - 1
            disc = qb * qb - 4 * qa * qc
            if disc < 0:
                continue
            root = math.sqrt(disc)
            span(y, cx + (-qb - root) / (2 * qa), cx + (-qb + root) / (2 * qa),
                 color, alpha)
        return
    cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
    for y in range(int(cy - ry), int(cy + ry) + 1):
        t = (y - cy) / ry
        if abs(t) > 1:
            continue
        dx = rx * math.sqrt(1 - t * t)
        span(y, cx - dx, cx + dx, color, alpha)


def circle(cx, cy, r, color, alpha=1.0):
    ellipse(cx, cy, r, r, color, alpha)


def polygon(points, color, alpha=1.0):
    pts = [((x + TX) * SS, (y + TY) * SS) for x, y in points]
    ys = [p[1] for p in pts]
    for y in range(int(min(ys)), int(max(ys)) + 1):
        nodes = []
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > y) != (yj > y):
                nodes.append((xj - xi) * (y - yi) / (yj - yi) + xi)
            j = i
        nodes.sort()
        for k in range(0, len(nodes) - 1, 2):
            span(y, nodes[k], nodes[k + 1], color, alpha)


def capsule(x1, y1, x2, y2, width, color, alpha=1.0):
    # stamp discs along the segment; spacing keeps edges smooth
    dist = math.hypot(x2 - x1, y2 - y1)
    steps = max(1, int(dist / max(1.5, width * 0.22)))
    r = width / 2
    for i in range(steps + 1):
        t = i / steps
        circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, color, alpha)


def bezier(p0, p1, p2, p3, width, color, alpha=1.0, steps=36):
    prev = p0
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        pt = (
            mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * p3[0],
            mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * p3[1],
        )
        capsule(prev[0], prev[1], pt[0], pt[1], width, color, alpha)
        prev = pt


def arc(cx, cy, r, a0, a1, width, color, alpha=1.0, ry=None):
    ry = r if ry is None else ry
    steps = max(12, int(abs(a1 - a0) * r / 4))
    prev = None
    for i in range(steps + 1):
        a = a0 + (a1 - a0) * i / steps
        pt = (cx + r * math.cos(a), cy + ry * math.sin(a))
        if prev:
            capsule(prev[0], prev[1], pt[0], pt[1], width, color, alpha)
        prev = pt


def ring(cx, cy, r, width, color, alpha=1.0):
    arc(cx, cy, r, 0, math.tau, width, color, alpha)


def glow(cx, cy, r, color, strength=0.5):
    steps = 28
    for i in range(steps, 0, -1):
        circle(cx, cy, r * i / steps, color, strength / steps * 1.55)


def star(cx, cy, r, color=(255, 244, 200), alpha=0.9):
    polygon([(cx, cy - r), (cx + r * 0.28, cy - r * 0.28), (cx + r, cy),
             (cx + r * 0.28, cy + r * 0.28), (cx, cy + r),
             (cx - r * 0.28, cy + r * 0.28), (cx - r, cy),
             (cx - r * 0.28, cy - r * 0.28)], color, alpha)


# ---------- palette ----------
INK = (43, 30, 46)
BROWN = (146, 92, 58)
BROWN_D = (110, 66, 40)
BROWN_L = (186, 130, 84)
CREAM = (246, 224, 188)
RED = (196, 42, 52)
RED_D = (146, 28, 42)
GOLD = (244, 183, 64)
SNOW = (238, 244, 252)
SNOW_SH = (186, 205, 236)
PINE = (24, 74, 66)
PINE_D = (16, 52, 52)


def pine(x, base, h, color=PINE):
    w = h * 0.34
    capsule(x, base, x, base - h * 0.16, h * 0.045, (74, 48, 38))
    for i, (yy, ww) in enumerate([(0.12, 1.0), (0.38, 0.78), (0.62, 0.55)]):
        top = base - h * (yy + 0.42)
        bot = base - h * yy
        polygon([(x - w * ww, bot), (x + w * ww, bot), (x, top)], color)
        # snow dusting on each tier
        polygon([(x - w * ww * 0.55, bot - h * 0.055), (x + w * ww * 0.4, bot - h * 0.055),
                 (x, top + h * 0.16)], SNOW, 0.32)


def gift(x, y, w, h, body, ribbon, rot=0.0):
    # axis-aligned gift with lid + bow (rot kept for future nudges)
    polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], body)
    polygon([(x - 4, y - 10), (x + w + 4, y - 10), (x + w + 4, y + 2), (x - 4, y + 2)],
            mix(body, (255, 255, 255), 0.18))
    capsule(x + w / 2, y - 10, x + w / 2, y + h, 9, ribbon)
    ellipse(x + w / 2 - 13, y - 18, 15, 9, ribbon, rot=-0.5)
    ellipse(x + w / 2 + 13, y - 18, 15, 9, ribbon, rot=0.5)


def bell(x, y, r=13):
    glow(x, y, r * 2.1, (255, 205, 90), 0.35)
    circle(x, y, r, GOLD)
    circle(x - r * 0.35, y - r * 0.4, r * 0.32, (255, 236, 170))
    capsule(x - r * 0.55, y + r * 0.45, x + r * 0.55, y + r * 0.45, 4, (150, 100, 30))
    circle(x, y + r * 0.72, r * 0.22, (120, 78, 24))


def draw():
    # --- sky ---
    top, mid, low = (18, 24, 66), (42, 52, 112), (96, 96, 150)
    for y in range(IH):
        t = y / IH
        c = mix(top, mid, t / 0.55) if t < 0.55 else mix(mid, low, (t - 0.55) / 0.45)
        row = bytes(c) * IW
        buf[y * IW * 3:(y + 1) * IW * 3] = row

    # stars (fixed pseudo-random layout, deterministic)
    seed = 1234567
    for _ in range(150):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        x = seed % 1000 + 12
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        y = seed % 430 + 14
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        r = 1.6 + (seed % 30) / 12
        if (x - 862) ** 2 + (y - 138) ** 2 > 120 ** 2:
            star(x, y, r, alpha=0.55 + (seed % 40) / 100)

    # moon + halo, top right
    glow(862, 138, 150, (250, 230, 170), 0.55)
    circle(862, 138, 74, (252, 240, 196))
    circle(838, 118, 13, (238, 220, 168))
    circle(884, 164, 10, (238, 220, 168))
    circle(856, 178, 7, (238, 220, 168))
    # sleepy moon face: closed eye + small smile
    arc(838, 136, 13, 0.15 * math.pi, 0.85 * math.pi, 5, (176, 150, 104))
    arc(884, 136, 13, 0.15 * math.pi, 0.85 * math.pi, 5, (176, 150, 104))
    arc(862, 152, 15, 0.2 * math.pi, 0.8 * math.pi, 5, (176, 150, 104))

    # distant hills + pine forest silhouette
    ellipse(180, 700, 520, 210, (74, 92, 140))
    ellipse(880, 690, 520, 230, (64, 84, 132))
    for x, h in [(40, 250), (105, 320), (168, 225), (905, 300), (968, 240), (838, 205)]:
        pine(x, 640, h, PINE_D)
    for x, h in [(66, 300), (982, 330)]:
        pine(x, 700, h, PINE)

    # --- snow ground ---
    ellipse(512, 1010, 760, 330, SNOW)
    ellipse(250, 880, 430, 150, (246, 250, 255))
    ellipse(820, 905, 420, 145, SNOW)
    # soft blue drifts / shadows
    ellipse(430, 845, 360, 62, SNOW_SH, 0.55)
    ellipse(820, 745, 210, 36, SNOW_SH, 0.5)

    # ================= sleigh (right, waiting) =================
    # warm lantern glow behind sleigh
    glow(918, 470, 150, (255, 190, 90), 0.8)
    # gift sack bulging behind seat
    ellipse(838, 468, 108, 104, (122, 74, 52))
    ellipse(838, 468, 108, 104, (0, 0, 0), 0.0)
    ellipse(805, 430, 66, 58, (148, 94, 64))
    capsule(780, 392, 838, 356, 20, (96, 58, 40))
    capsule(838, 356, 884, 398, 20, (96, 58, 40))
    ellipse(838, 360, 30, 18, (170, 112, 74))
    polygon([(856, 500), (902, 492), (908, 540), (862, 548)], (150, 100, 70))
    capsule(856, 500, 908, 540, 4, (110, 72, 48))
    capsule(902, 492, 862, 548, 4, (110, 72, 48))
    gift(742, 430, 62, 56, (36, 130, 110), GOLD)
    gift(884, 408, 56, 52, (84, 96, 190), (255, 150, 170))
    gift(800, 372, 52, 46, RED, CREAM)
    # sleigh body: curved red hull
    polygon([(676, 560), (700, 640), (760, 682), (920, 682), (978, 610),
             (986, 528), (930, 560), (760, 566), (700, 540)], RED)
    polygon([(676, 560), (700, 640), (760, 682), (920, 682), (978, 610),
             (986, 528), (962, 540), (930, 622), (770, 646), (724, 612),
             (700, 552)], RED_D, 0.55)
    # gold trim swoosh + curl at the front (left end faces reindeer)
    bezier((688, 566), (790, 612), (900, 606), (972, 548), 13, GOLD)
    arc(686, 540, 34, -0.4 * math.pi, 1.25 * math.pi, 15, GOLD)
    circle(686, 540, 12, (255, 220, 130))
    # seat back
    polygon([(918, 560), (918, 452), (952, 442), (978, 528), (962, 566)], RED_D)
    capsule(918, 456, 956, 446, 16, GOLD)
    # runners
    bezier((660, 724), (780, 748), (920, 742), (992, 700), 13, (120, 84, 44))
    bezier((660, 724), (640, 700), (648, 672), (676, 664), 13, (120, 84, 44))
    capsule(742, 680, 726, 730, 12, (120, 84, 44))
    capsule(918, 680, 928, 728, 12, (120, 84, 44))
    # lantern hanging at sleigh front
    capsule(956, 446, 956, 470, 6, INK)
    glow(956, 512, 82, (255, 196, 96), 0.9)
    polygon([(934, 480), (978, 480), (972, 544), (940, 544)], (70, 52, 44))
    polygon([(942, 490), (970, 490), (966, 534), (946, 534)], (255, 214, 120))
    ellipse(956, 512, 9, 16, (255, 244, 190))
    capsule(930, 478, 982, 478, 9, INK)
    ring(956, 466, 11, 5, INK)

    # ================= Santa (waiting, checking watch) =================
    global TX, TY
    TX, TY = 96, -158
    sx = 618
    # shadow + tapping-boot motion arcs
    ellipse(sx + 6, 782, 86, 20, SNOW_SH, 0.7)
    arc(sx + 74, 758, 30, -0.5, 0.9, 6, (140, 160, 205), 0.8)
    arc(sx + 74, 758, 48, -0.5, 0.9, 6, (140, 160, 205), 0.55)
    # legs / boots (one boot raised mid-tap)
    capsule(sx - 26, 690, sx - 30, 758, 44, RED)
    capsule(sx + 30, 690, sx + 52, 742, 44, RED)
    ellipse(sx - 38, 770, 36, 16, (44, 34, 40))
    ellipse(sx + 76, 748, 38, 16, (44, 34, 40), rot=-0.35)
    # round belly coat
    ellipse(sx, 596, 84, 112, RED)
    ellipse(sx, 596, 84, 112, (0, 0, 0), 0.0)
    ellipse(sx - 26, 560, 46, 72, (214, 66, 72), 0.8)
    capsule(sx, 512, sx, 690, 20, CREAM)
    capsule(sx - 78, 640, sx + 78, 640, 26, (52, 38, 36))   # belt
    polygon([(sx - 20, 624), (sx + 20, 624), (sx + 20, 656), (sx - 20, 656)], GOLD)
    polygon([(sx - 11, 632), (sx + 11, 632), (sx + 11, 648), (sx - 11, 648)], (52, 38, 36))
    arc(sx, 668, 72, 0.15 * math.pi, 0.85 * math.pi, 12, CREAM, ry=34)
    # arm on hip (left)
    bezier((sx - 70, 548), (sx - 122, 580), (sx - 116, 648), (sx - 72, 660), 38, RED)
    circle(sx - 70, 662, 20, (244, 190, 150))
    # arm raised holding pocket watch (right)
    bezier((sx + 68, 548), (sx + 128, 528), (sx + 140, 470), (sx + 122, 438), 38, RED)
    circle(sx + 120, 434, 20, (244, 190, 150))
    capsule(sx + 120, 434, sx + 120, 462, 5, GOLD)
    glow(sx + 120, 492, 44, (255, 230, 160), 0.5)
    circle(sx + 120, 492, 31, GOLD)
    circle(sx + 120, 492, 24, (255, 250, 238))
    capsule(sx + 120, 492, sx + 120, 476, 5, INK)
    capsule(sx + 120, 492, sx + 134, 498, 5, INK)
    circle(sx + 120, 492, 4, RED)
    # head, beard, hat
    ellipse(sx, 470, 62, 76, CREAM)                          # beard mass
    ellipse(sx, 438, 46, 42, (248, 198, 158))                # face
    ellipse(sx - 44, 500, 26, 52, (250, 248, 244))
    ellipse(sx + 44, 500, 26, 52, (250, 248, 244))
    ellipse(sx, 528, 40, 34, (250, 248, 244))
    circle(sx - 30, 452, 13, (244, 150, 140), 0.65)          # cheeks
    circle(sx + 30, 452, 13, (244, 150, 140), 0.65)
    circle(sx, 452, 11, (238, 150, 128))                     # nose
    # eyes glancing sideways toward reindeer (left), brows raised
    circle(sx - 19, 434, 6, INK)
    circle(sx + 15, 434, 6, INK)
    arc(sx - 17, 422, 13, 1.15 * math.pi, 1.9 * math.pi, 7, (210, 200, 190))
    arc(sx + 17, 422, 13, 1.1 * math.pi, 1.85 * math.pi, 7, (210, 200, 190))
    arc(sx, 486, 15, 1.2 * math.pi, 1.8 * math.pi, 6, (170, 100, 96))  # impatient frown
    ellipse(sx, 402, 54, 20, CREAM)                          # hat brim
    polygon([(sx - 50, 400), (sx + 50, 400), (sx + 66, 318), (sx + 96, 352),
             (sx + 40, 330), (sx - 6, 344)], RED)
    circle(sx + 98, 356, 19, CREAM)                          # pom-pom

    TX = TY = 0.0

    # ================= reindeer (foreground, fast asleep) =================
    # ground shadow / nest hollow in snow
    ellipse(392, 822, 330, 52, SNOW_SH, 0.45)
    ellipse(392, 806, 300, 48, (250, 252, 255))
    # striped pillow the head is parked on
    ellipse(168, 736, 128, 44, (214, 228, 246), rot=0.10)
    ellipse(168, 728, 122, 40, (250, 252, 255), rot=0.10)
    ellipse(96, 730, 34, 26, (214, 228, 246), rot=0.10)
    # tail
    ellipse(668, 640, 44, 30, CREAM, rot=0.7)
    ellipse(656, 628, 34, 24, BROWN_L, rot=0.7)
    # far legs folded under
    capsule(560, 748, 668, 772, 52, BROWN_D)
    ellipse(684, 776, 34, 20, (70, 48, 40))
    # body: big lying barrel
    ellipse(420, 668, 272, 148, BROWN)
    ellipse(400, 622, 238, 112, BROWN_L, 0.75)
    ellipse(330, 576, 120, 62, BROWN, 0.9)
    ellipse(330, 566, 104, 50, BROWN_L, 0.65)
    ellipse(452, 738, 196, 70, CREAM, 0.9)                   # pale belly
    # haunch curve
    arc(560, 668, 104, -0.45 * math.pi, 0.55 * math.pi, 9, BROWN_D, 0.55, ry=118)
    # near hind leg stretched out, hoof up (totally relaxed)
    bezier((540, 736), (620, 780), (700, 786), (756, 762), 58, BROWN)
    ellipse(772, 756, 36, 22, (70, 48, 40), rot=-0.4)
    capsule(742, 742, 764, 766, 8, CREAM, 0.8)
    # near front leg folded, chin resting near it
    bezier((268, 730), (220, 782), (168, 796), (118, 788), 54, BROWN)
    ellipse(104, 786, 34, 20, (70, 48, 40), rot=0.25)

    # neck sweeping down to resting head
    bezier((300, 590), (238, 560), (196, 580), (176, 628), 118, BROWN)
    bezier((300, 616), (246, 596), (210, 612), (192, 648), 84, BROWN_L, 0.7)

    # antlers (behind head): two sprawling racks, one flopped sideways
    antler = (196, 152, 104)
    for pts, wdt in [
        ([(196, 520), (168, 424), (150, 330)], 20),
        ([(176, 452), (112, 404), (76, 348)], 15),
        ([(160, 382), (104, 352), (78, 300)], 13),
        ([(152, 338), (196, 286), (214, 232)], 13),
        ([(258, 506), (300, 414), (338, 330)], 20),
        ([(286, 442), (352, 404), (398, 356)], 15),
        ([(316, 378), (378, 356), (420, 316)], 13),
        ([(336, 336), (330, 272), (352, 222)], 13),
    ]:
        for a, b in zip(pts, pts[1:]):
            capsule(a[0], a[1], b[0], b[1], wdt, antler)
        circle(pts[-1][0], pts[-1][1], wdt / 2, antler)
    # a tiny Santa hat hooked on one antler tip
    polygon([(330, 238), (376, 224), (402, 258), (362, 252)], RED)
    capsule(332, 240, 364, 254, 14, CREAM)
    circle(404, 260, 13, CREAM)
    # ornaments dangling from antlers
    for x, y, c in [(96, 380, RED), (392, 388, (52, 150, 160)), (206, 262, GOLD)]:
        capsule(x, y - 34, x, y - 12, 4, GOLD)
        circle(x, y, 15, c)
        circle(x - 5, y - 5, 5, (255, 255, 255), 0.75)

    # ears: one flopped down over the eye line
    ellipse(292, 548, 58, 26, BROWN_D, rot=0.55)
    ellipse(292, 548, 38, 15, (232, 170, 150), rot=0.55)
    ellipse(150, 522, 52, 24, BROWN_D, rot=-0.7)
    ellipse(150, 522, 33, 13, (232, 170, 150), rot=-0.7)

    # head resting low, muzzle pointing left-down
    ellipse(212, 616, 112, 92, BROWN, rot=0.28)
    ellipse(196, 590, 88, 66, BROWN_L, 0.8, rot=0.28)
    # muzzle
    ellipse(134, 664, 55, 41, (232, 198, 158), rot=0.35)
    ellipse(126, 652, 39, 28, (244, 216, 178), rot=0.35)
    # glowing red nose, dimmed by sleep
    glow(90, 688, 56, (255, 90, 80), 0.75)
    circle(90, 688, 26, (222, 44, 52))
    circle(81, 678, 9, (255, 170, 160))
    # nostril + contented mouth + tongue tip
    circle(128, 686, 5, (166, 118, 92))
    circle(148, 678, 5, (166, 118, 92))
    arc(112, 698, 9, 0.1 * math.pi, 0.9 * math.pi, 5, (150, 96, 80))
    bezier((100, 720), (128, 732), (152, 726), (166, 710), 6, (120, 72, 58))
    # closed eye: happy downward curve + lashes
    arc(214, 592, 30, 0.12 * math.pi, 0.88 * math.pi, 8, INK)
    for dx, tilt in [(-24, -7), (0, 0), (24, 7)]:
        capsule(214 + dx, 614, 214 + dx + tilt, 628, 5, INK)
    # rosy cheek + brow
    circle(250, 656, 19, (238, 140, 128), 0.5)
    # forelock tuft
    for dx, dy in [(-26, -6), (0, -16), (26, -6)]:
        ellipse(222 + dx, 532 + dy, 24, 15, BROWN_D, rot=dx / 40)

    # ---- harness, HALF ON (the gag) ----
    # red collar around neck, buckled, with bells
    bezier((318, 548), (286, 618), (292, 690), (338, 736), 34, RED)
    bezier((318, 548), (286, 618), (292, 690), (338, 736), 10, GOLD)
    for bx, by in [(300, 612), (306, 664), (330, 712)]:
        bell(bx, by, 14)
    # body strap: on over the back, then loose end dangling unbuckled
    bezier((452, 536), (492, 596), (500, 656), (486, 706), 30, RED)
    bezier((452, 536), (492, 596), (500, 656), (486, 706), 9, GOLD)
    bell(492, 616, 14)
    # loose end: unbuckled, swinging free with its open buckle
    bezier((486, 706), (520, 758), (512, 812), (470, 844), 24, RED_D)
    ring(458, 852, 23, 9, GOLD)
    capsule(458, 829, 458, 852, 7, GOLD)
    # second strap half-slipped off the rump, hanging crooked
    bezier((596, 552), (650, 616), (656, 686), (628, 744), 26, RED, 0.95)
    bell(654, 650, 13)
    bezier((628, 744), (664, 796), (716, 814), (762, 800), 20, RED_D)
    ring(782, 796, 19, 8, GOLD)
    # slack reins: from collar, drooping in a lazy loop to Santa's side,
    # pooling on the snow instead of pulling taut to the sleigh
    bezier((322, 580), (420, 760), (540, 830), (640, 796), 9, (96, 58, 40))
    bezier((640, 796), (700, 792), (724, 748), (700, 716), 9, (96, 58, 40))
    ellipse(668, 800, 52, 16, (96, 58, 40), 0.0)
    arc(668, 798, 48, 0, math.tau, 8, (96, 58, 40), ry=15)
    arc(668, 798, 30, 0, math.tau, 8, (122, 78, 52), ry=10)

    # sleep bubbles drifting up from the nose (no letters, just bubbles)
    for x, y, r, a in [(64, 632, 11, 0.8), (52, 584, 16, 0.7),
                       (66, 524, 23, 0.6), (98, 452, 31, 0.5)]:
        circle(x, y, r, (214, 232, 255), a * 0.55)
        ring(x, y, r, 4, (230, 242, 255), a)
        circle(x - r * 0.35, y - r * 0.35, r * 0.22, (255, 255, 255), a)

    # alarm clock, ringing away ignored by the sleeper
    arc(150, 862, 66, -2.6, -1.9, 6, (140, 160, 205), 0.85)
    arc(150, 862, 66, -1.25, -0.55, 6, (140, 160, 205), 0.85)
    arc(150, 862, 88, -2.6, -1.9, 6, (140, 160, 205), 0.5)
    arc(150, 862, 88, -1.25, -0.55, 6, (140, 160, 205), 0.5)
    capsule(122, 908, 108, 938, 10, INK)
    capsule(178, 908, 192, 938, 10, INK)
    circle(112, 812, 24, GOLD)
    circle(188, 812, 24, GOLD)
    capsule(126, 830, 140, 848, 9, INK)
    capsule(174, 830, 160, 848, 9, INK)
    circle(150, 866, 54, RED)
    circle(150, 866, 44, (255, 250, 238))
    for ang in range(12):
        a = ang * math.tau / 12
        circle(150 + 36 * math.cos(a), 866 + 36 * math.sin(a), 3.5, INK)
    capsule(150, 866, 150, 836, 7, INK)
    capsule(150, 866, 172, 878, 7, INK)
    circle(150, 866, 6, RED)

    for fx, fy, fr in [(700, 852, 0.4), (756, 884, 0.4), (812, 852, 0.4),
                       (868, 886, 0.4)]:
        ellipse(fx, fy, 17, 9, SNOW_SH, 0.65, rot=fr)
    gift(884, 902, 74, 62, (36, 130, 110), (255, 170, 180))
    ellipse(852, 970, 60, 13, SNOW_SH, 0.5)
    for hx, hy, hr in [(330, 936, -0.6), (356, 926, 0.2), (344, 950, 0.9)]:
        ellipse(hx, hy, 24, 11, (34, 116, 80), rot=hr)
    for hx, hy in [(342, 934), (354, 944), (334, 946)]:
        circle(hx, hy, 8, RED)
        circle(hx - 3, hy - 3, 3, (255, 180, 170))

    # falling snow, a few big soft flakes in front
    seed = 987654
    for _ in range(120):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        x = seed % 1024
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        y = seed % 1024
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        r = 2 + (seed % 40) / 10
        circle(x, y, r, (255, 255, 255), 0.35 + (seed % 50) / 100)
    for x, y in [(120, 180), (470, 120), (560, 250), (330, 330), (940, 820), (80, 880)]:
        star(x, y, 13, (255, 255, 255), 0.85)
        circle(x, y, 4, (255, 255, 255), 0.9)

    # warm corner glows instead of a hard frame
    glow(40, 40, 260, (30, 30, 80), 0.35)
    glow(990, 990, 280, (30, 30, 80), 0.35)


def downsample():
    out = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            i = (y * W + x) * 3
            for c in range(3):
                s = 0
                for dy in range(SS):
                    base = ((y * SS + dy) * IW + x * SS) * 3 + c
                    for dx in range(SS):
                        s += buf[base + dx * 3]
                out[i + c] = s // (SS * SS)
    return bytes(out)


def write_png(path, pixels):
    raw = b"".join(b"\x00" + pixels[y * W * 3:(y + 1) * W * 3] for y in range(H))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


def main():
    draw()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), downsample())


if __name__ == "__main__":
    main()
