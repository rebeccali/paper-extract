"""Find figures and tables in a Marker JSON document, match them to captions, and pick crop boxes.

Coordinates are PDF points with a top-left origin, the same as Marker and PyMuPDF.
"""
import html, re, unicodedata
from html.parser import HTMLParser

import pymupdf

DPI = 200
FIG_TYPES = {"Figure", "Picture", "Diagram", "Chart"}
CAPTION_RE = re.compile(
    r"^\s*((?:Extended\s+Data\s+|Supplementary\s+)?(?:Fig(?:ure)?s?\.?|FIGURE|FIG\.?|Table|TABLE)\s*S?\d+(?:\.\d+)*[a-z]?)"
    r"(?=\s*[|.:—–-]|\s+[A-Z(]|\s*$)")
MIN_SIDE, MIN_AREA = 50, 15000  # pt; smaller uncaptioned pictures are logos and icons
PAD = 4  # pt of margin around the figure-plus-caption crop


def plain(h):
    t = re.sub(r"<[^>]+>", " ", h or "")
    return unicodedata.normalize("NFC", " ".join(html.unescape(t).split()))


def label_of(text):
    m = CAPTION_RE.match(text or "")
    if not m:
        return None
    lab = " ".join(m.group(1).split())
    prefix = "Extended Data " if lab.lower().startswith("extended") else "Supplementary " if lab.lower().startswith("supp") else ""
    kind = "Table" if re.search(r"tab", lab, re.I) else "Figure"
    return f"{prefix}{kind} {re.search(r'S?\d+(?:\.\d+)*[a-z]?$', lab).group()}"


def kind_of_label(lab):
    return "table" if lab and "Table" in lab else "figure"


class TableToRows(HTMLParser):
    def __init__(self):
        super().__init__(); self.rows, self.cell, self.span = [], None, 1

    def handle_starttag(self, tag, attrs):
        if tag == "tr": self.rows.append([])
        elif tag in ("td", "th"): self.cell, self.span = [], int(dict(attrs).get("colspan", 1) or 1)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.rows:
            self.rows[-1].append(" ".join("".join(self.cell).split()))
            self.rows[-1].extend([""] * (self.span - 1)); self.cell = None

    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)


