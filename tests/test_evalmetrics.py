import csv

from backend.cli import compare
from backend.evalmetrics import AUTO_COLS, MANUAL_COLS, auto_metrics
from backend.pipeline import new_state, run_pipeline
from backend.storage import Store
from tests.fakes import FakeLLM, FakeSearcher


def test_auto_metrics_on_a_finished_run(tmp_path):
    s = run_pipeline(new_state("Will AI replace data analysts by 2030?", mode="verified"), FakeLLM(), FakeSearcher(),
                     Store(tmp_path / "t.db"))
    m = auto_metrics(s)
    assert set(AUTO_COLS) <= set(m)
    assert (m["n_claims"], m["n_supported"], m["quote_not_found"], m["insufficient"]) == (4, 2, 1, 1)
    assert m["both_sides_supported"] and m["citations_resolve"] and m["evidence_sufficient"]
    assert m["injection_flags"] > 0 and m["llm_calls"] == 4 and m["mode"] == "verified"


def test_compare_reads_two_runs_on_shared_questions(tmp_path, capsys):
    def write(name, rate, extra_row=False):
        d = tmp_path / name
        d.mkdir()
        with open(d / "scores.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "type", "session_id", *AUTO_COLS, *MANUAL_COLS])
            for qid in (["e1", "e2"] + (["only_here"] if extra_row else [])):
                row = {c: "" for c in AUTO_COLS + MANUAL_COLS}
                row.update(status="done", supported_rate=rate, citations_resolve="True", uncertainty_stated="1")
                w.writerow([qid, "empirical", "x", *[row[c] for c in AUTO_COLS + MANUAL_COLS]])
        return str(d)
    compare(write("A", 0.5, extra_row=True), write("B", 1.0))
    out = capsys.readouterr().out
    assert "2 shared questions" in out
    line = next(l for l in out.splitlines() if l.startswith("supported_rate"))
    assert "0.5" in line and "1.0" in line
    assert "citations_resolve" in out and "status" not in out.split("metric", 1)[1]    # non-numeric skipped


def test_citation_metric_ignores_the_appendix_but_catches_bad_body_citations(tmp_path):
    from backend.report import report_body
    st = Store(tmp_path / "t.db")
    good = run_pipeline(new_state("Will AI replace data analysts by 2030?", mode="verified"), FakeLLM(), FakeSearcher(), st)
    assert "[C3]" in good.report_md and "[C3]" not in report_body(good.report_md)   # appendix lists excluded C3
    assert auto_metrics(good)["citations_resolve"] is True
    bad = run_pipeline(new_state("Will AI replace data analysts by 2030?", mode="verified"),
                       FakeLLM(report="Wrong [C3] and [C99]."), FakeSearcher(), st)
    assert auto_metrics(bad)["citations_resolve"] is False
