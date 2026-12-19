"""Generate examples/sample.pdf: a two-page, two-column paper with figures, a table and an equation.

Everything in it is drawn here, so it's free to share and makes a quick end-to-end test.
Usage: python examples/make_sample.py
"""
import math
import pathlib

import pymupdf

OUT = pathlib.Path(__file__).with_name("sample.pdf")
W, H, M, GAP = 612, 792, 54, 18
COL = (W - 2 * M - GAP) / 2
CSS = "* {font-family: serif; font-size: 9.5pt; line-height: 1.3; text-align: justify;} p {margin: 0 0 5pt 0;}"
CAP_CSS = "* {font-family: sans-serif; font-size: 8pt; line-height: 1.25;}"

BODY1 = """<p><b>1 Introduction.</b> Most papers in a reading library arrive as PDFs with a usable text layer, but the text
layer alone loses structure: columns interleave, equations flatten into symbol soup, and table cells run together.
A scanned paper has no text layer at all. This sample exercises each of those cases on a small scale.</p>
<p>We model a quantity <i>y</i> that decays toward a floor while oscillating. The model is</p>
<p style="text-align:center"><i>y</i>(<i>t</i>) = <i>a</i> e<sup>&#8722;<i>t</i>/&#964;</sup> cos(&#969;<i>t</i>) + <i>b</i>,&#160;&#160;&#160;&#160;(1)</p>
<p>with amplitude <i>a</i>, time constant &#964;, angular frequency &#969; and floor <i>b</i>. Figure 1 shows two
settings of &#964;. Table 1 lists the fitted parameters for three synthetic runs.</p>
<p><b>2 Method.</b> Each run draws 200 samples of equation (1) with Gaussian noise, then fits the four parameters by
least squares. We report the median of 50 restarts.</p>"""

BODY2 = """<p><b>3 Results.</b> Longer time constants keep the oscillation visible for most of the window, while short
ones collapse onto the floor within a few periods. The fitted values in Table 1 recover the generating parameters to
within a few percent.</p>
<p>Figure 2 compares the fitting error across noise levels. Error grows roughly linearly with the noise, and run C,
with the shortest time constant, is the hardest to fit because little of the oscillation survives.</p>
<p><b>4 Discussion.</b> A reader skimming this page wants three things from an extractor: the prose in reading
order, each figure as an image with its caption, and each table as rows and columns rather than a smear of numbers.</p>"""


def html_box(page, rect, html, css=CSS):
    spare = page.insert_htmlbox(rect, html, css=css)
    return spare


def axes(shape, r, xlabel, ylabel, page):
    shape.draw_line(r.bl, r.br); shape.draw_line(r.bl, r.tl)
    shape.finish(color=(0, 0, 0), width=0.8)
    for i in range(5):
        x = r.x0 + i * r.width / 4
        shape.draw_line((x, r.y1), (x, r.y1 + 3)); shape.finish(color=(0, 0, 0), width=0.6)
        page.insert_text((x - 3, r.y1 + 11), str(i * 5), fontsize=6.5)
    page.insert_text((r.x0 + r.width / 2 - 10, r.y1 + 21), xlabel, fontsize=7)
    page.insert_text((r.x0 - 14, r.y0 + r.height / 2 + 10), ylabel, fontsize=7, rotate=90)


def line_plot(page, r):
    s = page.new_shape()
    inner = pymupdf.Rect(r.x0 + 22, r.y0 + 6, r.x1 - 6, r.y1 - 26)
    axes(s, inner, "time t", "y(t)", page)
    for tau, color in ((12.0, (0.1, 0.35, 0.8)), (3.0, (0.85, 0.3, 0.1))):
        pts = []
        for i in range(161):
            t = 20 * i / 160
            y = math.exp(-t / tau) * math.cos(1.6 * t) + 0.2
            pts.append(pymupdf.Point(inner.x0 + inner.width * t / 20, inner.y1 - inner.height * (y + 0.85) / 2.1))
        s.draw_polyline(pts); s.finish(color=color, width=1.1, closePath=False)
    s.commit()
    page.insert_text((inner.x1 - 52, inner.y0 + 10), "tau = 12", fontsize=6.5, color=(0.1, 0.35, 0.8))
    page.insert_text((inner.x1 - 52, inner.y0 + 19), "tau = 3", fontsize=6.5, color=(0.85, 0.3, 0.1))


