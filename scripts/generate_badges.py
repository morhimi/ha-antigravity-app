#!/usr/bin/env python3
"""Generate shields.io-style static SVG badges for README display via GitHub."""

from __future__ import annotations

import argparse
from pathlib import Path
from xml.sax.saxutils import escape

# 14x14 monochrome white SVG path fragments (viewBox 0 0 24 24 scaled in-place)
ICONS: dict[str, tuple[str, str]] = {
    "github": (
        "0 0 24 24",
        (
            "M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385"
            ".6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61"
            "-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729"
            ".084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 "
            "3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 "
            "0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 "
            "3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 "
            "3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 "
            "1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 "
            "1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 "
            "17.592 24 12.297c0-6.627-5.373-12-12-12"
        ),
    ),
    "home-assistant": (
        "0 0 24 24",
        (
            "M11.17 2.25L2.25 11.17h2.7v9.58a1 1 0 0 0 1 1h5.1v-5.7a1 1 0 0 1 "
            "1-1h0a1 1 0 0 1 1 1v5.7h5.1a1 1 0 0 0 1-1v-9.58h2.6L12.83 2.25a1.18 "
            "1.18 0 0 0-1.66 0zM9.2 14.3a1.75 1.75 0 1 1 0-3.5 1.75 1.75 0 0 1 "
            "0 3.5zm5.6-1.9a1.75 1.75 0 1 1 0-3.5 1.75 1.75 0 0 1 0 3.5z"
        ),
    ),
}

NARROW_CHARS = set("iljtfrI1.,:;!'|()[]{}")
WIDE_CHARS = set("mwMWGOQD@#%&")


def _estimate_text_width(text: str) -> int:
    """Estimate Verdana 11px width in pixels cleanly without font metric deps."""
    width = 0.0
    for ch in text:
        if ch in NARROW_CHARS:
            width += 4.3
        elif ch in WIDE_CHARS:
            width += 9.4
        elif ch.isupper() or ch.isdigit():
            width += 7.2
        elif ch == " ":
            width += 4.0
        else:
            width += 6.4
    return max(12, round(width))


def render_badge_svg(
    label: str,
    message: str,
    color: str,
    *,
    label_color: str = "#555",
    icon: str | None = None,
) -> str:
    """Render a compact shields.io-compatible flat 20px SVG badge."""
    safe_label = escape(label)
    safe_msg = escape(message)
    safe_title = escape(f"{label}: {message}")
    safe_color = escape(color)
    safe_label_color = escape(label_color)

    icon_slot = 18 if icon and icon in ICONS else 0
    label_text_w = _estimate_text_width(label)
    msg_text_w = _estimate_text_width(message)

    left_w = label_text_w + 12 + icon_slot
    right_w = msg_text_w + 12
    total_w = left_w + right_w

    label_x10 = round((5 + icon_slot + (label_text_w / 2.0)) * 10)
    msg_x10 = round((left_w + (right_w / 2.0)) * 10)
    label_w10 = label_text_w * 10
    msg_w10 = msg_text_w * 10

    icon_svg = ""
    if icon and icon in ICONS:
        view_box, path_d = ICONS[icon]
        icon_svg = (
            f'  <svg x="5" y="3" width="14" height="14" viewBox="{escape(view_box)}" '
            'fill="#fff" aria-hidden="true">\n'
            f'    <path d="{escape(path_d)}"/>\n'
            "  </svg>\n"
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="20" '
        f'role="img" aria-label="{safe_title}">\n'
        f"  <title>{safe_title}</title>\n"
        '  <linearGradient id="s" x2="0" y2="100%">\n'
        '    <stop offset="0" stop-color="#bbb" stop-opacity=".1"/>\n'
        '    <stop offset="1" stop-opacity=".1"/>\n'
        "  </linearGradient>\n"
        '  <clipPath id="r">\n'
        f'    <rect width="{total_w}" height="20" rx="3" fill="#fff"/>\n'
        "  </clipPath>\n"
        '  <g clip-path="url(#r)">\n'
        f'    <rect width="{left_w}" height="20" fill="{safe_label_color}"/>\n'
        f'    <rect x="{left_w}" width="{right_w}" height="20" fill="{safe_color}"/>\n'
        f'    <rect width="{total_w}" height="20" fill="url(#s)"/>\n'
        "  </g>\n"
        f"{icon_svg}"
        '  <g fill="#fff" text-anchor="middle" '
        'font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        'text-rendering="geometricPrecision" font-size="110">\n'
        f'    <text aria-hidden="true" x="{label_x10}" y="150" fill="#010101" '
        f'fill-opacity=".3" transform="scale(.1)" textLength="{label_w10}">{safe_label}</text>\n'
        f'    <text x="{label_x10}" y="140" transform="scale(.1)" '
        f'fill="#fff" textLength="{label_w10}">{safe_label}</text>\n'
        f'    <text aria-hidden="true" x="{msg_x10}" y="150" fill="#010101" '
        f'fill-opacity=".3" transform="scale(.1)" textLength="{msg_w10}">{safe_msg}</text>\n'
        f'    <text x="{msg_x10}" y="140" transform="scale(.1)" '
        f'fill="#fff" textLength="{msg_w10}">{safe_msg}</text>\n'
        "  </g>\n"
        "</svg>\n"
    )


def generate_badges(
    out_dir: Path,
    *,
    version: str | None = None,
    installs: str | None = None,
    stars: str | None = None,
) -> list[Path]:
    """Generate static SVG badge files in `out_dir` without clobbering omitted dynamic badges."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    static_specs: list[tuple[str, str, str, str, str | None]] = [
        ("license.svg", "license", "MIT", "#97ca00", None),
        ("amd64.svg", "amd64", "yes", "#4c1", None),
        ("aarch64.svg", "aarch64", "yes", "#4c1", None),
    ]
    if version:
        static_specs.append(("version.svg", "version", version, "#007ec6", "github"))
    if installs:
        static_specs.append(("active-installs.svg", "active installs", installs, "#41BDF5", "home-assistant"))
    if stars:
        static_specs.append(("stars.svg", "stars", stars, "#d97706", "github"))

    for filename, label, msg, color, icon in static_specs:
        target = out_dir / filename
        target.write_text(render_badge_svg(label, msg, color, icon=icon), encoding="utf-8")
        written.append(target)

    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate static SVG badges for README files.")
    parser.add_argument("--out-dir", required=True, help="Output directory for generated .svg badges.")
    parser.add_argument("--version", default="", help="App release version string (e.g. v1.9.0).")
    parser.add_argument("--installs", default="", help="Active install count from HA Analytics.")
    parser.add_argument("--stars", default="", help="GitHub repository star count.")
    args = parser.parse_args(argv)

    written = generate_badges(
        Path(args.out_dir),
        version=args.version.strip() or None,
        installs=args.installs.strip() or None,
        stars=args.stars.strip() or None,
    )
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
