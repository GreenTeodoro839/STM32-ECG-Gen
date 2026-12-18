#!/usr/bin/env python3
"""Generate the Chinese UI string macros and 16x16 glyph tables.

Reads tools/ui_strings.json and writes:

    App/Inc/ui_zh_font.h
    App/Src/ui_zh_font.c

The header carries every string as a UTF-8 byte-escaped C literal (the
generated files are strictly 7-bit ASCII); the source carries one 16x16
1-bit glyph per non-ASCII codepoint used by the strings, sorted ascending
for binary search.  Glyphs come from the built-in 16px SimSun bitmaps
(C:\\Windows\\Fonts\\simsun.ttc, index 0), with SimHei / YaHei as fallbacks
for characters SimSun cannot render.

Bitmap format (matches LCD_DrawBitmap in App/Drv/LCD/lcd.c):
    32 bytes per glyph, row-major, 2 bytes per row, bit 0 = leftmost pixel
    pixel(row, col) = (bits[row * 2 + (col >> 3)] >> (col & 7)) & 1

Usage:
    python tools/gen_zh_font.py
    python tools/gen_zh_font.py --check
    python tools/gen_zh_font.py --preview preview.png
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from PIL import Image, ImageFont

ROOT = Path(__file__).resolve().parent.parent
STRINGS_JSON = ROOT / "tools" / "ui_strings.json"
OUT_H = ROOT / "App" / "Inc" / "ui_zh_font.h"
OUT_C = ROOT / "App" / "Src" / "ui_zh_font.c"
LCD_FONT_C = ROOT / "App" / "Drv" / "LCD" / "lcdfont.c"

FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
PRIMARY_FONT = FONT_DIR / "simsun.ttc"
FALLBACK_FONTS = [
    FONT_DIR / "simhei.ttf",
    FONT_DIR / "msyh.ttc",
]

GLYPH_W = 16
GLYPH_H = 16
GLYPH_BYTES = GLYPH_W * GLYPH_H // 8

_HEX_DIGITS = "0123456789abcdefABCDEF"
_C_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_C_LITERAL_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


# ---------------------------------------------------------------------------
# JSON loading and C string escaping
# ---------------------------------------------------------------------------

def load_strings():
    """Load tools/ui_strings.json, preserving key order."""
    with open(STRINGS_JSON, "r", encoding="utf-8") as f:
        strings = json.load(f)
    if not isinstance(strings, dict) or not strings:
        raise ValueError("tools/ui_strings.json must be a non-empty JSON object")
    for key, value in strings.items():
        if not isinstance(key, str) or not _C_KEY_RE.match(key):
            raise ValueError("invalid macro name in ui_strings.json: %r" % (key,))
        if not isinstance(value, str):
            raise ValueError("value of %s must be a string" % key)
    return strings


def c_string_literal(text):
    """Return a C string literal (or adjacent literals) for a UTF-8 string.

    Non-ASCII characters become \\xHH escapes.  A C hex escape greedily eats
    following hex digits, so when the next character is an ASCII hex digit
    the literal is closed and reopened ("..." "16..."), which is valid C90
    string literal concatenation.
    """
    parts = []
    cur = []
    last_hex_escape = False

    def flush():
        nonlocal last_hex_escape
        if cur:
            parts.append('"' + "".join(cur) + '"')
            del cur[:]
        last_hex_escape = False

    for ch in text:
        cp = ord(ch)
        if cp >= 0x80:
            for byte in ch.encode("utf-8"):
                cur.append("\\x%02X" % byte)
            last_hex_escape = True
            continue

        if last_hex_escape and ch in _HEX_DIGITS:
            flush()
        last_hex_escape = False

        if ch == "\\":
            cur.append("\\\\")
        elif ch == '"':
            cur.append('\\"')
        elif 0x20 <= cp <= 0x7E:
            cur.append(ch)
        elif ch == "\n":
            cur.append("\\n")
        elif ch == "\r":
            cur.append("\\r")
        elif ch == "\t":
            cur.append("\\t")
        else:
            # Exactly three octal digits: cannot swallow the next character.
            cur.append("\\%03o" % cp)
    flush()
    return " ".join(parts) if parts else '""'


def decode_c_literals(body):
    """Decode a concatenation of C string literal chunks back to bytes."""
    out = bytearray()
    for chunk in _C_LITERAL_RE.findall(body):
        i = 0
        n = len(chunk)
        while i < n:
            ch = chunk[i]
            if ch != "\\":
                out.extend(ch.encode("ascii"))
                i += 1
                continue
            if i + 1 >= n:
                raise ValueError("dangling backslash in C literal")
            esc = chunk[i + 1]
            if esc == "x":
                j = i + 2
                while j < n and chunk[j] in _HEX_DIGITS:
                    j += 1
                if j == i + 2:
                    raise ValueError("empty hex escape in C literal")
                value = int(chunk[i + 2:j], 16)
                if value > 0xFF:
                    raise ValueError("hex escape out of range: %r" % chunk[i:j])
                out.append(value)
                i = j
            elif esc in "01234567":
                j = i + 1
                while j < n and j < i + 4 and chunk[j] in "01234567":
                    j += 1
                value = int(chunk[i + 1:j], 8)
                if value > 0xFF:
                    raise ValueError("octal escape out of range: %r" % chunk[i:j])
                out.append(value)
                i = j
            elif esc == "\\":
                out.append(ord("\\"))
                i += 2
            elif esc == '"':
                out.append(ord('"'))
                i += 2
            elif esc == "n":
                out.append(0x0A)
                i += 2
            elif esc == "r":
                out.append(0x0D)
                i += 2
            elif esc == "t":
                out.append(0x09)
                i += 2
            else:
                raise ValueError("unsupported escape sequence: \\" + esc)
    return bytes(out)


def verify_header_strings(header_text, strings):
    """Check that every macro in the header decodes to the exact JSON text."""
    found = {}
    order = []
    for line in header_text.splitlines():
        if not line.startswith("#define UI_STR_"):
            continue
        parts = line.split(None, 2)
        if len(parts) != 3:
            raise ValueError("malformed macro line: %r" % line)
        key, body = parts[1], parts[2]
        if key in found:
            raise ValueError("duplicate macro %s" % key)
        remainder = _C_LITERAL_RE.sub("", body).strip()
        if remainder:
            raise ValueError("unexpected tokens in macro %s: %r" % (key, remainder))
        found[key] = decode_c_literals(body)
        order.append(key)

    if order != list(strings.keys()):
        raise ValueError("header macro order/content differs from ui_strings.json")
    for key, value in strings.items():
        if found[key] != value.encode("utf-8"):
            raise ValueError("macro %s does not decode to its JSON string" % key)


# ---------------------------------------------------------------------------
# Glyph rendering
# ---------------------------------------------------------------------------

def _get_mask_with_offset(font, ch, mode):
    """Return (mask, x_offset, y_offset) relative to the text origin."""
    if hasattr(font, "getmask2"):
        mask, offset = font.getmask2(ch, mode=mode)
        return mask, int(offset[0]), int(offset[1])
    mask = font.getmask(ch, mode=mode)
    bbox = font.getbbox(ch)
    return mask, int(bbox[0]), int(bbox[1])


class GlyphRenderer:
    """Render CJK characters into 16x16 binary grids."""

    def __init__(self):
        self.fonts = []
        errors = []
        for name, path, primary in (
            [("SimSun", PRIMARY_FONT, True)]
            + [(p.stem, p, False) for p in FALLBACK_FONTS]
        ):
            if not path.is_file():
                errors.append("%s: not found" % path)
                continue
            try:
                font = ImageFont.truetype(str(path), GLYPH_H, index=0)
            except OSError as exc:
                errors.append("%s: %s" % (path, exc))
                continue
            self.fonts.append((name, font, primary))
        if not self.fonts:
            raise RuntimeError("no usable CJK font found: " + "; ".join(errors))
        self.fallbacks = {}

    def render(self, ch):
        cp = ord(ch)
        for name, font, primary in self.fonts:
            if primary:
                grid = self._render_primary(font, ch)
            else:
                grid = self._render_fallback(font, ch)
            if grid is not None:
                if not primary:
                    self.fallbacks[cp] = name
                return grid
        raise RuntimeError("U+%04X: no glyph ink rendered by any font" % cp)

    @staticmethod
    def _render_primary(font, ch):
        """Crisp embedded 16px bitmap; keep the font's native cell offset."""
        mask, ox, oy = _get_mask_with_offset(font, ch, "1")
        w, h = mask.size
        if w <= 0 or h <= 0:
            return None
        data = bytes(mask)
        grid = [[0] * GLYPH_W for _ in range(GLYPH_H)]
        ink = 0
        for y in range(h):
            row = data[y * w:(y + 1) * w]
            for x, value in enumerate(row):
                if value:
                    gx = ox + x
                    gy = oy + y
                    if gx < 0 or gy < 0 or gx >= GLYPH_W or gy >= GLYPH_H:
                        return None
                    grid[gy][gx] = 1
                    ink += 1
        return grid if ink > 0 else None

    @staticmethod
    def _render_fallback(font, ch):
        """Threshold an anti-aliased render; centre it if the origin overflows."""
        mask, ox, oy = _get_mask_with_offset(font, ch, "L")
        w, h = mask.size
        if w <= 0 or h <= 0:
            return None
        data = bytes(mask)

        min_x, min_y, max_x, max_y = w, h, -1, -1
        for y in range(h):
            for x in range(w):
                if data[y * w + x] >= 128:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
                    if y < min_y:
                        min_y = y
                    if y > max_y:
                        max_y = y
        if max_x < min_x or max_y < min_y:
            return None

        ink_w = max_x - min_x + 1
        ink_h = max_y - min_y + 1
        ink = Image.new("L", (ink_w, ink_h), 0)
        src = ink.load()
        for y in range(ink_h):
            for x in range(ink_w):
                if data[(min_y + y) * w + (min_x + x)] >= 128:
                    src[x, y] = 255

        if ink_w > GLYPH_W or ink_h > GLYPH_H:
            scale = min(GLYPH_W / float(ink_w), GLYPH_H / float(ink_h))
            nw = max(1, min(GLYPH_W, int(ink_w * scale)))
            nh = max(1, min(GLYPH_H, int(ink_h * scale)))
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            ink = ink.resize((nw, nh), resampling)
            x0 = (GLYPH_W - ink.width) // 2
            y0 = (GLYPH_H - ink.height) // 2
        else:
            nat_x = ox + min_x
            nat_y = oy + min_y
            if (0 <= nat_x and 0 <= nat_y
                    and nat_x + ink_w <= GLYPH_W and nat_y + ink_h <= GLYPH_H):
                x0, y0 = nat_x, nat_y
            else:
                x0 = (GLYPH_W - ink_w) // 2
                y0 = (GLYPH_H - ink_h) // 2

        grid = [[0] * GLYPH_W for _ in range(GLYPH_H)]
        pix = ink.load()
        count = 0
        for y in range(ink.height):
            for x in range(ink.width):
                if pix[x, y] >= 128:
                    grid[y0 + y][x0 + x] = 1
                    count += 1
        return grid if count > 0 else None


