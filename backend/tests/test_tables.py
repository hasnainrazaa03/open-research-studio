"""Table parsing on layouts found in real journal PDFs (PLOS, Frontiers, MDPI), and the document builder's
caption handling. Lines are given with token positions, as the extractor measures them."""
import shutil

import numpy as np
import pandas as pd

from app.services.execution.runner import collect_outputs, execute, new_job_dir
from app.services.papers.document import build_document
from app.services.papers.reproduction import compare, detect_targets, draft_plan, generate_code, parse_table


def line(label: str, cells: list[str], xs: list[float]) -> tuple[str, list[list[float]]]:
    """A printed table line: the label from x=40 (6 pt per character), each cell centred at its x."""
    pos, x = [], 40.0
    for w in label.split():
        pos.append([x, x + 6 * len(w)])
        x += 6 * len(w) + 3
    for c, cx in zip(cells, xs):
        parts = c.split()
        width = sum(5 * len(p) for p in parts) + 2.5 * (len(parts) - 1)
        left = cx - width / 2
        for p in parts:
            pos.append([left, left + 5 * len(p)])
            left += 5 * len(p) + 2.5
    return " ".join([label] + cells).strip(), pos


def caption(*lines, title="Results", note=""):
    return {"title": title, "note": note, "body_lines": [t for t, _ in lines], "body_pos": [p for _, p in lines],
            "body_page": [3] * len(lines), "body_size": [8.0] * len(lines)}


COLS = [200, 260, 320, 380]


def test_sparse_rows_are_placed_under_their_columns():
    t = parse_table(caption(
        line("", ["(1)", "(2)", "(3)", "(4)"], COLS),
        line("Generosity", ["-1.038***", "-1.072**"], COLS[:2]),
        line("", ["(0.394)", "(0.440)"], COLS[:2]),
        line("Pensions", ["-3.931***", "-3.291***"], COLS[2:]),
        line("", ["(0.829)", "(0.915)"], COLS[2:]),
        line("Observations", ["703", "703", "749", "749"], COLS),
    ))
    assert t["columns"] == ["(1)", "(2)", "(3)", "(4)"] and t["classification"] == "regression"
    gen, pen = t["rows"][0], t["rows"][1]
    assert [c["raw"] for c in pen["values"]] == ["", "", "-3.931***", "-3.291***"]
    assert pen["values"][0]["value"] is None and pen["se"][3]["value"] == 0.915
    assert [c["raw"] for c in gen["se"]] == ["(0.394)", "(0.440)", "", ""]


def test_model_header_wrapped_labels_and_continued_marks():
    t = parse_table(caption(
        line("VARIABLES", ["(1)", "(2)"], COLS[:2]),
        line("Major: Arts, humanities and other", ["-0.009", "-0.030"], COLS[:2]),
        line("social sciences", ["(0.035)", "(0.042)"], COLS[:2]),
        line("Family background", [], []),
        line("Constant", ["7.399***", "7.575***"], COLS[:2]),
        line("", ["(0.139)", "(0.177)"], COLS[:2]),
        line("Grade FE", ["Yes", "No"], COLS[:2]),
        ("(Continued)", None),
        line("Observations", ["686", "645"], COLS[:2]),
    ))
    labels = [r["label"] for r in t["rows"]]
    assert labels == ["Major: Arts, humanities and other social sciences", "Constant", "Grade FE", "Observations"]
    assert t["rows"][0]["se"][1]["raw"] == "(0.042)"
    assert t["rows"][1]["group"] == "Family background"
    assert t["rows"][2]["kind"] == "indicator" and t["columns"] == ["(1)", "(2)"]


