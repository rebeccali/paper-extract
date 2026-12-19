"""paper-extract: local text and figure extraction for academic PDFs."""
import argparse
import functools
import http.server
import os
import pathlib
import sqlite3


def main(argv=None):
    ap = argparse.ArgumentParser(prog="paper-extract", description=__doc__)
    ap.add_argument("--root", default=os.environ.get("PAPER_EXTRACT_ROOT", "extracted"),
                    help="output folder (default: ./extracted, or $PAPER_EXTRACT_ROOT)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="extract text and figures from PDFs (files or folders)")
    r.add_argument("pdfs", nargs="+")
    r.add_argument("--mode", choices=["balanced", "fast"], default=os.environ.get("PAPER_EXTRACT_MODE", "balanced"),
                   help="balanced (default): most accurate, ~1.5-2 min per paper. "
                        "fast: Marker's small models only, ~5 s per paper. Also set by $PAPER_EXTRACT_MODE")
    r.add_argument("--force", action="store_true", help="re-run Marker even if the paper is up to date")

    sub.add_parser("figures", help="redo page text and figures from saved Marker output (no models, seconds)")
    sub.add_parser("status", help="list papers and their extraction runs")
    sub.add_parser("check", help="check the database and figure files for consistency")
    v = sub.add_parser("view", help="build the review site (and serve it with --serve)")
    v.add_argument("--serve", type=int, nargs="?", const=8765, metavar="PORT",
                   help="serve the site on 127.0.0.1 (default port 8765)")

    a = ap.parse_args(argv)
    root = pathlib.Path(a.root).expanduser()

    if a.cmd == "run":
        from .pipeline import run
        run(a.pdfs, root, a.mode, a.force)
    elif a.cmd == "figures":
        from .pipeline import redo_figures
        redo_figures(root)
    elif a.cmd == "status":
        from .pipeline import open_db
        db = open_db(root)
        for row in db.execute("""SELECT p.paper_id, r.status, r.extractor, r.page_count,
                (SELECT count(*) FROM figures f WHERE f.paper_id = p.paper_id), r.finished_at, r.error
                FROM papers p LEFT JOIN extraction_runs r USING (paper_id) ORDER BY p.paper_id"""):
            pid, status, ex, n, nf, fin, err = row
            print(f"{pid:40} {status or 'pending':8} {ex or '':30} {n or '':>4} pages {nf:>3} figures {fin or ''} {err or ''}")
    elif a.cmd == "check":
        from .pipeline import check
        problems = check(root)
        print("\n".join(problems) if problems else "ok")
        raise SystemExit(1 if problems else 0)
    elif a.cmd == "view":
        if not (root / "extract.db").exists():
            raise SystemExit(f"no results in {root}; run `paper-extract run` first")
        from .viewer import build
        site = build(root)
        print(f"site written to {site}/index.html")
        if a.serve:
            handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
            print(f"serving on http://127.0.0.1:{a.serve}/ (Ctrl-C to stop)")
            http.server.ThreadingHTTPServer(("127.0.0.1", a.serve), handler).serve_forever()


if __name__ == "__main__":
    main()
