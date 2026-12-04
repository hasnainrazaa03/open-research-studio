"""Extract page text and line typography from a PDF. Runs inside the sandbox.

Output: outputs/result.json with pages -> lines (text, font size, bold) and document metadata.
Heading/section detection happens later in the API process on this plain-text output.
"""
from __future__ import annotations

import statistics
import sys

sys.path.insert(0, "code")

from _common import environment, fail, read_args, write_json  # noqa: E402


def main() -> None:
    import pdfplumber

    args = read_args()
    path = args.get("path")
    max_pages = int(args.get("max_pages", 80))
    try:
        pdf = pdfplumber.open(path)
    except Exception as exc:  # noqa: BLE001 - report any parser failure to the user
        fail(f"The PDF could not be opened ({type(exc).__name__}).",
             "The file may be damaged or password-protected. Try re-exporting it as a PDF.", "pdf_error")
        return
    with pdf:
        n_pages = len(pdf.pages)
        meta = {k: str(v)[:300] for k, v in (pdf.metadata or {}).items()
                if k in {"Title", "Author", "Subject", "Keywords", "Creator", "Producer", "CreationDate"}}
        pages = []
        sizes = []
        for idx, page in enumerate(pdf.pages[:max_pages]):
            lines_out = []
            try:
                lines = page.extract_text_lines(return_chars=True, strip=True)
            except Exception:  # noqa: BLE001
                lines = []
            for ln in lines:
                chars = [c for c in ln.get("chars", []) if c.get("text", "").strip()]
                if not chars:
                    continue
                size = statistics.median(c.get("size", 0) for c in chars)
                bold_share = sum(1 for c in chars if "bold" in str(c.get("fontname", "")).lower()) / len(chars)
                sizes.append(size)
                lines_out.append({"text": ln["text"][:2000], "size": round(size, 2), "bold": bold_share > 0.6,
                                  "top": round(ln.get("top", 0), 1), "x0": round(ln.get("x0", 0), 1)})
            pages.append({"number": idx + 1, "lines": lines_out,
                          "text": "\n".join(item["text"] for item in lines_out)})
        total_chars = sum(len(p["text"]) for p in pages)
        if total_chars < 200:
            fail("Almost no text could be extracted from this PDF.",
                 "It may be a scanned image. OCR is not supported in this version; upload a text-based PDF.",
                 "pdf_no_text")
        write_json("result.json", {
            "n_pages": n_pages, "n_pages_extracted": len(pages), "truncated": n_pages > max_pages,
            "metadata": meta, "body_font_size": statistics.median(sizes) if sizes else None,
            "pages": pages, "environment": environment(),
        })


if __name__ == "__main__":
    main()
