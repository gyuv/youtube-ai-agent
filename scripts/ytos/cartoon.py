"""The cartoon: rigged characters drawn frame by frame, so nothing about them is left to an image model.

`Scene.draw(canvas, t)` paints one frame. Everything is a function of time, so a shot can be made
again on its own and come out the same.
"""
from __future__ import annotations

import math
import random

import skia

TAU = math.tau

def ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def pop(x: float) -> float:
    """0 to 1 with a springy overshoot."""
    if x <= 0:
        return 0.0
    return 1.0 if x >= 1 else 1 - math.exp(-6 * x) * math.cos(11 * x)


def rgb(text: str, alpha: float = 1.0) -> int:
    n = int(text.lstrip("#"), 16)
    return skia.ColorSetARGB(int(255 * alpha), n >> 16, n >> 8 & 255, n & 255)


def mix(a: str, b: str, k: float) -> str:
    x, y = (tuple(int(c.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) for c in (a, b))
    return "#" + "".join(f"{round(p + (q - p) * k):02x}" for p, q in zip(x, y))


def fill(color: str, alpha: float = 1.0, blur: float = 0) -> skia.Paint:
    paint = skia.Paint(AntiAlias=True, Color=rgb(color, alpha))
    if blur:
        paint.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, blur))
    return paint


def line(color: str, width: float, alpha: float = 1.0) -> skia.Paint:
    return skia.Paint(AntiAlias=True, Color=rgb(color, alpha), Style=skia.Paint.kStroke_Style, StrokeWidth=width,
                      StrokeCap=skia.Paint.kRound_Cap, StrokeJoin=skia.Paint.kRound_Join)


def soft(color: str, x: float, y: float, r: float, dark: float = 0.22) -> skia.Paint:
    """Fake volume: lit from the upper left, shaded towards the lower right."""
    shader = skia.GradientShader.MakeRadial((x - r * 0.35, y - r * 0.45), r * 1.75, [rgb(mix(color, "#ffffff", 0.35)), rgb(color), rgb(mix(color, "#3b2a55", dark))], [0, 0.45, 1])
    return skia.Paint(AntiAlias=True, Shader=shader)


def oval(x: float, y: float, rx: float, ry: float) -> skia.Rect:
    return skia.Rect.MakeLTRB(x - rx, y - ry, x + rx, y + ry)


def path(*steps) -> skia.Path:
    p = skia.Path()
    for name, *args in steps:
        {"M": p.moveTo, "L": p.lineTo, "Q": p.quadTo, "C": p.cubicTo, "Z": p.close}[name](*args)
    return p


LOOKS = {
    "milo": dict(kind="cat", fur="#fbf8f4", dark="#cfc6dc", iris="#3d9be9", nose="#f58ca0", tie="#e23b3b", size=1.0),
    "coco": dict(kind="dog", fur="#fff4e2", dark="#d8b48a", patch="#dc9f55", iris="#6b3f22", nose="#4a3331", bow="#ff7fb5", size=0.9),
    "juu": dict(kind="panda", fur="#fbfaf8", dark="#c9c6d2", patch="#33323b", iris="#4a3428", nose="#2b2a31", top="#6d7587", legs="#3d4354", size=1.12, grown=True),
    "muu": dict(kind="rabbit", fur="#fffafa", dark="#e3cbd8", iris="#b0476f", nose="#ff8fb0", top="#ffb3cc", legs="#f3e7d6", size=1.0, grown=True),
}


