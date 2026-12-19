"""Build a static site to check results: per-paper pages (page image | extracted text | figures) and a figure gallery."""
import html
import json
import pathlib
import shutil
import sqlite3
from importlib.resources import files

import pymupdf

PAGE_DPI = 110
e = lambda s: html.escape(str(s) if s is not None else "")

STYLE = """body{font:14px/1.45 -apple-system,BlinkMacSystemFont,sans-serif;margin:1.5rem;color:#222}
a{color:#0a58ca} table{border-collapse:collapse} td,th{border-bottom:1px solid #ddd;padding:.35rem .7rem;text-align:left;vertical-align:top}
td.n{text-align:right} .qa{color:#555;font-size:13px} .bad{color:#b00}
h2{margin-top:2.5rem;border-bottom:1px solid #ddd} h2 small{font-weight:normal;color:#666}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:1rem}
figure{margin:0;border:1px solid #ddd;padding:.5rem;background:#fafafa} figure.fallback{border:2px solid #d80}
figure img{width:100%;max-height:360px;object-fit:contain;background:#fff} figcaption{font-size:12px}
pre{white-space:pre;overflow:auto;font-size:11px;max-height:240px}"""


def qa_notes(q):
    notes = []
    if q.get("missing"): notes.append('<span class="bad"><b>missing:</b> ' + e(", ".join(q["missing"])) + "</span>")
    if q.get("orphan_captions"): notes.append('<span class="bad"><b>caption with no figure:</b> ' + e(", ".join(q["orphan_captions"])) + "</span>")
    if q.get("fallback"): notes.append("<b>found by fallback:</b> " + e(", ".join(q["fallback"])))
    if q.get("grown"): notes.append("<b>box grown to nearby drawings:</b> " + e(", ".join(q["grown"])))
    if q.get("uncaptioned"): notes.append(f"<b>no caption:</b> {q['uncaptioned']}")
    if q.get("dropped_uncaptioned_tables"): notes.append(f"dropped {q['dropped_uncaptioned_tables']} uncaptioned 'tables' (equations, algorithms)")
    if q.get("dropped_small"): notes.append(f"dropped {q['dropped_small']} small uncaptioned images")
    return " · ".join(notes) or "no flags"


def build(root):
    root = pathlib.Path(root)
    site = root / "site"
    db = sqlite3.connect(root / "extract.db")
    qa = json.loads((root / "qa.json").read_text()) if (root / "qa.json").exists() else {}
    site.mkdir(exist_ok=True)
    shutil.rmtree(site / "figures", ignore_errors=True)
    if (root / "figures").exists():
        shutil.copytree(root / "figures", site / "figures", ignore=shutil.ignore_patterns(".*"))
    template = files("paper_extract").joinpath("paper.html").read_text()

    papers = db.execute("""SELECT p.paper_id, p.title, p.pdf_path, r.status, r.extractor, r.page_count, r.error, r.started_at, r.finished_at
        FROM papers p JOIN extraction_runs r USING (paper_id) ORDER BY p.paper_id""").fetchall()
    index_rows, gallery = [], []
    for pid, title, pdf_path, status, extractor, n, err, t0, t1 in papers:
        q = qa.get(pid, {})
        mode = (extractor or "").rsplit("marker-", 1)[-1]
        if status != "ok":
            index_rows.append(f'<tr><td>{e(pid)}</td><td colspan="5" class="bad">failed: {e(err)}</td></tr>')
            continue
        figs = db.execute("SELECT figure_id, page, kind, label, caption, image_path, bbox, table_text FROM figures "
                          "WHERE paper_id=? ORDER BY page, figure_id", (pid,)).fetchall()
        # per-paper page view
        d = site / pid
        (d / "img").mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open(pdf_path) if pathlib.Path(pdf_path).exists() else None
        pages = []
        for page, label, text, ocr in db.execute("SELECT page, label, text, ocr FROM pages WHERE paper_id=? ORDER BY page", (pid,)):
            img = d / "img" / f"p{page}.png"
            if doc and not img.exists():
                doc[page - 1].get_pixmap(dpi=PAGE_DPI).save(img)
            pages.append({"page": page, "label": label, "ocr": ocr, "text": text, "img": f"img/p{page}.png" if img.exists() else None,
                          "figures": [{"id": f[0], "kind": f[2], "label": f[3], "caption": f[4], "img": "../" + f[5], "table_text": f[7]}
                                      for f in figs if f[1] == page]})
        (d / "data.js").write_text("const DATA = " + json.dumps({"id": pid, "title": title, "mode": mode, "pages": pages}) + ";")
        (d / "index.html").write_text(template)
        secs = q.get("seconds") or q.get("marker_seconds")
        index_rows.append(f'<tr><td><a href="{e(pid)}/index.html">{e(pid)}</a><br><small>{e(title)}</small></td>'
                          f'<td class="n">{n}</td><td>{e(mode)}</td><td class="n">{e(secs if secs is not None else "–")}</td>'
                          f'<td class="n"><a href="figures.html#{e(pid)}">{len(figs)}</a></td><td class="qa">{qa_notes(q)}</td></tr>')
        # gallery section
        gallery.append(f'<h2 id="{e(pid)}">{e(pid)} <small>· {len(figs)} figures and tables · '
                       f'<a href="{e(pid)}/index.html">pages</a></small></h2><p class="qa">{qa_notes(q)}</p><div class="grid">')
        for fid, page, kind, label, cap, img, bbox, tt in figs:
            src = "fallback" if fid in q.get("fallback_ids", []) else "marker"
            table = f"<details><summary>table as Markdown</summary><pre>{e(tt)}</pre></details>" if tt else ""
            short = e((cap or "")[:300]) + ("…" if cap and len(cap) > 300 else "")
            gallery.append(f'<figure class="{kind} {src}"><a href="{e(img)}" target="_blank"><img loading="lazy" src="{e(img)}"></a>'
                           f'<figcaption><code>{e(fid)}</code> · {kind} · page {page}{" · fallback" if src == "fallback" else ""}<br>'
                           f'<b>{e(label) or "<i>no label</i>"}</b> {short}<br><small>bbox {e(bbox)}</small>{table}</figcaption></figure>')
        gallery.append("</div>")

    (site / "index.html").write_text(f"""<!DOCTYPE html><meta charset="utf-8"><title>paper-extract results</title><style>{STYLE}</style>
<h1>paper-extract results</h1>
<p>{len(papers)} papers · <a href="figures.html">figure and table gallery →</a></p>
<table><tr><th>Paper</th><th>Pages</th><th>Mode</th><th>Seconds</th><th>Figures</th><th>Checks</th></tr>{''.join(index_rows)}</table>""")
    (site / "figures.html").write_text(f"""<!DOCTYPE html><meta charset="utf-8"><title>Figures and tables</title><style>{STYLE}</style>
<p><a href="index.html">← all papers</a></p><h1>Figures and tables</h1>
<p>Each crop includes its caption. Orange border: found by the fallback (images and drawings near a caption Marker missed).</p>
{''.join(gallery)}""")
    return site
