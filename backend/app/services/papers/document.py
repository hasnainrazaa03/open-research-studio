"""Turn extracted PDF lines into a navigable, page-linked document structure.

Input is the sandboxed extractor's output (pages -> lines with font size / bold flag).
Output (stored as the ``paper_document`` artifact):
  title, sections, paragraphs, sentences (each with page + section), captions (tables/figures with
  their body lines), and the plain text of each page for the source viewer.
This is plain string processing; no PDF parsing happens in the API process.
"""
from __future__ import annotations

import re
import statistics

KNOWN_SECTIONS = re.compile(
    r"^(\d+(\.\d+)*\.?\s+)?(abstract|introduction|background|literature( review)?|related work|theory|"
    r"hypothes[ei]s|data( and methods?)?|methods?|methodology|materials and methods|empirical strategy|"
    r"research design|study design|sample|measures|variables|analysis|analytic strategy|results|findings|"
    r"discussion|limitations|conclusions?|robustness( checks)?|data (and code )?availability|"
    r"references|bibliography|appendix.*|supplementary.*|acknowledg(e)?ments)\b",
    re.I,
)
NUMBERED_HEADING = re.compile(r"^(\d+(\.\d+)*)\.?\s+[A-Z][^.]{1,90}$")
# "Table 2. Title", "Table 2: Title", "TABLE 2 | Title" (Frontiers), "Table 2 — Title", or "Table 2" alone with the
# title on the next line (Elsevier).
CAPTION = re.compile(r"^(Table|Figure|Fig\.?)\s+([A-Z]?\d+[a-z]?)(?:\s*[.:|\u2014\u2013]\s*(.*)|\s*)$", re.I)
CONTINUED = re.compile(r"^\(?\s*(cont(inued|\.|'d|d\.?)?|continuation)\b", re.I)
# Lines under a table that belong to its notes, not its body (significance legends, what the parentheses hold).
TABLE_NOTE = re.compile(
    r"^(notes?|sources?|abbreviations?)\s*[:.]|^\*+\s*[pP]\s*[<≤]|^[pP]\s*[<≤]\s*0?\.\d|^[*†‡§]+\s?[A-Z][a-z]|"
    r"^(robust |clustered |heteroskedasticity[- ]robust |bootstrap(ped)? )?(standard errors?|t[- ]statistics?|"
    r"z[- ]statistics?)\b.{0,40}\b(in|reported in) (parenthes|brackets)", re.I)
DOI_LINE = re.compile(r"^https?://(dx\.)?doi\.org/\S+$")
# A sentence ends at . ! or ? before a capital letter, or before a number when the stop ends a word ("… 2,000
# respondents. 1,251 remained …"; not "p. 12", "Table 2. 1,500", decimals or abbreviations, see ABBREV).
SENT_SPLIT = re.compile(r"(?<=[.!?])[\"')\]]?\s+(?=[A-Z(\"'])|(?<=[a-z]{3}[.!?])\s+(?=\d)")
ABBREV = re.compile(r"\b(e\.g|i\.e|et al|etc|vs|Fig|Eq|No|cf|approx|resp)\.$", re.I)