def bar_plot(page, r):
    s = page.new_shape()
    inner = pymupdf.Rect(r.x0 + 30, r.y0 + 8, r.x1 - 10, r.y1 - 26)
    axes(s, inner, "noise level (% of amplitude)", "fit error (%)", page)
    runs = {"A": (0.1, 0.35, 0.8), "B": (0.2, 0.6, 0.3), "C": (0.85, 0.3, 0.1)}
    for i, noise in enumerate((0, 5, 10, 15, 20)):
        for j, (run, color) in enumerate(runs.items()):
            err = 0.4 + noise * (0.18 + 0.12 * j)
            x = inner.x0 + i * inner.width / 4 - 9 + j * 6 if i else inner.x0 + 2 + j * 6
            s.draw_rect(pymupdf.Rect(x, inner.y1 - inner.height * err / 9.5, x + 5, inner.y1))
            s.finish(color=None, fill=color)
    s.commit()
    for j, (run, color) in enumerate(runs.items()):
        page.insert_text((inner.x0 + 10, inner.y0 + 8 + 9 * j), f"run {run}", fontsize=6.5, color=color)


def main():
    doc = pymupdf.open()
    left = pymupdf.Rect(M, 0, M + COL, H - M)
    right = pymupdf.Rect(M + COL + GAP, 0, W - M, H - M)

    p = doc.new_page(width=W, height=H)
    html_box(p, pymupdf.Rect(M, M, W - M, M + 60),
             "<h1 style='font-family:sans-serif;font-size:16pt;text-align:center;margin:0'>A Sample Paper for Testing Extraction</h1>"
             "<p style='text-align:center;font-size:9pt'>paper-extract example · generated, not published</p>")
    top = M + 70
    html_box(p, pymupdf.Rect(left.x0, top, left.x1, H - M), BODY1)
    # Figure 1, right column, caption below
    fig1 = pymupdf.Rect(right.x0, top, right.x1, top + 170)
    line_plot(p, fig1)
    html_box(p, pymupdf.Rect(right.x0, fig1.y1 + 4, right.x1, fig1.y1 + 44),
             "<p><b>Figure 1.</b> Equation (1) with a = 1, b = 0.2 and &#969; = 1.6 for two time constants. "
             "The short time constant settles within three periods.</p>", CAP_CSS)
    # Table 1, right column, caption above
    ty = fig1.y1 + 62
    html_box(p, pymupdf.Rect(right.x0, ty, right.x1, ty + 30),
             "<p><b>Table 1.</b> Fitted parameters, median of 50 restarts.</p>", CAP_CSS)
    rows = [("Run", "a", "&#964;", "&#969;", "b"), ("A", "1.02", "11.7", "1.60", "0.19"),
            ("B", "0.98", "6.1", "1.59", "0.21"), ("C", "1.05", "2.9", "1.62", "0.20")]
    table = "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'} style='padding:2pt 8pt;border-bottom:0.5pt solid #000'>{c}</{'th' if i == 0 else 'td'}>"
                                     for c in row) + "</tr>" for i, row in enumerate(rows))
    html_box(p, pymupdf.Rect(right.x0, ty + 18, right.x1, ty + 110),
             f"<table style='border-collapse:collapse;margin:auto;font-size:9pt'>{table}</table>")

    p2 = doc.new_page(width=W, height=H)
    fig2 = pymupdf.Rect(M + 60, M, W - M - 60, M + 210)
    bar_plot(p2, fig2)
    html_box(p2, pymupdf.Rect(M, fig2.y1 + 6, W - M, fig2.y1 + 40),
             "<p><b>Figure 2.</b> Fitting error against noise level for the three runs in Table 1. "
             "Run C has the shortest time constant and the largest error at every noise level.</p>", CAP_CSS)
    y = fig2.y1 + 52
    html_box(p2, pymupdf.Rect(left.x0, y, left.x1, H - M), BODY2)
    html_box(p2, pymupdf.Rect(right.x0, y, right.x1, H - M),
             "<p><b>5 Limitations.</b> The runs are synthetic and noise-free in structure, so they say nothing about "
             "real measurement artefacts. The sample exists to check an extraction pipeline end to end: two columns, "
             "an equation, a table with its caption above, and figures with captions below.</p>")
    doc.set_metadata({"title": "A Sample Paper for Testing Extraction", "author": "paper-extract"})
    doc.save(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
