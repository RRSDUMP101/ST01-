"""Saddle-stitch imposition with bleed and crop marks, two pages side by side on a large sheet (printed duplex).

usage: python3 impose_spread.py bleed.pdf out.pdf TRIM_W TRIM_H [SHEET_W SHEET_H] [BLEED]
  bleed.pdf : pages of (TRIM_W + 2*BLEED) x (TRIM_H + 2*BLEED) mm, artwork running into the bleed
  defaults  : sheet SRA3 landscape 450 x 320 mm, bleed 3 mm
Sheet k front = [n-2k | 2k+1], back = [2k+2 | n-2k-1] (n padded to a multiple of 4). At the fold the two pages butt
without bleed; the outer three sides keep it. Crop marks at the spread corners, fold marks at the spine.
Print duplex, flip on the SHORT edge, 100 % scale; trim, stack in order, fold, staple on the fold.
"""
import sys
from pypdf import PdfReader, PdfWriter, Transformation, PageObject
from pypdf.generic import StreamObject, NameObject, RectangleObject

MM = 72 / 25.4


def clipped(w, page, rect):
    """copy of page with its content clipped to rect (page user space)"""
    p = w.add_page(page)          # cloned into the writer with its resources
    x, y, cw, ch = rect
    st = StreamObject()
    st.set_data(f"q {x:.3f} {y:.3f} {cw:.3f} {ch:.3f} re W n\n".encode() + p.get_contents().get_data() + b"\nQ")
    p[NameObject("/Contents")] = w._add_object(st)
    return p


def main(src, dst, tw, th, sw=450, sh=320, bl=3):
    tw, th, sw, sh, bl = (float(v) * MM for v in (tw, th, sw, sh, bl))
    r = PdfReader(src)
    pages = list(r.pages)
    n = (len(pages) + 3) // 4 * 4
    order = []
    for k in range(n // 4):
        order += [(n - 2 * k, 2 * k + 1), (2 * k + 2, n - 2 * k - 1)]
    tmp = PdfWriter()
    out = PdfWriter()
    x0, y0 = (sw - 2 * tw) / 2, (sh - th) / 2              # spread trim, bottom-left
    for left, right in order:
        sheet = PageObject.create_blank_page(width=sw, height=sh)
        for slot, num in ((0, left), (1, right)):
            if num > len(pages):
                continue
            # clip: outer sides keep the bleed, the fold side stops at the trim
            rect = (0, 0, tw + bl, th + 2 * bl) if slot == 0 else (bl, 0, tw + bl, th + 2 * bl)
            p = clipped(tmp, pages[num - 1], rect)
            dx = x0 - bl + slot * tw
            sheet.merge_transformed_page(p, Transformation().translate(dx, y0 - bl))
        g, L = bl + 1 * MM, 6 * MM
        ops = ["q 0.25 w 0 0 0 1 K"]
        for x in (x0, x0 + 2 * tw):
            ops += [f"{x:.2f} {y0 - g:.2f} m {x:.2f} {y0 - g - L:.2f} l S", f"{x:.2f} {y0 + th + g:.2f} m {x:.2f} {y0 + th + g + L:.2f} l S"]
        for y in (y0, y0 + th):
            ops += [f"{x0 - g:.2f} {y:.2f} m {x0 - g - L:.2f} {y:.2f} l S", f"{x0 + 2 * tw + g:.2f} {y:.2f} m {x0 + 2 * tw + g + L:.2f} {y:.2f} l S"]
        xf = x0 + tw                                         # fold marks (dashed) at the spine
        ops += [f"[2 2] 0 d {xf:.2f} {y0 - g:.2f} m {xf:.2f} {y0 - g - L:.2f} l S {xf:.2f} {y0 + th + g:.2f} m {xf:.2f} {y0 + th + g + L:.2f} l S [] 0 d"]
        ops.append(f"BT /Helv 6 Tf {x0:.2f} {y0 + th + g + L + 2 * MM:.2f} Td (sheet {len(out.pages) // 2 + 1} {'front' if len(out.pages) % 2 == 0 else 'back'}: p.{left} | p.{right}) Tj ET Q")
        st = StreamObject(); st.set_data(" ".join(ops).encode())
        mk = PageObject.create_blank_page(width=sw, height=sh)
        mk[NameObject("/Contents")] = out._add_object(st)
        from pypdf.generic import DictionaryObject
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        mk[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/Helv"): out._add_object(font)})})
        sheet.merge_page(mk)
        sheet.trimbox = RectangleObject([x0, y0, x0 + 2 * tw, y0 + th])
        sheet.bleedbox = RectangleObject([x0 - bl, y0 - bl, x0 + 2 * tw + bl, y0 + th + bl])
        out.add_page(sheet)
    out.write(dst)
    print(f"{len(pages)} pages → {len(order)} sides ({len(order) // 2} sheets) on {sw / MM:.0f} x {sh / MM:.0f} mm: {order}")


if __name__ == "__main__":
    main(*sys.argv[1:])
