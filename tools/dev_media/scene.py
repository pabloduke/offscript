"""Small deterministic landscapes. All motion is a function of the frame index."""

from math import sin
from random import Random

from PIL import Image, ImageDraw, ImageFont

from . import FPS, HEIGHT, WIDTH

# Keep the slate clear of the native video controls at the bottom.
SLATE = 50
HORIZON = 325
LABEL = ImageFont.load_default(size=16)
DIGIT = ImageFont.load_default(size=22)


def timecode(frame: int) -> str:
    seconds, subsecond = divmod(frame, FPS)
    return f"00:{seconds // 60:02}:{seconds % 60:02}:{subsecond:02}"


def background(night: bool) -> Image.Image:
    rng = Random(42)
    sky = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(sky)
    top, base = (
        ((15, 20, 57), (222, 116, 139)) if night else ((94, 163, 172), (255, 201, 146))
    )
    for y in range(SLATE, HORIZON):
        gradient = tuple(
            round(a + (b - a) * (y - SLATE) / (HORIZON - SLATE))
            for a, b in zip(top, base)
        )
        draw.line((0, y, WIDTH, y), gradient)
    if night:
        for _ in range(80):
            x, y = rng.randrange(WIDTH), rng.randrange(SLATE, 195)
            draw.rectangle((x, y, x + 1, y + 1), "#eecfbf")
        draw.ellipse((145, 108, 217, 180), "#fbebcf")
    else:
        draw.ellipse((454, 124, 586, 256), "#ffedbc")
    for layer, color in enumerate(
        ("#594975", "#302e55") if night else ("#909c98", "#467e81")
    ):
        ridge = [
            (
                x,
                233
                + 46 * layer
                + 25 * sin(x / 66 + layer)
                + 14 * sin(x / 24)
                + rng.randrange(6),
            )
            for x in range(0, WIDTH + 1, 4)
        ]
        draw.polygon([*ridge, (WIDTH, HORIZON), (0, HORIZON)], color)
    draw.rectangle((0, HORIZON, WIDTH, HEIGHT), "#302e55" if night else "#215962")
    draw.rectangle((0, 0, WIDTH, SLATE - 1), "#12171c")
    accent = "#ffb596" if night else "#a1e5d5"
    title = "02    NIGHT TRAIN" if night else "01    AFTER THE RAIN"
    draw.text((22, SLATE // 2), title, accent, LABEL, anchor="lm")
    draw.text((350, SLATE // 2), "TC", accent, LABEL, anchor="lm")
    draw.text((610, SLATE // 2), "FRAME", accent, LABEL, anchor="lm")
    return sky


def skyline() -> Image.Image:
    """A tileable foreground for the view out the train window."""
    rng = Random(17)
    layer = Image.new("RGBA", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(layer)
    for x in range(0, WIDTH, 48):
        y = rng.randrange(170, 340)
        draw.rectangle((x, y, x + 47, HEIGHT), "#181834")
        for row in range(y + 10, HEIGHT, 12):
            for col in range(x + 6, x + 44, 10):
                if rng.random() < 0.4:
                    draw.rectangle(
                        (col, row, col + 4, row + 3), rng.choice(("#feae76", "#625984"))
                    )
    return layer


def render(sky: Image.Image, city: Image.Image | None, frame: int) -> Image.Image:
    image = sky.copy()
    draw = ImageDraw.Draw(image)
    if city is not None:
        shift = frame % WIDTH
        for offset in (-shift, WIDTH - shift):
            image.paste(city, (offset, 0), city)
        pole = WIDTH - (5 * frame % (WIDTH + 40))
        draw.rectangle((pole, SLATE, pole + 9, HEIGHT), "#0b0e20")
        draw.rectangle((pole - 24, 110, pole + 33, 116), "#0b0e20")
        draw.line((0, 130, WIDTH, 95), "#0b0e20", 2)
    else:
        for row in range(32):
            y = HORIZON + 3 * row
            center = 520 + 22 * sin(0.05 * frame + row)
            radius = 36 + 27 * sin(0.07 * frame + 5 * row)
            draw.line((center - radius, y, center + radius, y), "#eeaf7b")
        for i in range(5):
            x = ((frame + 32 * i) % (WIDTH + 80)) - 40
            y = round(140 + 17 * sin(i + frame / 80) - 8 * i)
            flap = 6 * sin(i + frame / 5)
            draw.line(
                [(x - 10, y + flap), (x, y + 3), (x + 10, y + flap)], "#183e45", 2
            )
    # Keep digits at fixed positions even with Pillow's proportional bundled font.
    for start, text in [(390, timecode(frame)), (680, f"{frame:04}")]:
        for i, char in enumerate(text):
            draw.text((start + 16 * i, SLATE // 2), char, "white", DIGIT, anchor="lm")
    return image