def grid_to_bytes(grid):
    """Pack a 16x16 grid into LCD_DrawBitmap format (32 bytes)."""
    out = bytearray(GLYPH_BYTES)
    for row in range(GLYPH_H):
        for col in range(GLYPH_W):
            if grid[row][col]:
                out[row * 2 + (col >> 3)] |= 1 << (col & 7)
    return bytes(out)


def build_glyphs(strings):
    codepoints = sorted({
        ord(ch)
        for value in strings.values()
        for ch in value
        if ord(ch) >= 0x80
    })
    renderer = GlyphRenderer()
    glyphs = []
    for cp in codepoints:
        bits = grid_to_bytes(renderer.render(chr(cp)))
        if not any(bits):
            raise RuntimeError("U+%04X: rendered glyph is empty" % cp)
        glyphs.append((cp, bits))
    for cp, name in sorted(renderer.fallbacks.items()):
        print("note: U+%04X rendered with fallback font %s" % (cp, name),
              file=sys.stderr)
    return codepoints, glyphs


# ---------------------------------------------------------------------------
# File generation
# ---------------------------------------------------------------------------

def build_header(strings, glyph_count):
    lines = [
        "/* Auto-generated by tools/gen_zh_font.py - do not edit by hand.",
        " *",
        " * Chinese UI strings as UTF-8 hex escapes.  This file is 7-bit ASCII;",
        " * non-ASCII text is written as \\xHH byte escapes, e.g. U+5FC3 becomes",
        " * \\xE5\\xBF\\x83.  Adjacent literals are split where a hex escape would",
        " * otherwise swallow a following ASCII hex digit.",
        " *",
        " * Glyph bitmaps: 16x16 monochrome, 32 bytes each, row-major, 2 bytes",
        " * per row, bit 0 = leftmost pixel.  %d glyphs (U+0080 and above)." % glyph_count,
        " * Source: tools/ui_strings.json.",
        " */",
        "#ifndef UI_ZH_FONT_H",
        "#define UI_ZH_FONT_H",
        "",
        "#include <stdint.h>",
        "",
        "#ifdef __cplusplus",
        'extern "C" {',
        "#endif",
        "",
        "/* UI strings (UTF-8 bytes), in the order of tools/ui_strings.json. */",
    ]
    for key, value in strings.items():
        lines.append("#define %s %s" % (key, c_string_literal(value)))
    lines.extend([
        "",
        "/* Look up a 16x16 glyph (32 bitmap bytes) by Unicode codepoint;",
        " * returns 0 when the codepoint is not in the table. */",
        "const uint8_t *UiZhFont_Find(uint32_t codepoint);",
        "/* Number of glyphs stored in the table. */",
        "uint16_t UiZhFont_Count(void);",
        "",
        "#ifdef __cplusplus",
        "}",
        "#endif",
        "",
        "#endif /* UI_ZH_FONT_H */",
        "",
    ])
    return "\n".join(lines)