class Actor:
    """One character. The origin is between the feet; it is about 850 units tall."""

    def __init__(self, name: str, seed: int = 0):
        self.name, self.look = name, LOOKS[name]
        self.rng = random.Random(f"{name}{seed}")
        self.blinks, t = [], self.rng.uniform(0.6, 2)
        while t < 120:
            self.blinks.append(t)
            t += self.rng.choice([0.25, 2.2, 3.1, 4.0])
        self.phase = self.rng.uniform(0, TAU)

    def draw(self, c: skia.Canvas, t: float, mouth: float = 0, talking: bool = False, action: str = "", at: float = 0, gaze: float = 0) -> None:
        look, kind = self.look, self.look["kind"]
        grown = look.get("grown", False)
        since = t - at if action else 99
        live = action if 0 <= since < (1.0 if action in ("jump", "spin", "gasp", "nod", "shake") else 30) else ""
        beat = t * TAU + self.phase
        lift = spin = lean = 0.0
        squash = 1 + 0.012 * math.sin(beat * 0.5)
        tilt = 3 * math.sin(beat * 0.27) + (4 * math.sin(beat * 1.15) if talking else 0)
        arms = [16 + 3 * math.sin(beat * 0.4), 16 + 3 * math.sin(beat * 0.4 + 1)]  # degrees out from the body: left, right
        mood = "happy"
        if talking:
            arms[1] = 55 + 30 * math.sin(beat * 0.8)
            arms[0] = 22 + 14 * math.sin(beat * 0.6)
            squash += 0.018 * math.sin(beat * 2.3)
        if live == "jump":
            k = since / 1.0
            hop = abs(math.sin(k * TAU))
            lift, squash = hop * 150, squash + (0.10 * hop - 0.12 * max(0, 1 - hop * 5))
            arms = [40 + 110 * hop, 40 + 110 * hop]
        elif live == "wave":
            arms[1] = 126 + 18 * math.sin(beat * 2)
            tilt += 5
        elif live == "clap":
            both = 74 + 22 * abs(math.sin(beat * 1.6))
            arms = [-both, -both]
            lift = 14 * abs(math.sin(beat * 1.6))
        elif live == "dance":
            lean, lift = 9 * math.sin(beat * 1.1), 34 * abs(math.sin(beat * 1.1))
            arms = [95 + 50 * math.sin(beat * 1.1), 95 - 50 * math.sin(beat * 1.1)]
        elif live == "point":
            arms[1] = 105 + 5 * math.sin(beat)
        elif live == "spin":
            spin = ease(since) * TAU
            lift = 60 * math.sin(math.pi * since)
            arms = [80, 80]
        elif live == "gasp":
            mood, lift = "wow", 40 * math.exp(-6 * since)
            squash += 0.14 * math.exp(-5 * since)
            arms = [130, 130]
        elif live == "laugh":
            mood = "laugh"
            lift, tilt = 12 * abs(math.sin(beat * 2.6)), tilt + 5 * math.sin(beat * 1.3)
            arms = [-55, -55]
        elif live == "sad":
            mood, tilt, squash = "sad", 9, squash - 0.05
            arms = [5, 5]
        elif live == "hide":
            arms, squash = [-128, -128], squash - 0.09
        elif live == "nod":
            tilt = 0
        elif live == "shake":
            tilt = 13 * math.sin(since * TAU * 2.5) * (1 - since)
        if action == "gasp" and since < 2.2:
            mood = "wow"
        nod = 22 * math.sin(since * TAU * 2) if live == "nod" else 0

        c.save()
        size = look["size"]
        c.scale(size, size)
        shade = max(0.35, 1 - lift / 330)
        c.drawOval(oval(0, 4, 175 * shade, 30 * shade), fill("#1d1430", 0.30 * shade, 14))
        c.translate(0, -lift)
        c.rotate(lean)
        turn = math.cos(spin)
        c.scale((2 - squash) * (turn if abs(turn) > 0.08 else 0.08), squash)

        fur, dark, edge = look["fur"], look["dark"], mix(look["dark"], "#3a2c50", 0.45)
        top = look.get("top", fur)
        hip = -118 if grown else -84
        neck = -395 if grown else -345
        head_y = neck - (185 if kind != "dog" else 168)
        self._tail(c, kind, fur, dark, edge, look, beat, talking or live in ("dance", "jump", "laugh"), hip)
        for side in (-1, 1):  # legs
            swing = 10 * math.sin(beat * 1.1) if live == "dance" else 0
            legs = look.get("legs", fur)
            x = side * (56 if grown else 62)
            c.save()
            c.rotate(swing * side, x, hip)
            r = skia.Rect.MakeLTRB(x - 44, hip - 40, x + 44, -14)
            c.drawRoundRect(r, 42, 42, soft(legs, x, hip, 95))
            c.drawRoundRect(r, 42, 42, line(edge, 5))
            foot = look.get("patch") if kind == "panda" else fur
            c.drawOval(oval(x + side * 8, -20, 58, 30), soft(foot, x, -20, 60))
            c.drawOval(oval(x + side * 8, -20, 58, 30), line(edge, 5))
            c.restore()
        body = path(("M", 0, neck - 20), ("C", 120, neck - 10, 158, hip - 90, 132, hip - 5), ("C", 105, hip + 38, -105, hip + 38, -132, hip - 5), ("C", -158, hip - 90, -120, neck - 10, 0, neck - 20), ("Z",))
        c.drawPath(body, soft(top, 0, (neck + hip) / 2, 190))
        if top == fur:
            c.drawOval(oval(0, hip - 78, 78, 92), fill("#ffffff", 0.75, 10))
        else:
            c.drawPath(path(("M", -118, hip - 4), ("Q", 0, hip + 36, 118, hip - 4)), line(mix(top, "#2a2038", 0.22), 16))
            if kind == "panda":  # hoodie pocket and strings
                c.drawRoundRect(skia.Rect.MakeLTRB(-66, hip - 96, 66, hip - 26), 28, 28, fill(mix(top, "#2a2038", 0.14)))
                for x in (-22, 22):
                    c.drawLine(x, neck + 40, x * 1.2, neck + 100, line("#f2f0ea", 7))
            else:  # a heart on the sweater
                y = (neck + hip) / 2 + 12
                c.drawPath(path(("M", 0, y + 34), ("C", -62, y - 8, -34, y - 48, 0, y - 18), ("C", 34, y - 48, 62, y - 8, 0, y + 34), ("Z",)), fill("#ff6f9f"))
        c.drawPath(body, line(edge, 5))

        front = live in ("clap", "laugh", "hide", "wave", "gasp")  # arms in front of the face, or behind the head
        if not front:
            self._arms(c, arms, neck, top, fur, edge, look, kind)
        c.save()
        c.translate(0, nod)
        c.rotate(tilt, 0, neck)
        if grown:
            c.translate(0, neck)
            c.scale(0.86, 0.86)
            c.translate(0, -neck)
        self._head(c, t, kind, look, fur, dark, edge, head_y, mouth, mood, gaze, beat)
        c.restore()
        if kind == "cat":
            self._bow(c, 0, neck + 6, look["tie"], 1.0)
        if front:
            self._arms(c, arms, neck, top, fur, edge, look, kind)
        c.restore()

    def _arms(self, c, arms, neck, top, fur, edge, look, kind) -> None:
        for side, angle in zip((-1, 1), arms):
            c.save()
            c.translate(side * 104, neck + 52)
            c.rotate(-side * angle)
            sleeve = skia.Rect.MakeLTRB(-34, -28, 34, 142)
            c.drawRoundRect(sleeve, 34, 34, soft(top, 0, 50, 100))
            c.drawRoundRect(sleeve, 34, 34, line(edge, 5))
            paw = look["patch"] if kind == "panda" else fur
            c.drawCircle(0, 138, 41, soft(paw, 0, 138, 44))
            c.drawCircle(0, 138, 41, line(edge, 5))
            for x in (-14, 14):
                c.drawLine(x, 158, x, 170, line(edge, 4))
            c.restore()

    def _tail(self, c, kind, fur, dark, edge, look, beat, lively, hip) -> None:
        wag = math.sin(beat * (2.2 if lively else 0.6)) * (22 if lively else 9)
        c.save()
        c.translate(96, hip - 20)
        c.rotate(wag)
        if kind == "cat":
            tail = path(("M", -10, 10), ("C", 130, 30, 170, -80, 110, -190), ("C", 90, -235, 150, -250, 165, -205), ("C", 235, -70, 150, 90, -10, 60), ("Z",))
            c.drawPath(tail, soft(fur, 110, -90, 170))
            c.drawPath(tail, line(edge, 5))
        elif kind == "dog":
            for i, (x, y, r) in enumerate([(40, -34, 44), (80, -84, 46), (74, -138, 38)]):
                c.drawCircle(x, y, r, line(edge, 10))
            for i, (x, y, r) in enumerate([(40, -34, 44), (80, -84, 46), (74, -138, 38)]):
                c.drawCircle(x, y, r, soft(look["patch"] if i == 2 else fur, x, y, r))
        else:
            r = 34 if kind == "panda" else 46
            c.drawCircle(18, -6, r, soft(fur, 18, -6, r))
            c.drawCircle(18, -6, r, line(edge, 5))
        c.restore()

    def _bow(self, c, x, y, color, k) -> None:
        c.save()
        c.translate(x, y)
        c.scale(k, k)
        for side in (-1, 1):
            wing = path(("M", 0, 0), ("C", side * 30, -44, side * 84, -50, side * 82, 0), ("C", side * 84, 50, side * 30, 44, 0, 0), ("Z",))
            c.drawPath(wing, soft(color, side * 45, 0, 58))
            c.drawPath(wing, line(mix(color, "#40102a", 0.45), 5))
        c.drawCircle(0, 0, 20, soft(color, 0, 0, 22))
        c.drawCircle(0, 0, 20, line(mix(color, "#40102a", 0.45), 5))
        c.restore()

    def _head(self, c, t, kind, look, fur, dark, edge, y, mouth, mood, gaze, beat) -> None:
        flick = 5 * math.sin(beat * 0.7) + (9 if math.sin(beat * 0.31) > 0.97 else 0)
        for side in (-1, 1):  # ears that sit behind the head
            c.save()
            if kind == "cat":
                c.translate(side * 128, y - 118)
                c.rotate(side * (16 + flick * 0.5))
                ear = path(("M", -72, 60), ("Q", -40, -98, 4, -122), ("Q", 50, -70, 74, 60), ("Z",))
                c.drawPath(ear, soft(fur, 0, -20, 110))
                c.drawPath(ear, line(edge, 5))
                c.drawPath(path(("M", -36, 46), ("Q", -20, -52, 3, -80), ("Q", 28, -44, 40, 46), ("Z",)), fill("#ffb9c6"))
            elif kind == "panda":
                c.drawCircle(side * 158, y - 142, 66, soft(look["patch"], side * 158, y - 142, 68, 0.4))
            elif kind == "rabbit":
                c.translate(side * 74, y - 150)
                c.rotate(side * (9 + flick) + (gaze * 5))
                c.drawOval(oval(0, -138, 50, 168), soft(fur, 0, -140, 160))
                c.drawOval(oval(0, -138, 50, 168), line(edge, 5))
                c.drawOval(oval(0, -132, 26, 132), fill("#ffc1d3"))
            c.restore()
        head = path(("M", 0, y - 188), ("C", 150, y - 190, 226, y - 90, 222, y + 18), ("C", 220, y + 120, 130, y + 172, 0, y + 172),
                    ("C", -130, y + 172, -220, y + 120, -222, y + 18), ("C", -226, y - 90, -150, y - 190, 0, y - 188), ("Z",))
        if kind in ("cat", "dog"):  # fluffy cheeks
            for side in (-1, 1):
                tuft = path(("M", side * 186, y + 10), ("L", side * 262, y + 40), ("L", side * 216, y + 62), ("L", side * 250, y + 98), ("L", side * 190, y + 104), ("L", side * 208, y + 140), ("L", side * 130, y + 140), ("Z",))
                c.drawPath(tuft, line(edge, 9))
                c.drawPath(tuft, fill(mix(fur, dark, 0.25)))
        c.drawPath(head, soft(fur, 0, y, 235, 0.16))
        c.drawPath(head, line(edge, 5))
        c.save()
        c.clipPath(head, doAntiAlias=True)
        if kind == "dog":
            for side in (-1, 1):
                c.drawOval(oval(side * 150, y - 62, 118, 142), fill(look["patch"], 0.95))
            c.drawPath(path(("M", -34, y - 200), ("Q", -26, y - 40, 0, y + 10), ("Q", 26, y - 40, 34, y - 200), ("Z",)), fill(fur))
        for side in (-1, 1):
            c.drawOval(oval(side * 138, y + 62, 46, 30), fill("#ff8fa8", 0.42, 12))
        c.restore()
        if kind == "dog":  # long floppy ears, over the head
            for side in (-1, 1):
                c.save()
                c.translate(side * 186, y - 104)
                c.rotate(-side * (6 + flick) + 6 * math.sin(beat * 1.1))
                ear = path(("M", -side * 40, -28), ("C", side * 66, -60, side * 104, 60, side * 78, 190), ("C", side * 60, 246, -side * 14, 226, -side * 10, 150), ("C", -side * 6, 90, -side * 44, 40, -side * 40, -28), ("Z",))
                c.drawPath(ear, soft(look["patch"], side * 30, 80, 150))
                c.drawPath(ear, line(edge, 5))
                c.restore()
            for dx, h, w in ((-26, 92, 22), (26, 92, 22), (0, 118, 26)):
                c.drawOval(oval(dx, y - 196 - h * 0.45, w, h * 0.62), soft(fur, dx, y - 230, 60))
                c.drawOval(oval(dx, y - 196 - h * 0.45, w, h * 0.62), line(edge, 4))
            self._bow(c, 0, y - 186, look["bow"], 0.8)

        # eyes
        shut = max((1 - abs(t - b - 0.07) / 0.07 for b in self.blinks if abs(t - b - 0.07) < 0.07), default=0)
        wide = 1.18 if mood == "wow" else 1.0
        ey = y - 6
        for side in (-1, 1):
            x = side * 92
            if kind == "panda":
                c.save()
                c.rotate(side * 24, x, ey)
                c.drawOval(oval(x + side * 6, ey + 6, 70, 88), fill(look["patch"]))
                c.restore()
            if mood == "laugh":
                c.drawPath(path(("M", x - 42, ey + 12), ("Q", x, ey - 44, x + 42, ey + 12)), line("#ffffff" if kind == "panda" else "#3a2536", 13))
                continue
            c.save()
            c.translate(x, ey)
            c.scale(wide, wide * max(0.06, 1 - shut))
            c.drawOval(oval(0, 0, 50, 62), fill("#ffffff"))
            c.drawOval(oval(0, 0, 50, 62), line("#3a2536", 7))
            px = gaze * 11
            c.drawOval(oval(px, 3, 39, 49), fill(look["iris"]))
            c.drawOval(oval(px, 14, 32, 34), fill(mix(look["iris"], "#ffffff", 0.35), 0.55, 6))
            c.drawOval(oval(px, 2, 23, 31), fill("#1b1220"))
            c.drawCircle(px - 13, -19, 14, fill("#ffffff"))
            c.drawCircle(px + 14, 20, 7, fill("#ffffff", 0.9))
            c.restore()
            if mood in ("sad", "wow"):
                rise = -96 if mood == "wow" else -78
                slant = 20 if mood == "sad" else 7
                c.drawLine(x - 30, ey + rise + (slant if side < 0 else -slant) * 0.8, x + 30, ey + rise + (-slant if side < 0 else slant) * 0.8, line(edge, 10))

        # muzzle, nose, mouth
        my = y + 84
        if kind in ("dog", "panda"):
            c.drawOval(oval(0, my + 8, 66, 46), fill("#ffffff", 0.95, 3))
        c.drawPath(path(("M", -19, my - 34), ("Q", 0, my - 44, 19, my - 34), ("Q", 14, my - 12, 0, my - 9), ("Q", -14, my - 12, -19, my - 34), ("Z",)), fill(look["nose"]))
        if kind in ("cat", "rabbit"):
            for side in (-1, 1):
                for k in (-1, 0, 1):
                    c.drawLine(side * 96, my - 6 + k * 14, side * 190, my - 14 + k * 27, line(edge, 3.5, 0.55))
        if mood == "wow":
            mouth = max(mouth, 0.75)
        if mood == "laugh":
            mouth = max(mouth, 0.7)
        if mouth > 0.08:
            w, h = (34 + 16 * (1 - mouth), 16 + 54 * mouth)
            if mood == "wow":
                w = 30
            jaw = path(("M", -w, my + 6), ("Q", 0, my + 12, w, my + 6), ("C", w, my + 6 + h, -w, my + 6 + h, -w, my + 6), ("Z",))
            c.drawPath(jaw, fill("#7a1f33"))
            c.save()
            c.clipPath(jaw, doAntiAlias=True)
            c.drawOval(oval(0, my + 6 + h * 0.86, w * 0.75, h * 0.34), fill("#ff7f8f"))
            if kind == "rabbit":
                c.drawRect(skia.Rect.MakeLTRB(-13, my + 4, 13, my + 22), fill("#ffffff"))
            c.restore()
            c.drawPath(jaw, line("#4a1526", 6))
        elif mood == "sad":
            c.drawPath(path(("M", -26, my + 24), ("Q", 0, my + 2, 26, my + 24)), line("#4a2a3a", 7))
        else:
            c.drawPath(path(("M", -36, my + 4), ("Q", -18, my + 24, 0, my - 4), ("Q", 18, my + 24, 36, my + 4)), line("#4a2a3a", 7))


