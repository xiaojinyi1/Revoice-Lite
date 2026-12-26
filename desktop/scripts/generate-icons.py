"""Generate desktop icons from the Revoice Lite waveform mark (no external assets)."""
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "assets"
SCALE = 40
SIZE = 32 * SCALE


def rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    value = hex_color.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), alpha)


image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
gradient = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
top = (232, 124, 76)
bottom = (216, 91, 46)
pixels = gradient.load()
for y in range(SIZE):
    t = y / (SIZE - 1)
    color = tuple(round(top[i] * (1 - t) + bottom[i] * t) for i in range(3)) + (255,)
    for x in range(SIZE):
        pixels[x, y] = color
mask = Image.new("L", (SIZE, SIZE), 0)
ImageDraw.Draw(mask).rounded_rectangle((0, 0, SIZE - 1, SIZE - 1), radius=round(SIZE * 0.31), fill=255)
image.paste(gradient, mask=mask)

draw = ImageDraw.Draw(image)
bars = [
    (6.8, 13.0, 2.4, 6.0, 1.2, 0.90),
    (10.65, 9.0, 2.6, 14.0, 1.3, 1.0),
    (14.7, 6.0, 2.6, 20.0, 1.3, 1.0),
    (18.75, 10.0,2.6, 12.0, 1.3, 0.96),
    (22.8, 12.5, 2.4, 7.0, 1.2, 0.86),
]
for x, y, width, height, radius, opacity in bars:
    draw.rounded_rectangle(
        (round(x * SCALE), round(y * SCALE), round((x + width) * SCALE) - 1, round((y + height) * SCALE) - 1),
        radius=round(radius * SCALE),
        fill=rgba("#FFF8F0", round(opacity * 255)),
    )

ASSETS.mkdir(parents=True, exist_ok=True)
image.resize((512, 512), Image.Resampling.LANCZOS).save(ASSETS / "icon.png")
image.save(ASSETS / "icon.ico", format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(f"Generated desktop icons in {ASSETS}")