def build_source(glyphs):
    n = len(glyphs)
    lines = [
        "/* Auto-generated by tools/gen_zh_font.py - do not edit by hand.",
        " *",
        " * 16x16 monochrome Chinese glyph bitmaps for the on-board UI, sorted",
        " * by Unicode codepoint for binary search.  Each glyph is 32 bytes,",
        " * row-major, 2 bytes per row, bit 0 is the leftmost pixel:",
        " *   pixel(row, col) = (bits[row * 2 + (col >> 3)] >> (col & 7)) & 1",
        " * This matches LCD_DrawBitmap(w=16, h=16) in App/Drv/LCD/lcd.c.",
        " * Source strings: tools/ui_strings.json (%d glyphs)." % n,
        " */",
        '#include "ui_zh_font.h"',
        "",
        "typedef struct {",
        "    uint32_t cp;",
        "    uint8_t bits[32];",
        "} ui_zh_glyph_t;",
        "",
        "static const ui_zh_glyph_t ui_zh_glyphs[] = {",
    ]
    for index, (cp, bits) in enumerate(glyphs):
        lines.append("    /* U+%04X */" % cp)
        lines.append("    {0x%04Xu, {" % cp)
        for offset in range(0, GLYPH_BYTES, 8):
            chunk = bits[offset:offset + 8]
            text = ", ".join("0x%02Xu" % b for b in chunk)
            if offset + 8 < GLYPH_BYTES:
                text += ","
            lines.append("        " + text)
        ending = "}}," if index + 1 < n else "}}"
        lines.append("    " + ending)
    lines.extend([
        "};",
        "",
        "uint16_t UiZhFont_Count(void)",
        "{",
        "    return (uint16_t)(sizeof(ui_zh_glyphs) / sizeof(ui_zh_glyphs[0]));",
        "}",
        "",
        "const uint8_t *UiZhFont_Find(uint32_t codepoint)",
        "{",
        "    uint32_t lo = 0u;",
        "    uint32_t hi = (uint32_t)UiZhFont_Count();",
        "    uint32_t mid;",
        "",
        "    while (lo < hi)",
        "    {",
        "        mid = lo + ((hi - lo) >> 1);",
        "        if (ui_zh_glyphs[mid].cp == codepoint)",
        "        {",
        "            return ui_zh_glyphs[mid].bits;",
        "        }",
        "        if (ui_zh_glyphs[mid].cp < codepoint)",
        "        {",
        "            lo = mid + 1u;",
        "        }",
        "        else",
        "        {",
        "            hi = mid;",
        "        }",
        "    }",
        "    return 0;",
        "}",
        "",
    ])
    return "\n".join(lines)