def _norm_space(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def split_sentences(text: str) -> list[str]:
    parts = SENT_SPLIT.split(text)
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out and (ABBREV.search(out[-1]) or re.search(r"\b[A-Z]\.$", out[-1])):
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    return out


def _join_lines(lines: list[str]) -> str:
    text = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if text.endswith("-") and ln[:1].islower() and not text.endswith(" -"):
            text = text[:-1] + ln
        elif text:
            text += " " + ln
        else:
            text = ln
    return _norm_space(text)


def build_document(extracted: dict, file_id: str, file_name: str) -> dict:
    pages = extracted.get("pages", [])
    body = extracted.get("body_font_size") or 10.0
    all_sizes = [ln["size"] for p in pages for ln in p["lines"]]
    max_size = max(all_sizes) if all_sizes else body

    # Title: largest text on the first page
    title_lines = []
    if pages:
        for ln in pages[0]["lines"][:15]:
            if ln["size"] >= max_size - 0.5 and ln["size"] > body + 2:
                title_lines.append(ln["text"])
    # A plausible metadata title (several words, not a journal name or a file name) beats the typographic guess,
    # which picks up journal banners ("PLOS ONE") and split ligatures on real papers.
    meta_title = (extracted.get("metadata", {}).get("Title") or "").strip()
    plausible = (len(meta_title.split()) >= 4 and not re.search(r"\.(docx?|tex|pdf)$|^untitled|^microsoft", meta_title, re.I))
    title = (meta_title if plausible else "") or _join_lines(title_lines) or meta_title or file_name

    sections: list[dict] = []
    paragraphs: list[dict] = []
    captions: list[dict] = []
    current_section = {"id": "s0", "title": "Front matter", "number": None, "level": 1, "page_start": 1}
    sections.append(current_section)

    para_lines: list[str] = []
    para_page = 1
    para_size = body
    last_top = None
    gaps = []
    for p in pages:
        tops = [ln["top"] for ln in p["lines"]]
        gaps += [b - a for a, b in zip(tops, tops[1:]) if 0 < b - a < 40]
    typical_gap = statistics.median(gaps) if gaps else 14.0

    open_caption: dict | None = None

    def flush_para() -> None:
        nonlocal para_lines
        if para_lines:
            text = _join_lines(para_lines)
            if len(text) > 1:
                paragraphs.append({"id": f"p{len(paragraphs) + 1}", "section_id": current_section["id"],
                                   "page": para_page, "text": text, "small": para_size < body - 0.6})
        para_lines = []

    def is_heading(ln: dict) -> bool:
        t = ln["text"].strip()
        if len(t) > 95 or len(t) < 3 or CAPTION.match(t):
            return False
        if t.endswith(".") and not NUMBERED_HEADING.match(t):
            return False
        strong = ln["bold"] or ln["size"] >= body + 0.9
        if not strong or ln["size"] < body - 0.6:
            return False
        if ln["size"] > body + 2 and p["number"] == 1 and t in title_lines:
            return False
        return bool(NUMBERED_HEADING.match(t) or KNOWN_SECTIONS.match(t))

    for p in pages:
        last_top = None
        for ln in p["lines"]:
            t = ln["text"].strip()
            if not t:
                continue
            if p["number"] == 1 and t in title_lines:
                continue
            cap = CAPTION.match(t)
            if is_heading(ln):
                flush_para()
                open_caption = None
                m = re.match(r"^(\d+(\.\d+)*)\.?\s+(.*)$", t)
                number = m.group(1) if m else None
                level = number.count(".") + 1 if number else 1
                current_section = {"id": f"s{len(sections)}", "title": t, "number": number, "level": level,
                                   "page_start": p["number"]}
                sections.append(current_section)
                last_top = ln["top"]
                continue
            # A sentence that starts with a label and then refers to it ("Fig 3. The left part in Fig 3 shows…")
            # is body text, not the caption.
            self_ref = bool(cap and re.search(rf"\b(fig\.?|figure|table)\s+{re.escape(cap.group(2))}\b", cap.group(3) or "",
                                              re.I))
            if cap and not self_ref and (ln["bold"] or ln["size"] <= body + 0.5):
                flush_para()
                kind = "figure" if cap.group(1).lower().startswith("fig") else "table"
                open_caption = {
                    "id": f"{kind}-{cap.group(2).lower()}", "kind": kind, "number": cap.group(2),
                    "label": f"{'Figure' if kind == 'figure' else 'Table'} {cap.group(2)}",
                    "title": (cap.group(3) or "").strip(), "page": p["number"], "section_id": current_section["id"],
                    "body_lines": [], "body_pos": [], "body_page": [], "body_size": [], "note": "", "caption_bold": ln["bold"],
                    "caption_size": ln["size"],
                }
                earlier = next((c for c in captions if c["id"] == open_caption["id"]), None)
                if earlier is not None and (CONTINUED.match(open_caption["title"]) or not open_caption["title"]):
                    # "Table 2. Cont." on a later page: one table, so its rows join the first part.
                    open_caption = earlier
                    earlier.setdefault("continued_on", []).append(p["number"])
                    open_caption["_cont"] = True
                    # A note printed under the first part must not swallow the continued rows.
                    earlier["_note_before"] = _join_lines([earlier.get("_note_before", ""), earlier["note"]])
                    earlier["note"] = ""
                    last_top = ln["top"]
                    continue
                if earlier is not None and kind == "figure":
                    open_caption = None  # the same figure's caption printed again (PLOS repeats it): keep the first
                    last_top = ln["top"]
                    continue
                if earlier is not None:
                    open_caption["id"] += f"-{sum(1 for c in captions if c['id'].startswith(open_caption['id']))}"
                captions.append(open_caption)
                last_top = ln["top"]
                continue
            if open_caption is not None:
                same_style = ln["bold"] == open_caption["caption_bold"] and abs(ln["size"] - open_caption[
                    "caption_size"]) < 0.3
                if (same_style and not open_caption["body_lines"] and not open_caption.get("_cont") and len(t) < 140
                        and (t[:1].islower() or not open_caption["title"])):
                    open_caption["title"] = _norm_space(open_caption["title"] + " " + t)
                    last_top = ln["top"]
                    continue
                if open_caption["kind"] == "table" and DOI_LINE.match(t):
                    open_caption = None  # PLOS prints the table's DOI under it: the table ends here
                    last_top = ln["top"]
                    continue
                if open_caption["kind"] == "table" and ln["size"] < body - 0.3:
                    if TABLE_NOTE.match(t) and not open_caption["note"]:
                        open_caption["note"] = t
                    elif open_caption["note"]:
                        open_caption["note"] = _join_lines([open_caption["note"], t])
                    else:
                        open_caption["body_lines"].append(t)
                        open_caption["body_pos"].append(ln.get("w"))
                        open_caption["body_page"].append(p["number"])
                        open_caption["body_size"].append(ln["size"])
                    last_top = ln["top"]
                    continue
                open_caption.pop("_cont", None)
                open_caption = None
            gap = (ln["top"] - last_top) if last_top is not None else 0
            if para_lines and (gap > typical_gap * 1.35 or abs(ln["size"] - para_size) > 0.6):
                flush_para()
            if not para_lines:
                para_page = p["number"]
                para_size = ln["size"]
            para_lines.append(t)
            last_top = ln["top"]
        # paragraphs may continue across pages; only break if the next page starts a new block
    flush_para()

    # Figures whose captions come after the drawing: attach preceding axis-like small lines (ignored).
    for c in captions:
        c.pop("caption_bold", None)
        c.pop("caption_size", None)
        c.pop("_cont", None)
        c["note"] = _join_lines([c.pop("_note_before", ""), c["note"]])
        c["title"] = c["title"] or c["label"]

    # Section page ranges
    for i, s in enumerate(sections):
        nxt = sections[i + 1]["page_start"] if i + 1 < len(sections) else (pages[-1]["number"] if pages else 1)
        s["page_end"] = max(s["page_start"], nxt)

    sec_title = {s["id"]: s["title"] for s in sections}
    sentences = []
    for para in paragraphs:
        if para.get("small"):
            continue
        for s in split_sentences(para["text"]):
            sentences.append({"id": f"t{len(sentences) + 1}", "page": para["page"], "section_id": para["section_id"],
                              "section": sec_title.get(para["section_id"], ""), "para_id": para["id"], "text": s})
    # drop empty front-matter section if nothing in it
    used = {p["section_id"] for p in paragraphs} | {c["section_id"] for c in captions}
    sections = [s for s in sections if s["id"] in used or s["id"] != "s0"]

    return {
        "file_id": file_id, "file_name": file_name, "title": title,
        "metadata": extracted.get("metadata", {}), "n_pages": extracted.get("n_pages", len(pages)),
        "truncated": extracted.get("truncated", False),
        "sections": sections, "paragraphs": paragraphs, "sentences": sentences, "captions": captions,
        "pages": [{"number": p["number"], "text": p["text"]} for p in pages],
    }


def normalize_for_match(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace("ﬁ", "fi").replace("ﬂ", "fl")
    s = re.sub(r"-\s*\n\s*", "", s)
    return re.sub(r"[^a-z0-9%.$]+", " ", s.lower()).strip()


def find_quote(document: dict, quote: str, page_hint: int | None = None) -> dict | None:
    """Verify that a quote occurs in the document text. Returns the matching sentence/page or None."""
    q = normalize_for_match(quote)
    if len(q) < 12:
        return None
    pages = document.get("pages", [])
    order = sorted(pages, key=lambda p: 0 if p["number"] == page_hint else 1)
    for p in order:
        if q in normalize_for_match(p["text"]):
            sent = next((s for s in document.get("sentences", []) if q[:60] in normalize_for_match(s["text"])), None)
            return {"page": p["number"], "section": sent["section"] if sent else "",
                    "sentence_id": sent["id"] if sent else None}
    # quotes spanning a page break: check paragraphs
    for para in document.get("paragraphs", []):
        if q in normalize_for_match(para["text"]):
            return {"page": para["page"], "section": "", "sentence_id": None}
    return None


def section_text(document: dict, section_id: str, max_chars: int = 6000) -> str:
    text = " ".join(p["text"] for p in document["paragraphs"] if p["section_id"] == section_id)
    return text[:max_chars]


def source_for_sentence(document: dict, sent: dict) -> dict:
    return {"kind": "paper", "file_id": document["file_id"], "file_name": document["file_name"],
            "page": sent["page"], "section": sent["section"], "quote": sent["text"]}