class Scene:
    """One shot: a set, its actors, the lines they say and the objects that pop up.

    lines: {"speaker", "start", "seconds", "mouth": [0..1 per frame]}
    """

    def __init__(self, width: int, height: int, fps: int, seconds: float, cast: list[str], lines: list[dict], *, backdrop: skia.Image | None = None,
                 props: list[skia.Image] = (), prop_times: list[float] = (), actions: dict[str, str] | None = None, index: int = 0, new_set: bool = False, party: bool = False, accent: str = "#ffd93d", indoors: bool = False):
        self.w, self.h, self.fps, self.seconds = width, height, fps, seconds
        self.lines, self.props, self.times, self.index = lines, list(props), list(prop_times), index
        self.new_set, self.party, self.accent, self.indoors = new_set and index > 0, party, accent, indoors  # the hook starts at once
        self.tall = height > width
        self.actors = {name: Actor(name, index) for name in cast}
        self.actions = dict(actions or {})
        rng = random.Random(index * 7 + 1)
        speakers = [l["speaker"] for l in lines if l["speaker"] in self.actors]
        if not self.actions and speakers:  # nobody stands still
            self.actions[speakers[0]] = ["wave", "point", "jump", "dance", "nod", "clap"][index % 6]
        self.motes = [(rng.random(), rng.random(), rng.uniform(0.4, 1.2), rng.uniform(0, TAU)) for _ in range(26)]
        self.confetti = [(rng.random(), rng.uniform(-0.9, 0), rng.uniform(0.25, 0.6), rng.uniform(0, TAU), rng.choice(["#ff5d73", "#ffd93d", "#4dc3ff", "#7ddf8a", "#c79bff"])) for _ in range(70)]
        self.set = self._make_set(backdrop)

    def _make_set(self, backdrop: skia.Image | None) -> skia.Image:
        """The background once, larger than the frame so the camera can move over it."""
        w, h = int(self.w * 1.3), int(self.h * 1.15)
        surface = skia.Surface(w, h)
        c = surface.getCanvas()
        if backdrop:
            k = max(w / backdrop.width(), h / backdrop.height())
            dw, dh = backdrop.width() * k, backdrop.height() * k
            soften = skia.Paint(ImageFilter=skia.ImageFilters.Blur(5, 5))
            c.drawImageRect(backdrop, skia.Rect.MakeXYWH((w - dw) / 2, (h - dh) / 2, dw, dh), skia.SamplingOptions(skia.CubicResampler.Mitchell()), soften)
        elif self.indoors:
            self._room(c, w, h)
        else:
            self._meadow(c, w, h)
        # the floor under their feet gets darker so they stand in the picture, not on it
        ground = skia.GradientShader.MakeLinear([(0, h * 0.72), (0, h)], [rgb("#1d1430", 0), rgb("#1d1430", 0.30)])
        c.drawRect(skia.Rect.MakeWH(w, h), skia.Paint(Shader=ground))
        return surface.makeImageSnapshot()

    def _meadow(self, c, w, h) -> None:
        tones = [("#7fd3ff", "#e8fbff", "#a8e07a", "#6cc35d"), ("#ffc48a", "#fff0d6", "#f2b56b", "#dd8f56"), ("#b9a7ff", "#f3e9ff", "#9fd6c0", "#63b295"), ("#86e0d2", "#f0fff6", "#ffd98a", "#f0b95e")][self.index // 3 % 4]
        c.drawRect(skia.Rect.MakeWH(w, h), skia.Paint(Shader=skia.GradientShader.MakeLinear([(0, 0), (0, h * 0.8)], [rgb(tones[0]), rgb(tones[1])])))
        c.drawCircle(w * 0.8, h * 0.17, min(w, h) * 0.09, fill("#fff6c9", 0.95, 12))
        for x, y, k in ((0.18, 0.16, 1.0), (0.52, 0.10, 0.7), (0.9, 0.32, 0.8)):
            r = min(w, h) * 0.055 * k
            for dx, dy, q in ((-1.3, 0.2, 0.8), (0, -0.2, 1.15), (1.3, 0.2, 0.85), (0.5, 0.35, 0.9)):
                c.drawCircle(w * x + dx * r, h * y + dy * r, r * q, fill("#ffffff", 0.9, 3))
        for k, (y, tone) in enumerate(((0.62, mix(tones[2], tones[1], 0.45)), (0.70, tones[2]), (0.80, tones[3]))):
            hill = path(("M", 0, h), ("L", 0, h * y))
            for i in range(4):
                hill.quadTo(w * (i + 0.5) / 4, h * (y + (0.07 if (i + k) % 2 else -0.07)), w * (i + 1) / 4, h * y)
            hill.lineTo(w, h)
            hill.close()
            c.drawPath(hill, fill(tone))
        rng = random.Random(self.index)
        for _ in range(26):
            x, y = rng.random() * w, h * rng.uniform(0.83, 0.98)
            for a in range(5):
                c.drawCircle(x + 9 * math.cos(a * TAU / 5), y + 9 * math.sin(a * TAU / 5), 7, fill("#ffffff" if rng.random() < 0.6 else "#ffb9d2"))
            c.drawCircle(x, y, 6, fill("#ffc93d"))

    def _room(self, c, w, h) -> None:
        wall, floor, trim = [("#ffe0c7", "#d99a6c", "#fff6ea"), ("#cfe3ff", "#b98a68", "#ffffff"), ("#e3d4ff", "#c58f73", "#fbf5ff")][self.index // 4 % 3]
        base = h * 0.74
        c.drawRect(skia.Rect.MakeWH(w, base), skia.Paint(Shader=skia.GradientShader.MakeLinear([(0, 0), (w, base)], [rgb(mix(wall, "#ffffff", 0.35)), rgb(mix(wall, "#5b3a6b", 0.12))])))
        for x in range(0, w, max(w // 16, 1)):
            c.drawLine(x, 0, x, base, line(trim, 3, 0.35))
        c.drawRect(skia.Rect.MakeLTRB(0, base, w, h), skia.Paint(Shader=skia.GradientShader.MakeLinear([(0, base), (0, h)], [rgb(mix(floor, "#ffffff", 0.2)), rgb(mix(floor, "#3a2036", 0.25))])))
        c.drawRect(skia.Rect.MakeLTRB(0, base - h * 0.022, w, base), fill(trim))
        u = min(w, h)
        x, y, a, b = w * 0.28, h * 0.30, u * 0.19, u * 0.21  # window
        c.drawRoundRect(skia.Rect.MakeLTRB(x - a, y - b, x + a, y + b), 24, 24, fill(trim))
        glass = skia.Rect.MakeLTRB(x - a * 0.88, y - b * 0.88, x + a * 0.88, y + b * 0.88)
        c.drawRoundRect(glass, 14, 14, skia.Paint(AntiAlias=True, Shader=skia.GradientShader.MakeLinear([(x, y - b), (x, y + b)], [rgb("#8fd0ff"), rgb("#ffeccb")])))
        c.drawLine(x, y - b, x, y + b, line(trim, u * 0.014))
        c.drawLine(x - a, y, x + a, y, line(trim, u * 0.014))
        for side in (-1, 1):
            c.drawPath(path(("M", x + side * a * 1.25, y - b * 1.2), ("L", x + side * a * 0.45, y - b * 1.2), ("Q", x + side * a * 0.6, y + b * 0.3, x + side * a * 1.25, y + b * 1.3), ("Z",)), fill("#ff9fb0", 0.95))
        x, y = w * 0.80, h * 0.34  # picture and lamp
        c.drawRoundRect(skia.Rect.MakeLTRB(x - u * 0.11, y - u * 0.09, x + u * 0.11, y + u * 0.09), 12, 12, fill(mix(floor, "#3a2036", 0.2)))
        c.drawRoundRect(skia.Rect.MakeLTRB(x - u * 0.09, y - u * 0.07, x + u * 0.09, y + u * 0.07), 8, 8, fill("#fff7d9"))
        c.drawPath(path(("M", x, y + u * 0.045), ("C", x - u * 0.09, y - u * 0.02, x - u * 0.045, y - u * 0.07, x, y - u * 0.025), ("C", x + u * 0.045, y - u * 0.07, x + u * 0.09, y - u * 0.02, x, y + u * 0.045), ("Z",)), fill("#ff7f94"))
        c.drawOval(oval(w * 0.5, h * 0.90, w * 0.34, h * 0.075), fill("#ff9fb0", 0.55))
        c.drawOval(oval(w * 0.5, h * 0.90, w * 0.27, h * 0.056), fill("#fff1e4", 0.6))

    def _line_at(self, t: float) -> tuple[int, dict | None]:
        current = (0, None)
        for i, l in enumerate(self.lines):
            if t >= l["start"] - 0.12:
                current = (i, l)
        return current

    def _camera(self, t: float) -> tuple[float, float, float]:
        """(zoom, focus x, focus y) in frame units. A new framing for every line."""
        i, l = self._line_at(t)
        start = l["start"] - 0.12 if i and l else 0.0
        end = self.lines[i + 1]["start"] - 0.12 if i + 1 < len(self.lines) else self.seconds
        k = ease((t - start) / max(end - start, 0.1))
        who = self._spot(l["speaker"]) if l and l["speaker"] in self.actors else 0.0
        kind = (self.index + i) % 4
        if self.props:  # keep faces clear of the objects
            return (1.0 + 0.05 * k, who * 0.06, 0.0) if i % 2 == 0 else (1.10 - 0.04 * k, who * 0.10, 0.0)
        if len(self.actors) < 2:
            kind = 0
        if kind == 0:
            return 1.0 + 0.07 * k, who * 0.10, 0.0
        if kind == 1:
            return 1.34 + 0.08 * k, who * 0.80, -0.10
        if kind == 2:
            return 1.16 - 0.08 * k, -0.05 + 0.10 * k, -0.03
        return 1.52 - 0.06 * k, who * 0.92, -0.15

    def _spot(self, name: str) -> float:
        """Where an actor stands, -1..1 of the half width."""
        names = list(self.actors)
        if len(names) == 1:
            return -0.36 if self.props and not self.tall else 0.0
        reach = 0.46 if self.tall else (0.40 if not self.props else 0.62)
        return [-reach, reach][names.index(name)] if len(names) == 2 else -reach + 2 * reach * names.index(name) / (len(names) - 1)

    def draw(self, c: skia.Canvas, t: float) -> None:
        w, h = self.w, self.h
        zoom, fx, fy = self._camera(t)
        speaking_i, speaking = self._line_at(t)
        c.save()  # the set moves less than the actors: depth
        far = 1 + (zoom - 1) * 0.45
        c.translate(w / 2, h / 2)
        c.scale(far, far)
        limit_x, limit_y = (self.set.width() - w / far) / 2, (self.set.height() - h / far) / 2
        drift = 0.012 * w * math.sin(t * 0.5 + self.index)
        bx = max(-limit_x, min(limit_x, -(fx * w / 2) * 0.35 + drift))
        by = max(-limit_y, min(limit_y, -(fy * h) * 0.35))
        c.drawImage(self.set, bx - self.set.width() / 2, by - self.set.height() / 2, skia.SamplingOptions(skia.FilterMode.kLinear))
        c.restore()
        for x, y, r, p in self.motes:  # drifting light
            yy = (y - t * 0.03 * r) % 1
            c.drawCircle((x + 0.02 * math.sin(t + p)) * w, yy * h, r * min(w, h) * 0.006, fill("#ffffff", 0.35 + 0.3 * math.sin(t * 2 + p), 2))

        c.save()
        c.translate(w / 2, h / 2)
        c.scale(zoom, zoom)
        c.translate(-w / 2 - fx * w / 2, -h / 2 - fy * h)
        floor = h * ((0.91 if self.props else 0.86) if self.tall else 0.93)
        unit = (w * 0.60 / 560) if self.tall else (h * 0.70 / 850)
        for name, actor in self.actors.items():
            spot = self._spot(name)
            slide = 0.0
            if self.new_set:  # run in from the side
                k = ease((t - 0.08 * abs(spot)) / 0.55)
                slide = (1 - k) * (1 if spot >= 0 else -1) * w * 0.8
            mine = speaking is not None and speaking["speaker"] == name
            mouth = 0.0
            if mine:
                frame = int((t - speaking["start"]) * self.fps)
                mouth = speaking["mouth"][frame] if 0 <= frame < len(speaking["mouth"]) else 0.0
            talking = mine and speaking["start"] <= t <= speaking["start"] + speaking["seconds"]
            gaze = 0.0
            if speaking and not mine and speaking["speaker"] in self.actors:
                gaze = 1.0 if self._spot(speaking["speaker"]) > spot else -1.0
            elif self.props and t > self.times[0]:
                gaze = 0.7 if spot < 0 else -0.7
            first = next((l["start"] for l in self.lines if l["speaker"] == name), 0.0)
            c.save()
            hop = abs(math.sin(t * TAU * 2.4)) * 40 * (abs(slide) / w)
            c.translate(w / 2 + spot * w / 2 + slide, floor - hop)
            c.scale(unit, unit)
            actor.draw(c, t, mouth, talking, self.actions.get(name, ""), max(first, 0.5 if self.new_set else 0), gaze)
            c.restore()
        c.restore()
        self._draw_props(c, t)
        if self.party:
            for x, y, v, p, color in self.confetti:
                yy = y + t * v
                if 0 < yy < 1.05:
                    c.save()
                    c.translate((x + 0.03 * math.sin(t * 3 + p)) * w, yy * h)
                    c.rotate(t * 200 + p * 57)
                    s = min(w, h) * 0.012
                    c.drawRect(skia.Rect.MakeLTRB(-s, -s * 0.5 * math.cos(t * 6 + p), s, s * 0.5 * math.cos(t * 6 + p)), fill(color))
                    c.restore()
        if self.new_set and t < 0.4:  # open like an iris
            iris = path(("M", 0, 0), ("L", w, 0), ("L", w, h), ("L", 0, h), ("Z",))
            iris.addCircle(w / 2, h * 0.5, math.hypot(w, h) * 0.52 * ease(t / 0.4) + 1)
            iris.setFillType(skia.PathFillType.kEvenOdd)
            c.drawPath(iris, fill(self.accent))

    def _draw_props(self, c, t: float) -> None:
        n = len(self.props)
        if not n:
            return
        w, h = self.w, self.h
        size = min(w * 0.80 / n, w * 0.34) if self.tall else min(h * (0.40 if n == 1 else 0.30), w * 0.42 / n)
        for i, (image, at) in enumerate(zip(self.props, self.times)):
            k = pop((t - at) / 0.6)
            if k <= 0:
                continue
            x = w / 2 + (i - (n - 1) / 2) * size * 1.12
            y = h * (0.275 if self.tall else 0.40) + 0.012 * h * math.sin(t * 3 + i)
            glow = skia.GradientShader.MakeRadial((x, y), size * 0.85, [rgb("#ffffff", 0.75), rgb("#ffffff", 0)])
            c.drawCircle(x, y, size * 0.85 * min(k, 1), skia.Paint(Shader=glow, AntiAlias=True))
            c.save()
            c.translate(x, y)
            c.rotate(5 * math.sin(t * 2.2 + i) + 30 * (1 - min(k, 1)))
            s = size * k / 2
            c.drawImageRect(image, skia.Rect.MakeLTRB(-s, -s, s, s), skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear))
            c.restore()
            burst = (t - at) / 0.55
            if 0 < burst < 1:
                for a in range(10):
                    r1, r2 = size * (0.55 + 0.35 * burst), size * (0.62 + 0.5 * burst)
                    q = a * TAU / 10
                    c.drawLine(x + r1 * math.cos(q), y + r1 * math.sin(q), x + r2 * math.cos(q), y + r2 * math.sin(q), line(self.accent, size * 0.035 * (1 - burst)))
