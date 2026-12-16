"""Generate the icloud-tray tray icons.

Writes one SVG master per tray state to assets/icons/ and renders the 64 px
PNGs that the app loads at runtime to icloud_tray/icons/.

    python assets/icons/generate.py            # needs rsvg-convert (librsvg2-bin)
    python assets/icons/generate.py --svg-only

Design: a grey cloud that stays the same in every state, so the app is always
recognisable in the tray. It is grey to stay clear of Apple's blue iCloud symbol.
A corner badge shows the state by colour and glyph. Idle/authenticated has no
badge on purpose: a badge means "something is happening". Drawn on a 16-unit grid
so the 16 px render stays crisp.
"""

import argparse
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SVG_DIR = ROOT / "assets" / "icons"
PNG_DIR = ROOT / "icloud_tray" / "icons"
PNG_SIZE = 64

# Must match the member names of icloud_tray.tray._State (lower-cased).
STATES = ["authenticated", "syncing", "needs_reauth", "error"]

# Geometry on the 16-unit grid.
CLOUD_DX, CLOUD_DY = -0.5, -1.0
BX, BY, BR = 11.5, 11.5, 4.5  # badge circle, spans 7..16 on both axes
GAP = 1.0  # transparent ring that separates the badge from the cloud
GK = 0.8  # glyph scale inside the badge

GRADIENTS = {
    "cloud": ("#B9C1CB", "#7F8A98"),
    "navy": ("#3D8BFF", "#0A47B0"),
    "amber": ("#FFC740", "#EE8A00"),
    "red": ("#FF6A5C", "#D3262B"),
}

# state -> (badge gradient, glyph, glyph colour); None = no badge.
BADGES = {
    "authenticated": None,
    "syncing": ("navy", "sync", "#FFFFFF"),
    "needs_reauth": ("amber", "lock", "#2E1D00"),
    "error": ("red", "bang", "#FFFFFF"),
}


def _gradient(gid: str, name: str, y1: float, y2: float) -> str:
    top, bottom = GRADIENTS[name]
    return (
        f'<linearGradient id="{gid}" x1="0" y1="{y1}" x2="0" y2="{y2}" '
        f'gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="{top}"/>'
        f'<stop offset="1" stop-color="{bottom}"/></linearGradient>'
    )


def _cloud(fill: str) -> str:
    return (
        f'<g fill="{fill}" transform="translate({CLOUD_DX} {CLOUD_DY})">'
        '<circle cx="5.2" cy="9.4" r="3.4"/>'
        '<circle cx="9.6" cy="7.6" r="4.6"/>'
        '<rect x="1" y="9" width="14" height="5" rx="2.5"/>'
        "</g>"
    )


def _glyph(name: str, color: str) -> str:
    g = f'<g transform="translate({BX} {BY}) scale({GK})">'
    if name == "sync":
        r = 2.5
        g += (
            f'<path d="M {-r} 0.3 A {r} {r} 0 0 1 {r * 0.55:.3f} {-r * 0.84:.3f}" '
            f'fill="none" stroke="{color}" stroke-width="1.5"/>'
            f'<path d="M {r} -0.3 A {r} {r} 0 0 1 {-r * 0.55:.3f} {r * 0.84:.3f}" '
            f'fill="none" stroke="{color}" stroke-width="1.5"/>'
            f'<path d="M 0.3 -4.0 L 3.1 -2.0 L 0.4 -0.4 Z" fill="{color}"/>'
            f'<path d="M -0.3 4.0 L -3.1 2.0 L -0.4 0.4 Z" fill="{color}"/>'
        )
    elif name == "lock":
        g += (
            f'<path d="M -1.5 -0.2 V -1.4 A 1.5 1.5 0 0 1 1.5 -1.4 V -0.2" '
            f'fill="none" stroke="{color}" stroke-width="1.4"/>'
            f'<rect x="-2.75" y="-0.5" width="5.5" height="4.1" rx="0.7" fill="{color}"/>'
        )
    elif name == "bang":
        g += (
            f'<rect x="-0.9" y="-3.6" width="1.8" height="4.5" rx="0.9" fill="{color}"/>'
            f'<circle cx="0" cy="2.65" r="1.0" fill="{color}"/>'
        )
    else:
        raise ValueError(name)
    return g + "</g>"


def icon_svg(state: str) -> str:
    defs = _gradient("cloud", "cloud", 2, 13)
    badge = BADGES[state]
    if badge is None:
        body = _cloud("url(#cloud)")
    else:
        gradient, glyph, glyph_color = badge
        defs += _gradient("badge", gradient, BY - BR, BY + BR)
        defs += (
            '<mask id="gap" maskUnits="userSpaceOnUse" x="0" y="0" width="16" height="16">'
            '<rect width="16" height="16" fill="#fff"/>'
            f'<circle cx="{BX}" cy="{BY}" r="{BR + GAP}" fill="#000"/></mask>'
        )
        body = (
            f'<g mask="url(#gap)">{_cloud("url(#cloud)")}</g>'
            f'<circle cx="{BX}" cy="{BY}" r="{BR}" fill="url(#badge)"/>'
            + _glyph(glyph, glyph_color)
        )
    title = state.replace("_", " ")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16">'
        f"<title>icloud-tray: {title}</title><defs>{defs}</defs>{body}</svg>\n"
    )


def render_png(svg: Path, png: Path, size: int) -> None:
    subprocess.run(
        ["rsvg-convert", "-w", str(size), "-h", str(size), "-o", str(png), str(svg)],
        check=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--svg-only", action="store_true", help="skip PNG rendering")
    parser.add_argument("--size", type=int, default=PNG_SIZE, help="PNG size in px")
    args = parser.parse_args()

    SVG_DIR.mkdir(parents=True, exist_ok=True)
    for state in STATES:
        (SVG_DIR / f"{state}.svg").write_text(icon_svg(state), encoding="utf-8")
    print(f"wrote {len(STATES)} SVGs to {SVG_DIR}")

    if args.svg_only:
        return
    if not shutil.which("rsvg-convert"):
        raise SystemExit("rsvg-convert not found: sudo apt install librsvg2-bin")
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for state in STATES:
        render_png(SVG_DIR / f"{state}.svg", PNG_DIR / f"{state}.png", args.size)
    print(f"rendered {len(STATES)} PNGs ({args.size}px) to {PNG_DIR}")


if __name__ == "__main__":
    main()
