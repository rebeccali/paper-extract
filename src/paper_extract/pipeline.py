"""Extract page text and figures from PDFs into a SQLite database and a folder of PNGs.

Output root layout:
  extract.db                    papers, extraction_runs, pages, figures
  marker/<paper_id>.md|.json    raw Marker output, kept so figures can be redone without Marker
  figures/<paper_id>/<figure_id>.png
  qa.json                       per-paper figure checks
"""
import datetime
import hashlib
import json
import pathlib
import re
import shutil
import sqlite3
import tempfile
import time
import unicodedata

import pymupdf

from . import __version__
from .figures import DPI, figures_for, page_texts, strip_captions

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS papers (paper_id TEXT PRIMARY KEY, citekey TEXT, title TEXT, authors TEXT, year INTEGER,
  doi TEXT, pdf_path TEXT, pdf_sha256 TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS extraction_runs (paper_id TEXT PRIMARY KEY REFERENCES papers ON DELETE CASCADE,
  pdf_sha256 TEXT, extractor TEXT, extractor_version TEXT, status TEXT, error TEXT, page_count INTEGER,
  started_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS pages (paper_id TEXT REFERENCES papers ON DELETE CASCADE, page INTEGER, label TEXT,
  text TEXT, ocr INTEGER, PRIMARY KEY (paper_id, page));
CREATE TABLE IF NOT EXISTS figures (figure_id TEXT PRIMARY KEY, paper_id TEXT REFERENCES papers ON DELETE CASCADE,
  page INTEGER, kind TEXT, label TEXT, caption TEXT, image_path TEXT, bbox TEXT, table_text TEXT);
PRAGMA user_version = 1;
"""


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def extractor_name(mode):
    return f"paper-extract/marker-{mode}"


def open_db(root):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "extract.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


def find_pdfs(paths):
    out = []
    for p in map(pathlib.Path, paths):
        if p.is_dir():
            out += sorted(q for q in p.rglob("*") if q.suffix.lower() == ".pdf")
        elif p.suffix.lower() == ".pdf" and p.exists():
            out.append(p)
        else:
            print(f"skipping {p}: not a PDF or folder")
    return [p.resolve() for p in out]


def register(db, pdf):
    """Add or refresh a papers row; returns (paper_id, sha256). The id is the file name, made safe."""
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", pdf.stem).strip("-")[:60] or "paper"
    row = db.execute("SELECT paper_id FROM papers WHERE pdf_path=?", (str(pdf),)).fetchone()
    pid = row[0] if row else base
    if not row and db.execute("SELECT 1 FROM papers WHERE paper_id=?", (pid,)).fetchone():
        pid = f"{base}-{sha[:6]}"  # same file name in another folder
    meta = pymupdf.open(pdf).metadata or {}
    with db:
        db.execute("INSERT INTO papers (paper_id, title, authors, pdf_path, pdf_sha256, updated_at) VALUES (?,?,?,?,?,?) "
                   "ON CONFLICT(paper_id) DO UPDATE SET pdf_path=excluded.pdf_path, pdf_sha256=excluded.pdf_sha256, "
                   "updated_at=excluded.updated_at",
                   (pid, meta.get("title") or pdf.stem, json.dumps([a.strip() for a in (meta.get("author") or "").split(",") if a.strip()]),
                    str(pdf), sha, now()))
    return pid, sha


def todo(db, mode, force=False, only=None):
    """Papers with no run, a changed PDF, another mode or version, or a failed run."""
    rows = db.execute("""SELECT p.paper_id, p.pdf_path, p.pdf_sha256 FROM papers p LEFT JOIN extraction_runs r USING (paper_id)
        WHERE ? OR r.paper_id IS NULL OR r.pdf_sha256 != p.pdf_sha256 OR r.extractor != ? OR r.extractor_version != ?
        OR r.status = 'failed' ORDER BY p.paper_id""", (force, extractor_name(mode), __version__)).fetchall()
    return [r for r in rows if only is None or r[0] in only]


def cached_marker(root, pid, sha, mode):
    """Marker output from an earlier run of the same PDF in the same mode, if any."""
    d = root / "marker"
    try:
        meta = json.loads((d / f"{pid}.meta.json").read_text())
        if meta["pdf_sha256"] == sha and meta["mode"] == mode:
            return (d / f"{pid}.md").read_text(), json.loads((d / f"{pid}.json").read_text()), meta
    except (OSError, KeyError, ValueError):
        pass
    return None


def save_marker(root, pid, sha, mode, md, mj, seconds):
    from .marker_run import marker_version
    d = root / "marker"
    d.mkdir(exist_ok=True)
    (d / f"{pid}.md").write_text(md)
    (d / f"{pid}.json").write_text(json.dumps(mj))
    meta = {"pdf_sha256": sha, "mode": mode, "marker_version": marker_version(), "seconds": round(seconds, 1)}
    (d / f"{pid}.meta.json").write_text(json.dumps(meta))
    return meta


def write_paper(db, root, pid, pdf_path, sha, mode, md, mj, started):
    """Crop figures and write pages + figures for one paper in one transaction. Returns the QA report."""
    doc = pymupdf.open(pdf_path)
    figs, report = figures_for(doc, mj)
    figs.sort(key=lambda f: (f["page"], f["order"]))
    (root / "figures").mkdir(exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(dir=root / "figures", prefix=f".{pid}-"))
    rows, count = [], {}
    try:
        for f in figs:
            count[f["page"]] = count.get(f["page"], 0) + 1
            fid = f"{pid}-p{f['page']}-{count[f['page']]}"
            if f["source"] == "fallback":
                report.setdefault("fallback_ids", []).append(fid)
            page = doc[f["page"] - 1]
            page.get_pixmap(dpi=DPI, clip=pymupdf.Rect(f["bbox"]) & page.rect).save(tmp / f"{fid}.png")
            rows.append((fid, pid, f["page"], f["kind"], f["label"], f["caption"], f"figures/{pid}/{fid}.png",
                         json.dumps([round(x, 1) for x in f["bbox"]]), f["table_text"]))
        texts = page_texts(md, doc.page_count)
        caps = [f["caption"] for f in figs]
        prows = [(pid, i + 1, doc[i].get_label() or None, strip_captions(texts[i], caps),
                  0 if doc[i].get_text().strip() else 1) for i in range(doc.page_count)]
        with db:  # one short transaction per paper
            db.execute("DELETE FROM pages WHERE paper_id=?", (pid,))
            db.execute("DELETE FROM figures WHERE paper_id=?", (pid,))
            db.executemany("INSERT INTO pages VALUES (?,?,?,?,?)", prows)
            db.executemany("INSERT INTO figures VALUES (?,?,?,?,?,?,?,?,?)", rows)
            db.execute("INSERT OR REPLACE INTO extraction_runs VALUES (?,?,?,?,?,?,?,?,?)",
                       (pid, sha, extractor_name(mode), __version__, "ok", None, doc.page_count, started, now()))
        final = root / "figures" / pid
        shutil.rmtree(final, ignore_errors=True)
        tmp.rename(final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"pages": doc.page_count, "figures": len(figs), **report}


def record_failure(db, pid, sha, mode, started, err):
    with db:
        db.execute("INSERT INTO extraction_runs (paper_id, pdf_sha256, extractor, extractor_version, status, error, started_at, finished_at) "
                   "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET status='failed', error=excluded.error, "
                   "extractor=excluded.extractor, finished_at=excluded.finished_at",
                   (pid, sha, extractor_name(mode), __version__, "failed", f"{type(err).__name__}: {err}"[:300], started, now()))


def save_qa(root, qa):
    f = root / "qa.json"
    old = json.loads(f.read_text()) if f.exists() else {}
    f.write_text(json.dumps({**old, **qa}, indent=1))


def run(paths, root, mode, force=False):
    """Register PDFs, then extract every paper that needs it. Marker models load only if a paper needs Marker."""
    db = open_db(root)
    ids = {register(db, pdf)[0] for pdf in find_pdfs(paths)}
    work = todo(db, mode, force, only=ids)
    if not work:
        print(f"nothing to do: {len(ids)} paper(s) already extracted in {mode} mode")
        return
    runner, qa = None, {}
    for pid, pdf_path, sha in work:
        started, t0 = now(), time.time()
        try:
            cached = None if force else cached_marker(root, pid, sha, mode)
            if cached:
                md, mj, meta = cached
            else:
                if runner is None:
                    from .marker_run import MarkerRunner
                    print(f"loading Marker ({mode} mode)...", flush=True)
                    runner = MarkerRunner(mode)
                md, mj = runner(pdf_path)
                meta = save_marker(root, pid, sha, mode, md, mj, time.time() - t0)
            qa[pid] = {**write_paper(db, root, pid, pdf_path, sha, mode, md, mj, started),
                       "mode": mode, "marker_seconds": meta.get("seconds"), "seconds": round(time.time() - t0, 1)}
            print(f"{pid}: {qa[pid]['pages']} pages, {qa[pid]['figures']} figures/tables, "
                  f"{qa[pid]['seconds']} s" + (f"; missing {', '.join(qa[pid]['missing'])}" if qa[pid]["missing"] else ""), flush=True)
        except Exception as e:  # one bad PDF never stops the run
            record_failure(db, pid, sha, mode, started, e)
            print(f"{pid}: FAILED {type(e).__name__}: {e}", flush=True)
    save_qa(root, qa)


def redo_figures(root):
    """Recompute pages and figures from saved Marker output, without loading any model."""
    db = open_db(root)
    qa = {}
    for pid, pdf_path, sha, extractor in db.execute(
            "SELECT p.paper_id, p.pdf_path, p.pdf_sha256, r.extractor FROM papers p JOIN extraction_runs r USING (paper_id) "
            "ORDER BY p.paper_id").fetchall():
        mode = (extractor or "").rsplit("marker-", 1)[-1]
        cached = cached_marker(root, pid, sha, mode)
        if not cached:
            print(f"{pid}: no saved Marker output for this PDF; run `paper-extract run` on it")
            continue
        md, mj, meta = cached
        try:
            qa[pid] = {**write_paper(db, root, pid, pdf_path, sha, mode, md, mj, now()),
                       "mode": mode, "marker_seconds": meta.get("seconds")}
            print(f"{pid}: {qa[pid]['figures']} figures/tables")
        except Exception as e:
            record_failure(db, pid, sha, mode, now(), e)
            print(f"{pid}: FAILED {type(e).__name__}: {e}")
    save_qa(root, qa)


def check(root):
    """Consistency checks on the database and figure files; returns a list of problems."""
    db = open_db(root)
    problems = []
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        problems.append("user_version is not 1")
    problems += [f"foreign key: {r}" for r in db.execute("PRAGMA foreign_key_check")]
    for fid, img, bbox in db.execute("SELECT figure_id, image_path, bbox FROM figures"):
        if not (root / img).exists():
            problems.append(f"{fid}: missing image {img}")
        if len(json.loads(bbox)) != 4:
            problems.append(f"{fid}: bad bbox {bbox}")
    for pid, n in db.execute("SELECT paper_id, page_count FROM extraction_runs WHERE status='ok'"):
        got = db.execute("SELECT count(*) FROM pages WHERE paper_id=?", (pid,)).fetchone()[0]
        if got != n:
            problems.append(f"{pid}: {got} page rows for {n} pages")
    for pid, page, text in db.execute("SELECT paper_id, page, text FROM pages"):
        if text != unicodedata.normalize("NFC", text):
            problems.append(f"{pid} p{page}: text not NFC")
    return problems
