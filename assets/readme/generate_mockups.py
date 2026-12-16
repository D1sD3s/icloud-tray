"""Render the README tray mockups from the real icon PNGs.

    python assets/readme/generate_mockups.py

Writes tray-i3.png and tray-gnome.png next to this script. Needs Pillow and
the DejaVu / Ubuntu Sans fonts (fonts-dejavu-core, fonts-ubuntu on Ubuntu).
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
ICONS = HERE.parents[1] / "icloud_tray" / "icons"
S = 2  # render at 2x for HiDPI screens

MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
UBUNTU = "/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf"


def font(path, size, weight=None):
    f = ImageFont.truetype(path, size * S)
    if weight is not None:
        try:
            f.set_variation_by_axes([100, weight])
        except (OSError, AttributeError):
            pass
    return f


def icon(name, size):
    with Image.open(ICONS / f"{name}.png") as im:
        return im.convert("RGBA").resize((size * S, size * S), Image.LANCZOS)


def px(*v):
    return [x * S for x in v]


def rounded_canvas(w, h, bg, radius=10):
    img = Image.new("RGBA", (w * S, h * S), bg)
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, *img.size], radius * S, fill=255)
    img.putalpha(mask)
    return img


def draw_menu(img, x, y, items, *, width, bg, fg, fg_disabled, sep, border=None,
              hover=None, hover_fg=None, radius=0, item_h=26, fnt=None, shadow=False):
    """items: list of (label, enabled, hovered) or None for a separator."""
    d = ImageDraw.Draw(img)
    h = 6 + sum(9 if it is None else item_h for it in items) + 6
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle(px(x + 1, y + 3, x + width + 1, y + h + 3),
                                             radius * S, fill=(0, 0, 0, 70))
        img.alpha_composite(sh)
    d.rounded_rectangle(px(x, y, x + width, y + h), radius * S, fill=bg,
                        outline=border, width=S if border else 0)
    cy = y + 6
    for it in items:
        if it is None:
            d.line(px(x + 8, cy + 4, x + width - 8, cy + 4), fill=sep, width=S)
            cy += 9
            continue
        label, enabled, hovered = it
        color = fg if enabled else fg_disabled
        if hovered and hover:
            inset = 6 if radius else 1
            d.rounded_rectangle(px(x + inset, cy, x + width - inset, cy + item_h),
                                (radius - 4 if radius > 4 else 0) * S, fill=hover)
            color = hover_fg or color
        d.text(px(x + 14, cy + item_h / 2), label, font=fnt, fill=color, anchor="lm")
        cy += item_h
    return h


def i3_mockup():
    W, H, BAR = 720, 250, 22
    img = rounded_canvas(W, H, "#3b4252")
    d = ImageDraw.Draw(img)
    bar_y = H - BAR
    d.rectangle(px(0, bar_y, W, H), fill="#000000")

    # workspaces
    mono = font(MONO, 11)
    x = 2
    for name, focused in (("1", True), ("2", False), ("3", False)):
        bg, border, fg = ("#285577", "#4c7899", "#ffffff") if focused else \
                         ("#222222", "#333333", "#888888")
        d.rectangle(px(x, bar_y + 2, x + 22, H - 2), fill=bg, outline=border, width=S)
        d.text(px(x + 11, bar_y + BAR / 2), name, font=mono, fill=fg, anchor="mm")
        x += 24

    # tray: our icon right-most, network applet left of it
    ico = 16
    tray_x = W - 6 - ico
    img.alpha_composite(icon("syncing", ico), (tray_x * S, (bar_y + 3) * S))
    nx, ny = tray_x - ico - 6, bar_y + 3
    for r in (7, 5, 3):  # simple wifi glyph
        d.arc(px(nx + 8 - r, ny + 12 - r, nx + 8 + r, ny + 12 + r), 225, 315,
              fill="#d8dee9", width=int(1.6 * S))
    d.ellipse(px(nx + 7, ny + 11, nx + 9, ny + 13), fill="#d8dee9")

    status = "W: (78% at home) 192.168.1.20 | BAT 87.4% | 2026-12-16 20:51:03"
    d.text(px(nx - 10, bar_y + BAR / 2), status, font=mono, fill="#ffffff", anchor="rm")

    # GTK3 (Adwaita) popup menu above the icon
    items = [("Downloading holiday.mov: 42%", False, False), None,
             ("Sync Now", False, False), ("Re-authenticate", False, False), None,
             ("Enable on startup", True, False), ("Open log", True, True), ("Quit", True, False)]
    mw = 220
    mh = 6 + 6 * 26 + 2 * 9 + 6
    draw_menu(img, W - mw - 8, bar_y - mh - 4, items, width=mw, bg="#ffffff",
              fg="#2e3436", fg_disabled="#a0a4a5", sep="#e0e0e0", border="#cdc7c2",
              hover="#3584e4", hover_fg="#ffffff", fnt=font(SANS, 11), shadow=True)
    return img


def _gnome_status_glyphs(d, x, cy, color):
    # wifi
    for r in (7, 5, 3):
        d.arc(px(x + 8 - r, cy + 4 - r, x + 8 + r, cy + 4 + r), 225, 315,
              fill=color, width=int(1.8 * S))
    d.ellipse(px(x + 7, cy + 3, x + 9, cy + 5), fill=color)
    # speaker
    x += 24
    d.polygon(px(x, cy - 2, x + 3, cy - 2, x + 7, cy - 6, x + 7, cy + 6, x + 3, cy + 2, x, cy + 2),
              fill=color)
    d.arc(px(x + 6, cy - 4, x + 12, cy + 4), 300, 60, fill=color, width=int(1.6 * S))
    # battery
    x += 24
    d.rounded_rectangle(px(x, cy - 4, x + 16, cy + 4), 2 * S, outline=color, width=int(1.4 * S))
    d.rectangle(px(x + 16, cy - 2, x + 18, cy + 2), fill=color)
    d.rectangle(px(x + 2, cy - 2, x + 12, cy + 2), fill=color)


def gnome_mockup():
    W, H, BAR = 720, 250, 32
    img = rounded_canvas(W, H, "#2c001e")
    # Ubuntu-ish wallpaper gradient
    grad = Image.linear_gradient("L").rotate(90).resize(img.size)
    tint = Image.new("RGBA", img.size, "#77216f")
    tint.putalpha(grad.point(lambda v: v // 2))
    img.alpha_composite(tint)
    d = ImageDraw.Draw(img)
    d.rectangle(px(0, 0, W, BAR), fill="#000000")

    # workspace indicator (GNOME 45+)
    d.rounded_rectangle(px(12, 12, 40, 20), 4 * S, fill="#ffffff")
    for i, cx in enumerate((48, 60)):
        d.ellipse(px(cx - 3, 13, cx + 3, 19), fill="#8a8a8a")

    d.text(px(W / 2, BAR / 2), "Dec 16  20:51", font=font(UBUNTU, 13, 600),
           fill="#ffffff", anchor="mm")

    # system status area
    sys_w = 78
    sx = W - sys_w - 8
    _gnome_status_glyphs(d, sx + 8, BAR / 2, "#ffffff")

    # our indicator, highlighted because its menu is open
    ico = 18
    ix = sx - ico - 18
    d.rounded_rectangle(px(ix - 8, 4, ix + ico + 8, BAR - 4), 10 * S, fill="#3d3d3d")
    img.alpha_composite(icon("needs_reauth", ico), (ix * S, int((BAR - ico) / 2) * S))

    # GNOME Shell popup menu
    items = [("Login needed", False, False), None,
             ("Sync Now", False, False), ("Re-authenticate", True, True), None,
             ("Disable on startup", True, False), ("Open log", True, False), ("Quit", True, False)]
    mw = 200
    draw_menu(img, ix + ico / 2 - mw / 2, BAR + 6, items, width=mw, bg="#353535",
              fg="#ffffff", fg_disabled="#8a8a8a", sep="#4a4a4a", hover="#4a4a4a",
              radius=12, item_h=30, fnt=font(UBUNTU, 12, 400), shadow=True)
    return img


if __name__ == "__main__":
    i3_mockup().save(HERE / "tray-i3.png", optimize=True)
    gnome_mockup().save(HERE / "tray-gnome.png", optimize=True)
    print("wrote", HERE / "tray-i3.png", HERE / "tray-gnome.png")