def ascii_bytes(name, text):
    """Encode generated text as ASCII, rejecting any non-ASCII character."""
    try:
        data = text.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RuntimeError("%s contains a non-ASCII character: %s" % (name, exc))
    for offset, byte in enumerate(data):
        if byte >= 0x80:
            raise RuntimeError("%s has a non-ASCII byte at offset %d" % (name, offset))
    return data


def generate(strings):
    """Build both generated files in memory and self-check them."""
    codepoints, glyphs = build_glyphs(strings)
    header_text = build_header(strings, len(glyphs))
    source_text = build_source(glyphs)
    verify_header_strings(header_text, strings)
    header = ascii_bytes("App/Inc/ui_zh_font.h", header_text)
    source = ascii_bytes("App/Src/ui_zh_font.c", source_text)
    return codepoints, glyphs, header, source


# ---------------------------------------------------------------------------
# Optional preview image (for visual inspection only)
# ---------------------------------------------------------------------------

def _bitmap_pixel(bits, row, col):
    return (bits[row * 2 + (col >> 3)] >> (col & 7)) & 1


def _load_ascii_1608():
    try:
        text = LCD_FONT_C.read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    start = text.find("ascii_1608")
    if start < 0:
        return None
    end = text.find("};", start)
    if end < 0:
        return None
    block = text[start:end]
    font = {}
    for match in re.finditer(r"\{([^{}]*)\}", block):
        values = [int(v, 16) for v in re.findall(r"0x[0-9A-Fa-f]{1,2}", match.group(1))]
        if len(values) == 16:
            font[0x20 + len(font)] = bytes(values)
            if len(font) == 95:
                break
    return font if len(font) == 95 else None