def test_coefficient_statistic_p_columns_become_one_model_each():
    xs = [190, 209, 241, 275, 293, 328]
    t = parse_table(caption(
        ("Model I Model II", [[200, 224], [226, 229], [283, 307], [309, 315]]),
        line("Variables", ["Coef.", "(z)", "p", "Coef.", "(z)", "p"], xs),
        line("T2DM", ["0.164", "(0.61)", "0.544", "0.253", "(2.04)", "<0.05"], xs),
        line("Age", ["−0.022", "(−2.46)", "<0.05", "−0.003", "(−3.92)", "<0.01"], xs),
    ))
    assert t["layout"] == "statistics_per_model" and t["classification"] == "regression"
    assert t["columns"] == ["Model I", "Model II"]
    assert [c["value"] for c in t["rows"][0]["values"]] == [0.164, 0.253]
    assert "se" not in t["rows"][0] and t["rows"][1]["printed_alongside"]["p:Model II"] == "<0.01"


def test_statistics_in_columns_and_correlation_matrix():
    xs = [160, 211, 257, 283]
    s = parse_table(caption(
        ("Variable Mean Standard deviation Min Max", [[45, 72], [150, 169], [178, 208], [210, 241], [251, 264],
                                                      [276, 291]]),
        line("Math", ["444.82", "85.59", "200", "600"], xs),
        line("Family SES (ESCS)", ["−0.28", "1.12", "−8.17", "4.21"], xs),
    ))
    assert s["layout"] == "statistics_in_columns" and s["column_stats"] == ["mean", "sd", "min", "max"]
    assert s["columns"][1] == "Standard deviation" and s["classification"] == "descriptive"
    m = parse_table(caption(
        line("Math", ["1", "0.84", "0.41"], COLS[:3]),
        line("Read", ["1", "0.36"], COLS[1:3]),
        line("SES", ["1"], COLS[2:3]),
    ))
    assert m["classification"] == "correlation"
    assert [c["raw"] for c in m["rows"][1]["values"]] == ["", "1", "0.36"]


def test_intervals_bounds_and_thousands():
    t = parse_table(caption(
        line("Full mediation", ["86299.936", "< 0.001", "15.69, 83.05"], [200, 260, 330]),
        line("Partial mediation", ["86,171", "0.168", "−17.369, 52.873"], [200, 260, 330]),
    ))
    full, part = t["rows"]
    assert full["values"][1]["raw"] == "< 0.001" and full["values"][1]["value"] is None
    assert full["values"][2]["ci"] == [15.69, 83.05] and full["values"][2]["value"] is None
    assert part["values"][0]["value"] == 86171.0  # a thousands separator, not an interval


def test_lines_that_cannot_be_lined_up_are_left_out():
    bad = ("Yearly income 0.00009 (4.96) 2.44× 10 −6", None)  # no positions measured
    good = [line(lab, ["0.1", "0.2", "0.3"], COLS[:3]) for lab in ("Age", "Female", "Married")]
    t = parse_table(caption(*good, bad))
    assert all(c["value"] is None for c in t["rows"][3]["values"])
    assert any("could not be lined up" in n for n in t["notes"])


def _doc(pages):
    """A document from extracted pages: lists of (text, size, w) lines."""
    out = []
    for n, lines in enumerate(pages, 1):
        ls = [{"text": t, "size": s, "bold": False, "top": 40 + 12 * i, "x0": 40, **({"w": w} if w else {})}
              for i, (t, s, w) in enumerate(lines)]
        out.append({"number": n, "lines": ls, "text": "\n".join(t for t, _, _ in lines)})
    return build_document({"pages": out, "body_font_size": 10.0, "metadata": {}}, "f1", "paper.pdf")


