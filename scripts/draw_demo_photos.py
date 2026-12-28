#!/usr/bin/env python3
"""Draw the "photos" of the demo inventory: example/photos/<container ID>/*.png.

Nothing in the demo is real, so its photos are drawings.  Run this after adding
an item to a scene below; the result is committed, not made at build time.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PHOTOS = Path(__file__).resolve().parent.parent / "example" / "photos"
SIZE = (800, 600)
SHELF_Y = 440
INK = "#2f2a26"

# (shape, colour, caption) from left to right.  A shape is drawn in a box 100
# wide and 120 high, times the scale of the scene, standing on the shelf.
SCENES: dict[str, list[tuple[str, str, str]]] = {
    "Kitchen/kitchen-counter": [
        ("kettle", "#c8773a", "kettle"),
        ("bottle", "#c62828", "extinguisher"),
        ("cross", "#f5f5f5", "first aid"),
    ],
    "Fridge/fridge-shelf": [
        ("bottle", "#fafafa", "milk"),
        ("bottle", "#fafafa", "milk"),
        ("tin", "#bbdefb", "yogurt"),
        ("disc", "#fff3c4", "brie"),
        ("carrot", "#ef7c1a", "carrots"),
        ("tin", "#1e6fb8", "soup"),
    ],
    "Pantry/pantry-shelf": [
        ("tin", "#f39c12", "marmalade"),
        ("tin", "#f39c12", "marmalade"),
        ("sack", "#b99463", "potatoes"),
        ("box", "#d7ccc8", "AA0"),
        ("box", "#d7ccc8", "AA1"),
    ],
    "AA0/aa0-dry-goods": [
        ("sack", "#eceff1", "rice"),
        ("box", "#1976d2", "spaghetti"),
        ("box", "#d32f2f", "oats"),
        ("sack", "#f5e6c8", "flour"),
        ("box", "#37474f", "tea"),
    ],
    "AA1/aa1-tins": [
        ("tin", "#c0a16b", "chickpeas"),
        ("tin", "#c0a16b", "chickpeas"),
        ("tin", "#d84315", "tomatoes"),
        ("disc", "#90a4ae", "sardines"),
        ("tin", "#ffb74d", "peaches"),
    ],
    "Workshop/workshop-wall": [("ladder", "#b0bec5", "ladder"), ("coil", "#c9a66b", "rope")],
    "Workbench/workbench-top": [
        ("drill", "#00796b", "drill"),
        ("box", "#90a4ae", "drill bits"),
        ("bottle", "#fff8e1", "wood glue"),
    ],
    "AB0/ab0-hand-tools": [
        ("hammer", "#8d5a2b", "hammer"),
        ("screwdriver", "#e53935", "screwdrivers"),
        ("saw", "#8d5a2b", "saw"),
        ("disc", "#fdd835", "tape measure"),
    ],
    "AB0/ab0-hammer": [("hammer", "#8d5a2b", "hammer")],
    "AB1/ab1-electrical": [
        ("meter", "#fbc02d", "multimeter"),
        ("screwdriver", "#1565c0", "soldering iron"),
        ("coil", "#ef6c00", "extension cord"),
        ("box", "#6d4c41", "AA batteries"),
    ],
    "Attic/attic-corner": [("binoculars", "#424242", "binoculars"), ("suitcase", "#8d5a2b", "suitcase")],
    "AC0/ac0-winter-clothes": [
        ("sweater", "#90a4ae", "sweater"),
        ("mitten", "#c62828", "mittens"),
        ("mitten", "#c62828", "mittens"),
        ("boot", "#5d4037", "boots"),
    ],
    "AC0/ac0-mittens": [("mitten", "#c62828", "left"), ("mitten", "#c62828", "right")],
    "AC1/ac1-camping": [
        ("tent", "#2e7d32", "tent"),
        ("sack", "#3949ab", "sleeping bag"),
        ("disc", "#ffee58", "head torch"),
        ("tin", "#546e7a", "gas stove"),
    ],
    "AC2/ac2-books-and-games": [
        ("box", "#283593", "knots"),
        ("box", "#6a1b9a", "fairy tales"),
        ("suitcase", "#00838f", "Smugglers' Bay"),
    ],
}

# Each shape is a list of drawing steps: a method of ImageDraw, its points in
# the 100 x 120 box, and optionally a colour other than the item's own.
GREY = "#9e9e9e"
SHAPES: dict[str, list[tuple]] = {
    "box": [("rectangle", (12, 10, 88, 120)), ("rectangle", (22, 40, 78, 70), "#ffffff")],
    "tin": [
        ("rectangle", (15, 30, 85, 112)),
        ("ellipse", (15, 102, 85, 120)),
        ("ellipse", (15, 20, 85, 40), "#cfd8dc"),
    ],
    "bottle": [("rectangle", (38, 0, 62, 30), GREY), ("rounded_rectangle", (22, 25, 78, 120))],
    "disc": [("ellipse", (8, 36, 92, 120)), ("ellipse", (36, 64, 64, 92), "#ffffff")],
    "sack": [("polygon", (30, 20, 70, 20, 92, 120, 8, 120)), ("rectangle", (30, 8, 70, 20), INK)],
    "coil": [("ellipse", (5, 30, 95, 120)), ("ellipse", (20, 45, 80, 105), "#efe3d0"), ("ellipse", (28, 53, 72, 97))],
    "carrot": [("polygon", (25, 30, 75, 30, 50, 120)), ("polygon", (35, 30, 50, 0, 65, 30), "#43a047")],
    "cross": [
        ("rectangle", (8, 40, 92, 120)),
        ("rectangle", (42, 52, 58, 108), "#c62828"),
        ("rectangle", (22, 72, 78, 88), "#c62828"),
    ],
    "kettle": [
        ("ellipse", (30, 10, 70, 60), INK),
        ("ellipse", (36, 18, 64, 60), "#efe3d0"),
        ("polygon", (75, 70, 100, 45, 85, 95)),
        ("ellipse", (12, 40, 88, 120)),
    ],
    "ladder": [("rectangle", (20, 0, 30, 120)), ("rectangle", (70, 0, 80, 120))]
    + [("rectangle", (30, y, 70, y + 7)) for y in (15, 40, 65, 90)],
    "hammer": [("rectangle", (44, 30, 56, 120)), ("polygon", (15, 25, 30, 8, 85, 8, 85, 34, 30, 34), GREY)],
    "screwdriver": [("rounded_rectangle", (38, 60, 62, 120)), ("rectangle", (46, 5, 54, 60), GREY)],
    "saw": [("polygon", (5, 20, 25, 10, 75, 85, 60, 100), GREY), ("ellipse", (52, 74, 96, 120))],
    "drill": [
        ("rectangle", (75, 32, 100, 40), GREY),
        ("rounded_rectangle", (10, 18, 76, 54)),
        ("polygon", (18, 54, 42, 54, 36, 100, 12, 100)),
        ("rectangle", (4, 100, 46, 120), INK),
    ],
    "meter": [
        ("rounded_rectangle", (18, 5, 82, 120)),
        ("rectangle", (28, 16, 72, 44), "#c5e1a5"),
        ("ellipse", (32, 58, 68, 94), INK),
    ],
    "binoculars": [
        ("rectangle", (44, 50, 56, 75), GREY),
        ("polygon", (18, 25, 40, 25, 47, 120, 5, 120)),
        ("polygon", (60, 25, 82, 25, 95, 120, 53, 120)),
    ],
    "suitcase": [("rectangle", (36, 38, 64, 52), INK), ("rounded_rectangle", (2, 50, 98, 120))],
    "sweater": [("polygon", (30, 15, 70, 15, 100, 75, 82, 85, 74, 60, 74, 120, 26, 120, 26, 60, 18, 85, 0, 75))],
    "mitten": [
        ("polygon", (60, 70, 92, 45, 98, 60, 66, 98)),
        ("rounded_rectangle", (24, 15, 70, 105)),
        ("rectangle", (24, 100, 70, 120), "#ffffff"),
    ],
    "boot": [("polygon", (28, 10, 64, 10, 64, 80, 96, 95, 96, 112, 28, 112)), ("rectangle", (28, 112, 96, 120), INK)],
    "tent": [("polygon", (50, 15, 100, 120, 0, 120)), ("polygon", (50, 50, 66, 120, 34, 120), INK)],
}


def draw_scene(container_id: str, things: list[tuple[str, str, str]]) -> Image.Image:
    """A shelf with *things* on it and a sign with the container's ID."""
    img = Image.new("RGB", SIZE, "#efe3d0")
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, SHELF_Y, SIZE[0], SHELF_Y + 24), fill="#a47148", outline=INK, width=3)
    draw.rectangle((30, 30, 60 + 24 * len(container_id), 90), fill="#ffffff", outline=INK, width=3)
    draw.text((45, 38), container_id, fill=INK, font=ImageFont.load_default(size=38))

    slot = SIZE[0] / len(things)
    scale = min(slot * 0.8 / 100, 2.4)
    for i, (shape, colour, caption) in enumerate(things):
        left, top = slot * (i + 0.5) - 50 * scale, SHELF_Y - 120 * scale
        for method, points, *other in SHAPES[shape]:
            xy = [(left if n % 2 == 0 else top) + p * scale for n, p in enumerate(points)]
            extra = {"radius": 10 * scale} if method == "rounded_rectangle" else {}
            getattr(draw, method)(xy, fill=other[0] if other else colour, outline=INK, width=3, **extra)
        draw.text((slot * (i + 0.5), 500), caption, fill=INK, font=ImageFont.load_default(size=20), anchor="mm")
    return img.quantize(32, dither=Image.Dither.NONE)


def main() -> None:
    for name, things in SCENES.items():
        path = PHOTOS / f"{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        draw_scene(path.parent.name, things).save(path, optimize=True)
        print(path)


if __name__ == "__main__":
    main()
