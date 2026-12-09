"""Extract page text and line typography from a PDF. Runs inside the sandbox.

Output: outputs/result.json with pages -> lines (text, font size, bold) and document metadata.
Heading/section detection happens later in the API process on this plain-text output.

Real journal PDFs need more than plain line extraction (each fix below was found on real open-access papers):
- word gaps scale with font size (a fixed tolerance glued words together: "Inthissection,we…");
- ligature glyphs (ﬀ, ﬁ …) set in another font sit a few points off their line and were split off;
- two-column pages were read across both columns line by line; columns are now detected from the gutter
  and read left then right, within bands separated by full-width lines (titles, wide tables);
- running headers and footers repeated on most pages are removed;
- significance stars set in a symbol font often extract as U+FFFD; after a number they become "*".
"""
from __future__ import annotations

import re
import statistics
import sys
from collections import Counter

sys.path.insert(0, "code")

from _common import environment, fail, read_args, write_json  # noqa: E402

KW = {"return_chars": True, "strip": True, "x_tolerance_ratio": 0.15}
LIGATURES = set("ﬀﬁﬂﬃﬄﬅﬆ")
STARS_AFTER_NUMBER = re.compile("(\\d|\\))(\ufffd+)")  # U+FFFD: unmapped symbol-font glyph
HIDDEN_MARKS = re.compile(r"\ba1{8,}\b\s*")  # invisible checkbox labels in some journal PDFs (e.g. "a1111111111")
NUMERIC = re.compile(r"^[(\[]?[-−–]?\$?\d[\d,]*[.·]?\d*%?[)\]]?\**$")


def _token_positions(chars: list[dict], text: str) -> list[list[float]] | None:
    """[x0, x1] of each whitespace-separated token of a line. Lets the table parser put a value in the column it
    is printed under (a sparse row's cells are not simply its first columns) and name columns from header rows."""
    toks = text.split()
    if not toks:
        return None
    groups: list[list[float]] = []
    prev = None
    for c in sorted((c for c in chars if c.get("text", "").strip() and c.get("text") != "\ufffd"), key=lambda c: c["x0"]):
        gap_limit = 0.15 * max(c.get("size", 10), 1)
        if prev is None or c["x0"] - prev["x1"] > gap_limit:
            groups.append([c["x0"], c["x1"]])
        else:
            groups[-1][1] = max(groups[-1][1], c["x1"])
        prev = c
    if len(groups) != len(toks):
        return None
    return [[round(a, 1), round(b, 1)] for a, b in groups]


def _snap_ligatures(page) -> None:
    """Move ligature glyphs onto the line of the letters next to them."""
    chars = page.chars
    for c in chars:
        if c.get("text") not in LIGATURES:
            continue
        near = [d for d in chars if d is not c and d.get("text") not in LIGATURES
                and (abs(d["x1"] - c["x0"]) < 2.5 or abs(d["x0"] - c["x1"]) < 2.5)
                and abs(d["top"] - c["top"]) < 0.6 * max(c.get("size", 10), 1)]
        if near:
            ref = near[0]
            for k in ("top", "bottom", "y0", "y1"):
                if k in ref:
                    c[k] = ref[k]


def _gutter(page, words: list[dict]) -> float | None:
    """x of the gap between two text columns, or None for a single-column page."""
    if len(words) < 60:
        return None
    w = page.width
    best, best_n = None, None
    for x in range(int(0.38 * w), int(0.62 * w), 2):
        n = sum(1 for wd in words if wd["x0"] < x < wd["x1"])
        if best_n is None or n < best_n or (n == best_n and abs(x - w / 2) < abs(best - w / 2)):
            best, best_n = x, n
    left = sum(1 for wd in words if wd["x1"] <= best)
    right = sum(1 for wd in words if wd["x0"] >= best)
    if best_n > max(3, 0.03 * len(words)) or left < 0.2 * len(words) or right < 0.2 * len(words):
        return None
    # Real columns: many rows have prose on both sides of the gutter, separated by a gap much wider than a word
    # space, and nothing crossing it. A wide table also has a vertical gap between two of its columns, but its
    # rows have numbers on one side; a full-width prose line has ordinary word spaces at that x.
    by_row: dict[int, list[dict]] = {}
    for wd in words:
        by_row.setdefault(round(wd["top"] / 3), []).append(wd)
    both = 0
    for row in by_row.values():
        if any(wd["x0"] < best < wd["x1"] for wd in row):
            continue
        left = [wd for wd in row if wd["x1"] <= best]
        right = [wd for wd in row if wd["x0"] >= best]
        wordy = lambda ws: sum(1 for wd in ws if re.search(r"[A-Za-z]{3,}", wd["text"])) >= 2  # noqa: E731
        if not (wordy(left) and wordy(right)):
            continue
        size = statistics.median(wd["bottom"] - wd["top"] for wd in row) or 8
        if min(wd["x0"] for wd in right) - max(wd["x1"] for wd in left) >= 0.9 * size:
            both += 1
    return float(best) if both >= 8 else None


def _spans_gutter(ln: dict, gx: float) -> bool:
    """A full-width line flows across the gutter; a merged pair of column lines has a gap there."""
    xs = sorted((c["x0"], c["x1"]) for c in ln.get("chars", []) if c.get("text", "").strip())
    left = [x1 for x0, x1 in xs if x1 <= gx + 1]
    right = [x0 for x0, x1 in xs if x0 >= gx - 1]
    crossing = any(x0 < gx < x1 for x0, x1 in xs)
    if crossing:
        return True
    if not left or not right:
        return False
    return min(right) - max(left) < 0.9 * statistics.median([x1 - x0 for x0, x1 in xs] or [5]) * 2


