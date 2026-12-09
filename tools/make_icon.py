"""Draws assets/icon.png (1024x1024). Run once; PyInstaller turns it into .ico / .icns."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024
OUT = Path(__file__).resolve().parent.parent / "assets" / "icon.png"


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def main():
    # Purple diagonal gradient
    grad = Image.new("RGB", (S, S))
    top, bottom = (140, 108, 255), (72, 40, 200)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            px[x, y] = lerp(top, bottom, (x + y) / (2 * S))

    # Rounded-square mask (macOS-style margins)
    mask = Image.new("L", (S, S), 0)
    m = 100
    ImageDraw.Draw(mask).rounded_rectangle((m, m, S - m, S - m), radius=190, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((m, m + 18, S - m, S - m + 18), radius=190, fill=(0, 0, 0, 110))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(22)))
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    # A keyboard key cap
    kx0, ky0, kx1, ky1 = 262, 300, 762, 740
    d.rounded_rectangle((kx0, ky0 + 34, kx1, ky1 + 34), radius=70, fill=(40, 22, 120))
    d.rounded_rectangle((kx0, ky0, kx1, ky1), radius=70, fill=(246, 244, 255))
    d.rounded_rectangle((kx0 + 40, ky0 + 30, kx1 - 40, ky1 - 60), radius=50, fill=(255, 255, 255))
    # Play triangle + loop arc = "macro"
    cx, cy = 512, 505
    d.polygon([(cx - 70, cy - 120), (cx - 70, cy + 120), (cx + 125, cy)], fill=(110, 76, 245))
    d.arc((cx - 205, cy - 205, cx + 205, cy + 205), start=200, end=330, fill=(110, 76, 245), width=34)
    d.polygon([(cx + 150, cy - 175), (cx + 210, cy - 95), (cx + 115, cy - 95)], fill=(110, 76, 245))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