def write_preview(out_path, strings, glyphs):
    glyph_map = {cp: bits for cp, bits in glyphs}
    ascii_font = _load_ascii_1608()
    if ascii_font is None:
        print("note: ASCII 8x16 font not found; ASCII cells left blank",
              file=sys.stderr)

    rows = []
    for _, value in strings.items():
        cells = []
        for ch in value:
            cp = ord(ch)
            if cp >= 0x80:
                bits = glyph_map.get(cp)
                if bits is None:
                    raise RuntimeError("preview: missing glyph U+%04X" % cp)
                cells.append((GLYPH_W, bits, True))
            else:
                bits = ascii_font.get(cp) if ascii_font else None
                cells.append((8, bits, False))
        rows.append(cells)

    ncols = 2 if len(rows) > 8 else 1
    per_col = (len(rows) + ncols - 1) // ncols
    col_rows = [rows[i * per_col:(i + 1) * per_col] for i in range(ncols)]
    col_widths = []
    for crows in col_rows:
        widths = [sum(w for w, _, _ in cells) for cells in crows]
        col_widths.append(max(widths) if widths else 0)

    pad = 6
    col_gap = 16
    row_gap = 4
    row_h = GLYPH_H
    width = pad * 2 + sum(col_widths) + col_gap * (ncols - 1)
    height = pad * 2 + per_col * row_h + (per_col - 1) * row_gap
    img = Image.new("RGB", (max(width, 1), max(height, 1)), (255, 255, 255))
    px = img.load()
    border = (222, 232, 242)
    ink = (0, 0, 0)

    for ci, crows in enumerate(col_rows):
        x0 = pad + sum(col_widths[:ci]) + col_gap * ci
        y = pad
        for cells in crows:
            x = x0
            for w, bits, is_cjk in cells:
                for yy in range(row_h):
                    px[x, y + yy] = border
                    px[x + w - 1, y + yy] = border
                for xx in range(w):
                    px[x + xx, y] = border
                    px[x + xx, y + row_h - 1] = border
                if bits is not None:
                    for r in range(row_h):
                        for c in range(w):
                            if is_cjk:
                                on = _bitmap_pixel(bits, r, c)
                            else:
                                on = (bits[r] >> c) & 1
                            if on:
                                px[x + c, y + r] = ink
                x += w
            y += row_h + row_gap

    scale = 2
    img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
    out = Path(out_path)
    if not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate App/Inc/ui_zh_font.h and App/Src/ui_zh_font.c "
                    "from tools/ui_strings.json.")
    parser.add_argument("--check", action="store_true",
                        help="verify the generated files are in sync; write nothing")
    parser.add_argument("--preview", metavar="PNG",
                        help="write a visual preview PNG of the rendered strings")
    args = parser.parse_args(argv)
    if args.check and args.preview:
        parser.error("--preview cannot be combined with --check")

    try:
        strings = load_strings()
        codepoints, glyphs, header, source = generate(strings)
    except Exception as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1

    if args.check:
        ok = True
        for path, expected in ((OUT_H, header), (OUT_C, source)):
            rel = path.relative_to(ROOT).as_posix()
            if not path.is_file():
                print("MISMATCH: %s is missing" % rel)
                ok = False
                continue
            try:
                raw = path.read_bytes()
            except OSError as exc:
                print("MISMATCH: %s cannot be read: %s" % (rel, exc))
                ok = False
                continue
            if any(byte >= 0x80 for byte in raw):
                print("MISMATCH: %s contains non-ASCII bytes" % rel)
                ok = False
            elif raw.replace(b"\r\n", b"\n") != expected.replace(b"\r\n", b"\n"):
                print("MISMATCH: %s is out of date" % rel)
                ok = False
        if not ok:
            print("MISMATCH: run python tools/gen_zh_font.py to regenerate")
            return 1
        print("OK: ui_zh_font.h and ui_zh_font.c are in sync (%d glyphs)" % len(glyphs))
        return 0

    for path, data in ((OUT_H, header), (OUT_C, source)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print("wrote %s (%d bytes)" % (path.relative_to(ROOT).as_posix(), len(data)))
    print("generated %d glyphs from %d strings" % (len(glyphs), len(strings)))
    if args.preview:
        out = write_preview(args.preview, strings, glyphs)
        print("wrote preview %s" % out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
