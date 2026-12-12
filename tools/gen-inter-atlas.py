#!/usr/bin/env python3
"""Generate the Inter glyph atlas used by the FerOS desktop GUI.

Pre-renders Inter (https://github.com/rsms/inter, SIL OFL 1.1 -- see
gui/ui/Inter-LICENSE.txt) glyphs into proportional anti-aliased alpha
bitmaps and emits them as Ferra source (gui/ui/inter-atlas.fer): hex
alpha data plus packed per-glyph metrics.  The atlas is plain UTF-8
text, so it can be committed and snapshot-pushed like any source file;
the TTF binaries themselves are not committed.

Usage:
    python3 tools/gen-inter-atlas.py [Inter-Regular.ttf] [Inter-SemiBold.ttf]

Defaults look for the fonts in ./Inter-Regular.ttf etc.  Download the
official release zip from https://github.com/rsms/inter/releases
(Inter-4.1.zip, extras/ttf/) and point the script at the two TTFs.

Dependency: Python 3 + Pillow (which bundles FreeType).

Sizes (px em): small 11 Regular, body 13 Regular, body-semibold 13
SemiBold, big-semibold 16 SemiBold, title 20 SemiBold.

Charset (230 glyphs, sorted by codepoint; gui/ui/inter.fer binary
searches the emitted codepoint table after UTF-8 decoding):

  index 0   .notdef (codepoint 0 in the table; rendered via the
            unassigned U+FFFF, which FreeType maps to .notdef).
            inter.fer draws it for any unsupported codepoint and
            for invalid UTF-8 bytes.
  32..126   printable ASCII
  Vietnamese, precomposed (NFC) only:
    - Latin-1 vowels with tone marks used in Vietnamese
      (A-grave..Y-acute and lowercase, 32 codepoints)
    - Latin Extended-A/B: A-breve, D-stroke (d/D with stroke),
      I-tilde, U-tilde, O-horn, U-horn, both cases (12)
    - Latin Extended Additional U+1EA0..U+1EF9: the stacked
      vowel+tone combinations (90)
  Combining marks (U+0300..) are deliberately not included:
  decomposed (NFD) text renders the base letter plus .notdef per
  mark.  See docs/DESKTOP-UI.md.

The generator fails if any requested glyph renders identically to
.notdef (i.e. the font lacks it), so a font without Vietnamese
coverage cannot silently produce a box-filled atlas.
"""
import sys

from PIL import Image, ImageDraw, ImageFont

VIETNAMESE = sorted(set(
    # Latin-1: A-grave A-acute A-circumflex A-tilde, E-grave E-acute
    # E-circumflex, I-grave I-acute, O-grave O-acute O-circumflex
    # O-tilde, U-grave U-acute, Y-acute, and lowercase.
    [ord(c) for c in "ÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝàáâãèéêìíòóôõùúý"]
    # Latin Extended: A-breve, D-stroke, I-tilde, U-tilde,
    # O-horn, U-horn, both cases.
    + [0x0102, 0x0103, 0x0110, 0x0111, 0x0128, 0x0129,
       0x0168, 0x0169, 0x01A0, 0x01A1, 0x01AF, 0x01B0]
    # Latin Extended Additional: precomposed Vietnamese vowels
    # with stacked diacritics + tone marks.
    + list(range(0x1EA0, 0x1EFA))
))
# Glyph 0 is .notdef (table codepoint 0); the rest sort ascending
# so inter.fer can binary-search the codepoint table.
CODEPOINTS = [0] + list(range(32, 127)) + VIETNAMESE
assert CODEPOINTS == sorted(CODEPOINTS) and len(CODEPOINTS) == 230

# (name, font file index, px size)
SIZES = [
    ("small", 0, 11),
    ("body", 0, 13),
    ("body-semibold", 1, 13),
    ("big-semibold", 1, 16),
    ("title", 1, 20),
]

# Pen origin inside the render canvas.  Stacked Vietnamese glyphs
# (e.g. U+1EC8) ink well above the ascent; the old 4px top pad
# clipped them at 13px SemiBold, so pad generously and assert the
# ink never touches the canvas edge.
PAD_X = 8
PAD_Y = 16


def render_glyph(font, ascent, descent, px, cp):
    ch = "\uFFFF" if cp == 0 else chr(cp)  # U+FFFF -> .notdef
    adv = round(font.getlength(ch))
    img = Image.new("L", (px * 3 + PAD_X * 2, ascent + descent + PAD_Y * 2), 0)
    d = ImageDraw.Draw(img)
    d.text((PAD_X, PAD_Y), ch, font=font, fill=255)
    bbox = img.getbbox()
    if bbox is None:  # space and friends: no ink
        return adv, 0, 0, 0, 0, b""
    x0, y0, x1, y1 = bbox
    assert 0 < x0 and 0 < y0 and x1 < img.width and y1 < img.height, \
        f"glyph U+{cp:04X} clipped by render canvas"
    crop = img.crop(bbox)
    # bearing_x: ink left edge relative to pen origin.
    # bearing_y: ink top edge relative to baseline (negative = above).
    return (adv, x0 - PAD_X, y0 - PAD_Y - ascent,
            x1 - x0, y1 - y0, crop.tobytes())


