"""Card artwork rendered per card state (Apple strip image / Google hero image).

The stamp grid is drawn server-side so the installed pass shows real progress, in the
business' colours, without any external design service.
"""

import io

from PIL import Image, ImageDraw, ImageFont

from app.models import LoyaltyCard, ProgramType
from app.services import storage


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def rgb_css(hex_color: str) -> str:
    r, g, b = _rgb(hex_color)
    return f"rgb({r},{g},{b})"


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def strip_image(card: LoyaltyCard, primary: str, secondary: str, text: str, scale: int = 2,
                background_path: str | None = None) -> bytes:
    """375x123 pt (Apple storeCard strip). scale=2/3 for retina."""
    w, h = 375 * scale, 123 * scale
    img = Image.new("RGB", (w, h), _rgb(primary))
    if background_path and (raw := storage.read(background_path)):
        bg = Image.open(io.BytesIO(raw)).convert("RGB")
        bg = bg.resize((w, int(bg.height * w / bg.width))).crop((0, 0, w, h))
        img = Image.blend(img, bg, 0.35)
    draw = ImageDraw.Draw(img)
    program = card.program
    if program.type in (ProgramType.stamps, ProgramType.visits) and program.stamps_required:
        total = program.stamps_required
        filled = min(card.stamps_balance, total)
        per_row = total if total <= 6 else (total + 1) // 2
        rows = 1 if total <= 6 else 2
        pad = 14 * scale
        cell = min((w - 2 * pad) // per_row, (h - 2 * pad) // rows)
        radius = int(cell * 0.38)
        grid_w, grid_h = per_row * cell, rows * cell
        x0, y0 = (w - grid_w) // 2, (h - grid_h) // 2
        for i in range(total):
            r_, c_ = divmod(i, per_row)
            cx, cy = x0 + c_ * cell + cell // 2, y0 + r_ * cell + cell // 2
            box = (cx - radius, cy - radius, cx + radius, cy + radius)
            if i < filled:
                draw.ellipse(box, fill=_rgb(secondary))
                # check mark
                s = radius * 0.5
                draw.line([(cx - s, cy), (cx - s * 0.2, cy + s * 0.7), (cx + s, cy - s * 0.6)],
                          fill=_rgb(text), width=max(3, scale * 3), joint="curve")
            else:
                draw.ellipse(box, outline=_rgb(text), width=max(2, scale * 2))
    else:
        value = f"{card.points_balance}" if program.type != ProgramType.goal else f"{card.spend_total_cents / 100:.0f} €"
        label = "PUNTOS" if program.type != ProgramType.goal else "ACUMULADO"
        big, small = _font(54 * scale), _font(14 * scale)
        bw = draw.textlength(value, font=big)
        draw.text(((w - bw) / 2, h * 0.18), value, font=big, fill=_rgb(text))
        lw = draw.textlength(label, font=small)
        draw.text(((w - lw) / 2, h * 0.72), label, font=small, fill=_rgb(text))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def logo_variants(logo_path: str | None, name: str, text: str, primary: str) -> dict[str, bytes]:
    """Apple: icon (29/58/87) + logo (max 160x50 pt). Falls back to an initial-letter badge."""
    raw = storage.read(logo_path)
    if raw:
        src = Image.open(io.BytesIO(raw)).convert("RGBA")
    else:
        src = Image.new("RGBA", (300, 300), _rgb(primary) + (255,))
        d = ImageDraw.Draw(src)
        letter = (name.strip()[:1] or "?").upper()
        f = _font(180)
        tw = d.textlength(letter, font=f)
        d.text(((300 - tw) / 2, 40), letter, font=f, fill=_rgb(text))
    out = {}
    for fname, size in (("icon.png", 29), ("icon@2x.png", 58), ("icon@3x.png", 87)):
        out[fname] = _png(_fit(src, (size, size)))
    for fname, scale in (("logo.png", 1), ("logo@2x.png", 2), ("logo@3x.png", 3)):
        out[fname] = _png(_fit(src, (160 * scale, 50 * scale), keep_canvas=False))
    return out


def _fit(src: Image.Image, size: tuple[int, int], keep_canvas: bool = True) -> Image.Image:
    img = src.copy()
    img.thumbnail(size, Image.LANCZOS)
    if not keep_canvas:
        return img
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.paste(img, ((size[0] - img.width) // 2, (size[1] - img.height) // 2), img)
    return canvas


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
