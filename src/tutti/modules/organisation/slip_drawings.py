# SPDX-License-Identifier: AGPL-3.0-or-later
"""Simple drawings for the slips of the list to bring (#608): a cake and a bowl of salad.

The paper slip a club used before had a picture of unclear rights, so Tutti draws its own
(decision of 08.12.2026): "Beispiel Kuchen anlegen" stores the cake as the picture of the new
template, the demo data use both. A club can upload its own picture instead. The drawings are
plain shapes with Pillow, drawn four times larger and scaled down for smooth edges; the result is
a PNG with a transparent background, so it sits on the paper without a box.
"""

import io
from functools import cache

from PIL import Image, ImageDraw

# Size of the finished picture in pixels; about 40 mm wide at 300 dpi
WIDTH = 480
HEIGHT = 400
# Drawn this many times larger, then scaled down
SCALE = 4
OUTLINE = (60, 45, 40, 255)
CREAM = (250, 240, 220, 255)
SPONGE = (226, 176, 112, 255)
FILLING = (178, 92, 70, 255)
CHERRY = (200, 40, 50, 255)
STEM = (70, 110, 50, 255)
PLATE = (225, 225, 230, 255)
BOWL = (90, 140, 190, 255)
LEAF = (110, 170, 80, 255)
LEAF_DARK = (70, 130, 60, 255)
TOMATO = (220, 70, 60, 255)
EGG = (250, 220, 90, 255)


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """Makes a transparent canvas at the drawing scale.

    :return: The image and its pen.
    """
    image = Image.new("RGBA", (WIDTH * SCALE, HEIGHT * SCALE), (0, 0, 0, 0))
    return image, ImageDraw.Draw(image)


def _box(left: float, top: float, right: float, bottom: float) -> tuple[int, int, int, int]:
    """Scales a box of the finished picture to the canvas.

    :param left: Left edge in pixels of the finished picture.
    :param top: Top edge.
    :param right: Right edge.
    :param bottom: Bottom edge.
    :return: The box on the canvas.
    """
    return (int(left * SCALE), int(top * SCALE), int(right * SCALE), int(bottom * SCALE))


def _png(image: Image.Image) -> bytes:
    """Scales the canvas down and writes it as PNG.

    :param image: The canvas.
    :return: The PNG.
    """
    small = image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    # Cut the empty border, so the picture fills its box on the slip
    box = small.getbbox()
    if box is not None:
        small = small.crop((max(box[0] - 4, 0), max(box[1] - 4, 0), box[2] + 4, box[3] + 4))
    buffer = io.BytesIO()
    small.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


@cache
def cake_png() -> bytes:
    """Draws a layered cake on a plate with cream and cherries.

    :return: The PNG, the same bytes on every call.
    """
    image, pen = _canvas()
    line = 3 * SCALE

    def point(x: float, y: float) -> tuple[int, int]:
        """Scales a point of the finished picture to the canvas.

        :param x: Horizontal position.
        :param y: Vertical position.
        :return: The point on the canvas.
        """
        return int(x * SCALE), int(y * SCALE)

    # Plate
    pen.ellipse(_box(30, 330, 450, 385), fill=PLATE, outline=OUTLINE, width=line)
    # Body of the cake: sponge with a layer of filling, a rounded bottom edge
    pen.ellipse(_box(90, 320, 390, 370), fill=SPONGE, outline=OUTLINE, width=line)
    pen.rectangle(_box(90, 200, 390, 345), fill=SPONGE)
    pen.rectangle(_box(90, 265, 390, 285), fill=FILLING)
    pen.line([point(90, 200), point(90, 345)], fill=OUTLINE, width=line)
    pen.line([point(390, 200), point(390, 345)], fill=OUTLINE, width=line)
    # Cream on top, running down the side in round drops
    for step in range(6):
        left = 90 + step * 50
        pen.chord(_box(left, 195, left + 50, 245), 0, 180, fill=CREAM, outline=OUTLINE, width=line)
    pen.rectangle(_box(92, 200, 388, 220), fill=CREAM)
    pen.ellipse(_box(90, 170, 390, 230), fill=CREAM, outline=OUTLINE, width=line)
    # Dollops of cream with cherries on top
    for x in (150, 213, 276, 335):
        pen.ellipse(_box(x - 24, 172, x + 24, 204), fill=CREAM, outline=OUTLINE, width=line)
        pen.line([point(x, 160), point(x + 16, 118)], fill=STEM, width=line)
        pen.ellipse(_box(x - 16, 146, x + 16, 178), fill=CHERRY, outline=OUTLINE, width=line)
        pen.ellipse(_box(x - 9, 152, x - 2, 159), fill=(255, 255, 255, 220))
    return _png(image)


@cache
def salad_png() -> bytes:
    """Draws a bowl of salad with leaves, tomatoes and slices of egg.

    :return: The PNG, the same bytes on every call.
    """
    image, pen = _canvas()
    line = 3 * SCALE
    # Leaves rising out of the bowl
    for left, top, colour in (
        (90, 140, LEAF_DARK),
        (150, 110, LEAF),
        (220, 100, LEAF_DARK),
        (290, 115, LEAF),
        (330, 150, LEAF_DARK),
    ):
        pen.ellipse(_box(left, top, left + 90, top + 140), fill=colour, outline=OUTLINE, width=line)
    # Tomatoes and egg slices on top
    for x, y in ((160, 190), (300, 185), (235, 160)):
        pen.ellipse(_box(x - 28, y - 28, x + 28, y + 28), fill=TOMATO, outline=OUTLINE, width=line)
        pen.line(
            [_box(x - 8, y - 24, 0, 0)[:2], _box(x + 8, y - 24, 0, 0)[:2]], fill=STEM, width=line
        )
    for x, y in ((205, 215), (270, 220)):
        pen.ellipse(
            _box(x - 26, y - 20, x + 26, y + 20),
            fill=(255, 255, 255, 255),
            outline=OUTLINE,
            width=line,
        )
        pen.ellipse(_box(x - 12, y - 10, x + 12, y + 10), fill=EGG)
    # The bowl: a half disc with a rim and a foot
    pen.chord(_box(50, 120, 430, 400), 0, 180, fill=BOWL, outline=OUTLINE, width=line)
    pen.ellipse(_box(50, 238, 430, 282), fill=BOWL, outline=OUTLINE, width=line)
    return _png(image)