def render(path, px):
    font = ImageFont.truetype(path, px)
    ascent, descent = font.getmetrics()
    glyphs = []
    alpha = bytearray()
    notdef = None
    for cp in CODEPOINTS:
        adv, bx, by, w, h, bits = render_glyph(font, ascent, descent, px, cp)
        if cp == 0:
            notdef = (adv, bx, by, w, h, bits)
        elif (adv, bx, by, w, h, bits) == notdef:
            raise SystemExit(
                f"{path}: glyph U+{cp:04X} ({chr(cp)!r}) renders as "
                f".notdef -- font lacks Vietnamese coverage")
        glyphs.append((adv, bx, by, w, h, len(alpha)))
        alpha.extend(bits)
    return ascent, descent, glyphs, bytes(alpha)


def hex_lines(data, indent="    "):
    # One long literal per blob.  Ferra string literals have no
    # hex escapes; a "+" concat chain of ~270 chunks corrupted
    # the heap at runtime (desktop USER FAULT in the allocator,
    # 2026-12-12), so the hex is a single literal instead.
    return [f'{indent}"{data.hex()}"']


def main():
    regular = sys.argv[1] if len(sys.argv) > 1 else "Inter-Regular.ttf"
    semibold = sys.argv[2] if len(sys.argv) > 2 else "Inter-SemiBold.ttf"
    paths = [regular, semibold]
    out = []
    out.append("// Generated by tools/gen-inter-atlas.py from Inter 4.1")
    out.append("// (Inter-Regular.ttf / Inter-SemiBold.ttf, SIL OFL 1.1 --")
    out.append("// see gui/ui/Inter-LICENSE.txt).  Do not hand-edit;")
    out.append("// regenerate instead.")
    out.append("//")
    out.append("// Charset: 230 glyphs sorted by codepoint -- index 0 is")
    out.append("// .notdef (table codepoint 0), then printable ASCII")
    out.append("// 32..126, then 134 precomposed Vietnamese codepoints")
    out.append("// (Latin-1 tone vowels, Latin Extended A-breve/D-stroke/")
    out.append("// I-tilde/U-tilde/O-horn/U-horn, U+1EA0..U+1EF9).")
    out.append("// gui/ui/inter.fer UTF-8-decodes text, binary-searches")
    out.append("// inter_codepoints() (u16 little-endian per glyph) and")
    out.append("// falls back to glyph 0 (.notdef) for anything else.")
    out.append("//")
    out.append("// Arena layout (INTER_ARENA_BYTES, decoded once by")
    out.append("// inter_fonts): [codepoints 2*N][per size: metrics")
    out.append("// 7*N, alpha].  Packed metrics per glyph:")
    out.append("// [advance, bearing_x+8, bearing_y+32, width, height,")
    out.append("//  alpha_offset_lo, alpha_offset_hi] (7 bytes each).")
    out.append("")
    codepoints = bytearray()
    for cp in CODEPOINTS:
        codepoints += bytes([cp & 0xFF, (cp >> 8) & 0xFF])
    out.append(f"fn inter_glyph_count() -> i64 {{ {len(CODEPOINTS)} }}")
    out.append("fn inter_codepoints() -> &str {")
    out.extend(hex_lines(bytes(codepoints)))
    out.append("}")
    out.append("")
    total_alpha = 0
    for idx, (name, which, px) in enumerate(SIZES):
        ascent, descent, glyphs, alpha = render(paths[which], px)
        total_alpha += len(alpha)
        metrics = bytearray()
        for adv, bx, by, w, h, off in glyphs:
            assert 0 <= adv < 256 and -8 <= bx < 248
            assert -32 <= by < 224 and w < 256 and h < 256
            assert off < 65536, f"size {idx} alpha offset overflow"
            metrics += bytes([adv, bx + 8, by + 32, w, h,
                              off & 0xFF, (off >> 8) & 0xFF])
        out.append(f"// size {idx}: {name} {px}px")
        out.append(f"fn inter_ascent_{idx}() -> i64 {{ {ascent} }}")
        out.append(f"fn inter_alpha_len_{idx}() -> i64 {{ {len(alpha)} }}")
        out.append(f"fn inter_descent_{idx}() -> i64 {{ {descent} }}")
        out.append(f"fn inter_alpha_{idx}() -> &str {{")
        out.extend(hex_lines(alpha))
        out.append("}")
        out.append(f"fn inter_metrics_{idx}() -> &str {{")
        out.extend(hex_lines(bytes(metrics)))
        out.append("}")
        out.append("")
        print(f"size {idx} {name}: ascent={ascent} descent={descent} "
              f"alpha={len(alpha)}B metrics={len(metrics)}B")
    out.append(f"fn inter_size_count() -> i64 {{ {len(SIZES)} }}")
    arena = len(codepoints) + len(SIZES) * len(CODEPOINTS) * 7 + total_alpha
    out.append(f"const INTER_ARENA_BYTES: usize = {arena};")
    text = "\n".join(out) + "\n"
    dest = "gui/ui/inter-atlas.fer"
    with open(dest, "w") as f:
        f.write(text)
    print(f"wrote {dest}: {len(text)} chars, {len(CODEPOINTS)} glyphs "
          f"({len(VIETNAMESE)} Vietnamese), {total_alpha} alpha bytes, "
          f"arena {arena} bytes")


if __name__ == "__main__":
    main()