def table_markdown(h):
    p = TableToRows(); p.feed(h or "")
    rows = [r for r in p.rows if r]
    if not rows: return None
    w = max(len(r) for r in rows)
    rows = [[c.replace("|", "\\|") for c in r] + [""] * (w - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * w]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def inside_x(r, span, frac=0.6):
    """True when most of r's width lies within span's columns."""
    return max(0, min(r[2], span[2]) - max(r[0], span[0])) >= frac * max(1, r[2] - r[0])


def overlap_x(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) / max(1, min(a[2] - a[0], b[2] - b[0]))


def extend_caption(text, bbox, tblocks):
    """A label on its own line ("FIGURE 2"): join the caption body printed right below it."""
    if len(text) > 40: return text, bbox
    bb = list(bbox)
    for nx0, ny0, nx1, ny1, ntxt, *_ in sorted(tblocks, key=lambda b: b[1]):
        if ny0 < bb[3] - 1 or overlap_x(bb, (nx0, ny0, nx1, ny1)) < 0.5: continue
        if ny0 - bb[3] > 8: break
        text += " " + unicodedata.normalize("NFC", " ".join(ntxt.split()))
        bb = [min(bb[0], nx0), bb[1], max(bb[2], nx1), ny1]
        if len(text) > 200: break
    return text, bb


def fallback_region(page, cap_bbox, kind, blocks, other_caps=(), own=None):
    """Images and vector drawings between a caption and the nearest paragraph, heading or other caption
    (above the caption for figures, below it for tables). Used for captions Marker left without a figure,
    and to grow figures Marker boxed too tightly (`own` is then the figure's current box)."""
    cap = pymupdf.Rect(cap_bbox)
    span = cap | own if own else cap
    images = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
    drawings = [d["rect"] for d in page.get_drawings()]
    headers = [pymupdf.Rect(b["bbox"]) + (-2, -2, 2, 6) for b in blocks
               if b["block_type"] in ("PageHeader", "SectionHeader") and b["bbox"][3] - b["bbox"][1] < 30
               and b["bbox"][1] < page.rect.y0 + 0.1 * page.rect.height]  # running header (Marker may call it a section header)

    def on_graphics(r):
        """Text lying on an image or a cluster of drawings is part of a figure (labels, legends)."""
        r = pymupdf.Rect(r)
        if any((r & im).get_area() > 0.5 * r.get_area() for im in images): return True
        return sum(1 for g in drawings if g.width > 2 and g.height > 2 and r.contains((g.tl + g.br) * 0.5)) >= 5  # rules don't count

    def is_stop(b):
        t = b["block_type"]
        if t in ("SectionHeader", "Equation", "ListGroup", "Table", "TableGroup"): return True
        if t == "PageHeader": return b["bbox"][3] - b["bbox"][1] < 30  # Marker sometimes calls a whole figure a header
        if t != "Text" or label_of(plain(b["html"])) or on_graphics(b["bbox"]): return False
        return len(plain(b["html"])) >= 200 or not inside_x(b["bbox"], span)  # a paragraph, or text crossing columns (titles, authors)

    stops = [b["bbox"] for b in blocks if is_stop(b) and overlap_x(b["bbox"], cap_bbox) > 0.3
             and not (own and pymupdf.Rect(b["bbox"]).intersects(own))]  # the figure's own block never stops it
    stops += [c for c in other_caps if overlap_x(c, cap_bbox) > 0.3]  # another figure or caption ends the search
    if kind == "table":
        lo = cap.y1; hi = min([s[1] for s in stops if s[1] >= cap.y1 - 1] + [page.rect.y1 - 30])
    else:
        hi = cap.y0; lo = max([s[3] for s in stops if s[3] <= cap.y0 + 1] + [page.rect.y0 + 30])
    in_band = lambda r: r.y0 >= lo - 2 and r.y1 <= hi + 2 and not r.is_empty and not any(r.intersects(h) for h in headers)
    gfx = [r for r in images + [d for d in drawings if d.width * d.height > 4 or d.width > 20]
           if inside_x(r, span) and in_band(r)]  # graphics in the caption's column, not the next one
    if not gfx: return None
    txt = [pymupdf.Rect(b["bbox"]) for b in blocks if b["block_type"] == "Text" and not is_stop(b)
           and not label_of(plain(b["html"])) and inside_x(b["bbox"], span)]  # figure text in the column
    u = pymupdf.Rect(gfx[0])
    for r in gfx[1:] + [t for t in txt if in_band(t)]: u |= r
    u = (u + (-6, -6, 6, 6)) & page.rect
    u.y0, u.y1 = max(u.y0, lo), min(u.y1, hi)  # padding never crosses a stop or the caption
    if kind == "table": u.y0 = max(u.y0, cap.y1 + 1)
    else: u.y1 = min(u.y1, cap.y0 - 1)
    return [u.x0, u.y0, u.x1, u.y1] if u.width * u.height > 5000 else None


def text_lines(page):
    """PDF text lines as (rect, font size, text, block number)."""
    out = []
    for bn, b in enumerate(page.get_text("dict")["blocks"]):
        for l in b.get("lines", []):
            spans = [s for s in l["spans"] if s["text"].strip()]
            if spans:
                out.append((pymupdf.Rect(l["bbox"]), round(max(s["size"] for s in spans), 1),
                            "".join(s["text"] for s in spans), bn))
    return out


def dominant_size(doc):
    """The body text font size: the size carrying the most characters."""
    count = {}
    for page in doc:
        for _, size, txt, _ in text_lines(page):
            count[size] = count.get(size, 0) + len(txt)
    return max(count, key=count.get) if count else None


def refine_caption(text, bbox, lines, body_size):
    """Fit a caption box to the caption's own font: drops body text Marker merged into it, and
    adds a continuation set in the next column (only when captions use a smaller font than the body)."""
    r = pymupdf.Rect(bbox)
    inside = [l for l in lines if r.contains(l[0].tl + (l[0].br - l[0].tl) * 0.5)]
    if not inside: return text, bbox  # scanned page: no text layer
    first = sorted(inside, key=lambda l: (l[0].y0, l[0].x0))[0]  # the label line, sometimes in its own size
    chars = {}
    for l in inside: chars[l[1]] = chars.get(l[1], 0) + len(l[2])
    size0 = max(chars, key=chars.get)  # the caption's font: the size carrying most of its characters
    if body_size is None or size0 >= body_size - 0.3: return text, bbox  # same font as body: can't tell apart
    keep = [first[0]] + [l[0] for l in inside if abs(l[1] - size0) <= 0.3]
    u = pymupdf.Rect(keep[0])
    for k in keep[1:]: u |= k
    # continuation in another column: a block in the caption font that starts level with the caption
    by_block = {}
    for l in lines:
        if not r.intersects(l[0]): by_block.setdefault(l[3], []).append(l)
    for bl in by_block.values():
        top = min(l[0].y0 for l in bl); x0 = min(l[0].x0 for l in bl); x1 = max(l[0].x1 for l in bl)
        if abs(top - u.y0) > 3 or not all(abs(l[1] - size0) <= 0.3 for l in bl): continue
        if overlap_x((x0, 0, x1, 1), (u.x0, 0, u.x1, 1)) > 0.1 or label_of(bl[0][2]): continue
        for l in bl: u |= l[0]
        text += " " + unicodedata.normalize("NFC", " ".join(" ".join(l[2] for l in bl).split()))
    return text, [u.x0, u.y0, u.x1, u.y1]


def figures_for(doc, mj):
    """Return figure dicts (without ids) and a QA report for one document."""
    figs, report = [], {"orphan_captions": [], "fallback": [], "dropped_small": 0}
    body_size = dominant_size(doc)
    for pg in mj["children"]:
        pno = int(pg["id"].split("/")[2])
        blocks = pg.get("children") or []
        cands, caps = [], []
        for order, b in enumerate(blocks):
            t = b["block_type"]
            if t.endswith("Group") and t != "ListGroup":
                kids = b.get("children") or []
                body = next((c for c in kids if c["block_type"] in FIG_TYPES | {"Table"}), None)
                cap = next((c for c in kids if c["block_type"] == "Caption"), None)
                if body:
                    cands.append({"order": order, "block": body, "caption": plain(cap["html"]) if cap else None,
                                  "cap_bbox": cap["bbox"] if cap else None})
            elif t in FIG_TYPES | {"Table"}:
                cands.append({"order": order, "block": b, "caption": None})
            elif t == "Caption" or (t == "Text" and label_of(plain(b["html"]))):
                caps.append({"order": order, "bbox": b["bbox"], "text": plain(b["html"]), "used": False})
        page = doc[pno]
        tblocks = [b for b in page.get_text("blocks") if b[6] == 0]
        for k, (x0, y0, x1, y1, txt, *_) in enumerate(tblocks):
            txt = unicodedata.normalize("NFC", " ".join(txt.split()))
            lab = label_of(txt)
            if not lab: continue
            if any(label_of(c["text"]) == lab for c in caps) or any(label_of(c["caption"] or "") == lab for c in cands): continue
            caps.append({"order": None, "bbox": [x0, y0, x1, y1], "text": txt, "used": False})
        lines = text_lines(page)
        for cap in caps:
            cap["text"], cap["bbox"] = extend_caption(cap["text"], cap["bbox"], tblocks)
            cap["text"], cap["bbox"] = refine_caption(cap["text"], cap["bbox"], lines, body_size)
        for c in cands:
            if c["caption"] and c.get("cap_bbox"):
                c["caption"], c["cap_bbox"] = extend_caption(c["caption"], c["cap_bbox"], tblocks)
                c["caption"], c["cap_bbox"] = refine_caption(c["caption"], c["cap_bbox"], lines, body_size)
        # attach orphan captions to uncaptioned figures: nearest by vertical gap, overlapping columns
        for c in cands:
            if c["caption"]: continue
            bb = c["block"]["bbox"]; best = None
            for cap in caps:
                if cap["used"] or overlap_x(bb, cap["bbox"]) < 0.3: continue
                cb = cap["bbox"]
                inside = cb[1] >= bb[1] - 2 and cb[3] <= bb[3] + 2
                gap = 0 if inside else (cb[1] - bb[3] if cb[1] >= bb[3] - 5 else bb[1] - cb[3])
                if -5 <= gap <= 120 and (best is None or gap < best[0]): best = (gap, cap, inside)
            if best:
                gap, cap, inside = best
                cap["used"] = True; c["caption"] = cap["text"]; c["cap_bbox"] = cap["bbox"]
        for c in cands:
            b = c["block"]; bb = c.get("bbox", b["bbox"])
            w, h = bb[2] - bb[0], bb[3] - bb[1]
            if not c["caption"] and (min(w, h) < MIN_SIDE or w * h < MIN_AREA):
                report["dropped_small"] += 1; continue
            if not c["caption"] and b["block_type"] == "Table":  # equations and algorithms Marker calls tables
                report["dropped_uncaptioned_tables"] = report.get("dropped_uncaptioned_tables", 0) + 1; continue
            lab = label_of(c["caption"])
            kind = kind_of_label(lab) if lab else ("table" if b["block_type"] == "Table" else "figure")
            figs.append({"page": pno + 1, "order": c["order"], "kind": kind, "label": lab, "caption": c["caption"],
                         "bbox": bb, "table_text": table_markdown(b["html"]) if b["block_type"] == "Table" and kind == "table" else None,
                         "cap_bbox": c.get("cap_bbox"), "source": "marker"})
        # Marker sometimes boxes only part of a vector figure (say, its axis labels). Grow each captioned
        # figure with the drawings and images between its caption and the nearest paragraph, heading,
        # other caption or other figure, when that region touches Marker's box.
        page_figs = [f for f in figs if f["page"] == pno + 1]
        all_caps = [c2["bbox"] for c2 in caps if label_of(c2["text"])] + [f["cap_bbox"] for f in page_figs if f.get("cap_bbox")]
        for f in page_figs:
            if not f.get("cap_bbox") or f["kind"] != "figure": continue
            others = [cb for cb in all_caps if list(cb) != list(f["cap_bbox"])]
            others += [g["bbox"] for g in page_figs if g is not f]
            region = fallback_region(page, f["cap_bbox"], f["kind"], blocks, others, own=pymupdf.Rect(f["bbox"]))
            if region and pymupdf.Rect(region).intersects(pymupdf.Rect(f["bbox"]) + (-10, -10, 10, 10)):
                b0 = pymupdf.Rect(f["bbox"]); u = b0 | pymupdf.Rect(region)
                if max(b0.x0 - u.x0, b0.y0 - u.y0, u.x1 - b0.x1, u.y1 - b0.y1) > 8:  # more than padding
                    f["bbox"] = [u.x0, u.y0, u.x1, u.y1]
                    report.setdefault("grown", []).append(f"{f['label'] or 'unlabeled'} p{pno + 1}")
        for f in figs:  # crop = figure plus its caption, so the caption edge never cuts the figure
            if f["page"] == pno + 1 and f.get("cap_bbox"):
                u = (pymupdf.Rect(f["bbox"]) | pymupdf.Rect(f["cap_bbox"])) + (-PAD, -PAD, PAD, PAD)
                u &= page.rect; f["bbox"] = [u.x0, u.y0, u.x1, u.y1]
        for cap in caps:
            if cap["used"]: continue
            lab = label_of(cap["text"])
            if not lab: continue
            if any(f["label"] == lab for f in figs): continue
            others = [c2["bbox"] for c2 in caps if c2 is not cap and label_of(c2["text"])] + [f["cap_bbox"] for f in figs if f["page"] == pno + 1 and f.get("cap_bbox")]
            region = fallback_region(page, cap["bbox"], kind_of_label(lab), blocks, others)
            if region:
                figs.append({"page": pno + 1, "order": (cap["order"] if cap["order"] is not None else 999) - 0.5, "kind": kind_of_label(lab), "label": lab,
                             "caption": cap["text"], "bbox": region, "table_text": None,
                             "cap_bbox": cap["bbox"], "source": "fallback"})
                u = (pymupdf.Rect(region) | pymupdf.Rect(cap["bbox"])) + (-PAD, -PAD, PAD, PAD)
                u &= page.rect; figs[-1]["bbox"] = [u.x0, u.y0, u.x1, u.y1]
                report["fallback"].append(f"{lab} p{pno + 1}")
            else:
                report["orphan_captions"].append(f"{lab} p{pno + 1}")
    # expected labels: highest "Figure N" / "Table N" mentioned anywhere in the text
    text = " ".join(p.get_text() for p in doc)
    expect = {}
    for k, pat in (("Figure", r"\bFig(?:ure)?s?\.?\s*(\d+)\b|\bFIGURE\s*(\d+)\b"), ("Table", r"\bTable\s*(\d+)\b|\bTABLE\s*(\d+)\b")):
        nums = [int(a or b) for a, b in re.findall(pat, text) if int(a or b) < 40]
        expect[k] = max(nums) if nums else 0
    got = {f["label"] for f in figs if f["label"]}
    report["missing"] = [f"{k} {i}" for k, n in expect.items() for i in range(1, n + 1) if f"{k} {i}" not in got]
    report["uncaptioned"] = sum(1 for f in figs if not f["label"])
    return figs, report


def page_texts(md, n):
    """Split Marker's paginated Markdown into one string per page."""
    parts = re.split(r"\n*\{(\d+)\}-{48}\n*", md)
    pages = [""] * n
    for i in range(1, len(parts) - 1, 2):
        if int(parts[i]) < n: pages[int(parts[i])] = parts[i + 1]
    return pages


def strip_captions(text, captions):
    paras = re.split(r"\n\s*\n", text)
    keep = []
    for p in paras:
        if re.match(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$", p): continue  # image links
        pt = plain(re.sub(r"[*_#]", "", p))
        if pt and any(c and plain(re.sub(r"[*_#]", "", c))[:60] == pt[:60] for c in captions): continue
        keep.append(p.strip())
    return unicodedata.normalize("NFC", "\n\n".join(k for k in keep if k))