def test_captions_continued_tables_panels_and_notes():
    body = [("Body text of the paper continues here with words.", 10.0, None)] * 3
    h, h_w = line("", ["(1)", "(2)"], COLS[:2])
    r1, r1_w = line("GPA", ["0.267***", "0.257***"], COLS[:2])
    r2, r2_w = line("GPA", ["0.209***", "0.230***"], COLS[:2])
    o, o_w = line("Observations", ["637", "644"], COLS[:2])
    doc = _doc([
        body + [("TABLE 3 | The robustness checks.", 8.0, None), (h, 8.0, h_w), ("Panel A: Log of starting", 8.0, None),
                ("wage", 8.0, None), (r1, 8.0, r1_w), ("https://doi.org/10.1371/journal.pone.0266981.t003", 8.0, None)]
        + body,
        [("Table 3. Cont.", 8.0, None), (h, 8.0, h_w), ("Panel B: Log of current wage", 8.0, None), (r2, 8.0, r2_w),
         (o, 8.0, o_w), ("*** p<0.01, ** p<0.05", 8.0, None), ("Standard errors in parentheses.", 8.0, None)] + body,
    ])
    caps = [c for c in doc["captions"] if c["kind"] == "table"]
    assert len(caps) == 1 and caps[0]["continued_on"] == [2] and caps[0]["title"] == "The robustness checks."
    assert caps[0]["note"].startswith("*** p<0.01") and "Standard errors" in caps[0]["note"]
    targets = {t["id"]: t for t in detect_targets(doc)}
    a, b = targets["table-3-panel-a"], targets["table-3-panel-b"]
    assert a["label"] == "Table 3, Panel A" and a["title"].endswith("Log of starting wage")
    assert b["page"] == 2 and [r["label"] for r in b["table"]["rows"]] == ["GPA", "Observations"]
    assert [r["label"] for r in a["table"]["rows"]] == ["GPA"]


def test_summary_statistics_table_reproduces_end_to_end(tmp_path):
    rng = np.random.default_rng(3)
    df = pd.DataFrame({"math": rng.normal(450, 85, 400).round(1), "escs": rng.normal(-0.3, 1.1, 400).round(2),
                       "major": rng.choice(["Finance", "Management", "Economics"], 400)})
    data_name = "pisa.csv"
    df.to_csv(tmp_path / data_name, index=False)
    fin = (df.major == "Finance").astype(float)
    printed = [("Mathematics score (math)", df.math), ("Family SES (ESCS)", df.escs), ("Finance", fin)]
    xs = [200, 260, 320, 380]
    lines = [("Variable Mean SD Min Max", [[45, 85], [195, 215], [255, 265], [314, 326], [374, 386]])]
    for label, x in printed:
        lines.append(line(label, [f"{x.mean():.3f}", f"{x.std(ddof=1):.3f}", f"{x.min():.2f}", f"{x.max():.2f}"], xs))
    lines.append(line("Observations", [str(len(df))], xs[:1]))
    lines.insert(3, line("Major", [], []))
    cap = caption(*lines, title="Descriptive statistics")
    cap.update({"id": "table-1", "kind": "table", "label": "Table 1", "page": 3})
    doc = {"file_id": "f1", "file_name": "p.pdf", "captions": [cap], "sentences": []}
    target = detect_targets(doc)[0]
    assert target["table"]["layout"] == "statistics_in_columns" and target["supported"]
    profile = {"columns": [{"name": "math", "kind": "numeric"}, {"name": "escs", "kind": "numeric"},
                           {"name": "major", "kind": "categorical",
                            "categories": {"top_values": [{"value": v} for v in ["Finance", "Management", "Economics"]]}}]}
    wt = {"variables": [{"name": c, "label": c, "role": "other"} for c in ("math", "escs", "major")]}
    plan = draft_plan(target, doc, wt, profile, [], {"file_id": "d1", "name": data_name, "sha256": "x"}, [])
    assert plan["analysis"]["whole_sample"] and not plan["blockers"]
    keys = {c["key"] for c in plan["comparisons"]}
    assert {"stat:mean:math", "stat:sd:escs", "stat:mean:major:Finance", "stat:count:_"} <= keys
    job = new_job_dir("test")
    shutil.copyfile(tmp_path / data_name, job / "inputs" / data_name)
    (job / "code" / "main.py").write_text(generate_code(plan))
    _, res = execute(job, "template")
    out = collect_outputs(job, job / "collected")
    shutil.rmtree(job)
    assert res.exit_code == 0, res.stderr[-2000:]
    cmp = compare(plan, out["result"], "succeeded")
    assert cmp["verdict"] == "matched" and cmp["n_checked"] == 13, [(r["key"], r["status"]) for r in cmp["rows"]]