def _page_lines(page) -> list[dict]:
    _snap_ligatures(page)
    lines = page.extract_text_lines(**KW)
    try:
        gx = _gutter(page, page.extract_words(x_tolerance_ratio=0.15))
    except Exception:  # noqa: BLE001
        gx = None
    if gx is None:
        return lines
    full = [ln for ln in lines if ln["x0"] < gx - 4 and ln["x1"] > gx + 4 and _spans_gutter(ln, gx)]
    bands = [(ln["top"] - 1, ln["bottom"] + 1) for ln in full]

    def in_full(ln: dict) -> bool:
        return any(a <= (ln["top"] + ln["bottom"]) / 2 <= b for a, b in bands)

    h = page.height
    left = [ln for ln in page.crop((0, 0, gx, h), strict=False).extract_text_lines(**KW) if not in_full(ln)]
    right = [ln for ln in page.crop((gx, 0, page.width, h), strict=False).extract_text_lines(**KW) if not in_full(ln)]
    # Reading order: bands of column text between full-width lines; in each band, left column then right.
    out: list[dict] = []
    seps = sorted(full, key=lambda ln: ln["top"])
    prev = -1.0
    for sep in seps + [None]:
        stop = sep["top"] if sep else float("inf")
        out += [ln for ln in left if prev <= ln["top"] < stop]
        out += [ln for ln in right if prev <= ln["top"] < stop]
        if sep:
            out.append(sep)
            prev = sep["top"]
    return out


def _norm_header(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", text.strip().lower()))[:120]


def main() -> None:
    import pdfplumber

    args = read_args()
    path = args.get("path")
    max_pages = int(args.get("max_pages", 80))
    try:
        pdf = pdfplumber.open(path)
    except Exception as exc:  # noqa: BLE001 - report any parser failure to the user
        print(f"open failed: {type(exc).__name__}: {exc}", file=sys.stderr)  # details for the log, not the user
        fail("The PDF could not be opened.",
             "The file may be damaged or password-protected. Try re-exporting it as a PDF.", "pdf_error")
        return
    with pdf:
        n_pages = len(pdf.pages)
        meta = {k: str(v)[:300] for k, v in (pdf.metadata or {}).items()
                if k in {"Title", "Author", "Subject", "Keywords", "Creator", "Producer", "CreationDate"}}
        raw_pages = []
        for idx, page in enumerate(pdf.pages[:max_pages]):
            try:
                lines = _page_lines(page)
            except Exception:  # noqa: BLE001
                lines = []
            out = []
            for ln in lines:
                chars = [c for c in ln.get("chars", []) if c.get("text", "").strip()]
                if not chars:
                    continue
                size = statistics.median(c.get("size", 0) for c in chars)
                bold_share = sum(1 for c in chars if "bold" in str(c.get("fontname", "")).lower()) / len(chars)
                text = STARS_AFTER_NUMBER.sub(lambda m: m.group(1) + "*" * len(m.group(2)), ln["text"])
                text = HIDDEN_MARKS.sub("", text.replace("\ufffd", "")).strip()
                if not text:
                    continue
                pos = _token_positions(chars, text) if len(text) < 400 else None
                out.append({"text": text[:2000], "size": round(size, 2), "bold": bold_share > 0.6, **({"w": pos} if pos else {}),
                            "top": round(ln.get("top", 0), 1), "x0": round(ln.get("x0", 0), 1),
                            "edge": ln.get("top", 0) < 0.08 * page.height or ln.get("bottom", 0) > 0.93 * page.height})
            raw_pages.append(out)

        # Running headers/footers: the same text near the top or bottom of most pages.
        counts = Counter(_norm_header(ln["text"]) for lines in raw_pages for ln in lines if ln["edge"])
        repeated = {t for t, c in counts.items() if len(raw_pages) >= 3 and c >= max(3, 0.4 * len(raw_pages))}
        pages, sizes = [], []
        for idx, lines in enumerate(raw_pages):
            # A repeated header is also dropped when it is the first or last line of a page that is not at the
            # usual height (landscape table pages put it lower).
            n_lines = len(lines)
            kept = [ln for i, ln in enumerate(lines) if not ((ln["edge"] or i < 2 or i >= n_lines - 2)
                                                            and _norm_header(ln["text"]) in repeated)]
            for ln in kept:
                ln.pop("edge", None)
                sizes.append(ln["size"])
            pages.append({"number": idx + 1, "lines": kept, "text": "\n".join(item["text"] for item in kept)})
        # Positions matter only for table text: keep them on lines smaller than the body text (tables, headers)
        # and on lines made largely of numbers; drop them from ordinary prose to keep the output small.
        body = statistics.median(sizes) if sizes else None
        for page in pages:
            for ln in page["lines"]:
                if "w" in ln and body and ln["size"] >= body - 0.3:
                    toks = ln["text"].split()
                    n_num = sum(1 for t in toks if NUMERIC.match(t))
                    if n_num < 2 and not (n_num and n_num >= 0.2 * len(toks)):
                        del ln["w"]
        total_chars = sum(len(p["text"]) for p in pages)
        if total_chars < 200:
            fail("Almost no text could be extracted from this PDF.",
                 "It may be a scanned image. OCR is not supported in this version; upload a text-based PDF.",
                 "pdf_no_text")
        write_json("result.json", {
            "n_pages": n_pages, "n_pages_extracted": len(pages), "truncated": n_pages > max_pages,
            "metadata": meta, "body_font_size": body,
            "removed_running_lines": len(repeated), "pages": pages, "environment": environment(),
        })


if __name__ == "__main__":
    main()
