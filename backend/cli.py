"""CLI (run from the project root):
  python -m backend.cli ask "question" [--mode verified|debate]
  python -m backend.cli resume <id> [--extra-calls N] [--extra-searches N]
  python -m backend.cli show <id> | list | usage
  python -m backend.cli eval [--limit N] [--only e1,p2,thin_evidence] [--mode verified|debate]
  python -m backend.cli compare <runA_dir> <runB_dir>
"""
import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

from backend.config import ROOT
from backend.evalmetrics import AUTO_COLS, MANUAL_COLS, auto_metrics
from backend.pipeline import MODES, debate_from_verified, resume, run_pipeline


def _save_report(state) -> str:
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    path = out / f"{state.session_id}.md"
    if state.report_md:
        path.write_text(state.report_md, encoding="utf-8")
    return str(path)


def _summary(state) -> None:
    b = state.budget
    print(f"[{state.session_id}] mode={state.mode} status={state.status.value} steps={state.completed_steps} "
          f"llm={b.llm_calls_used}/{b.max_llm_calls} searches={b.searches_used}/{b.max_searches}")
    for e in state.errors[-2:]:
        print("  !", e)
    for n in state.notes[-3:]:
        print("  ·", n)


def _read_scores(path: Path) -> list[dict]:
    p = path / "scores.csv" if path.is_dir() else path
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def _num(v: str):
    return {"True": 1.0, "False": 0.0}.get(v) if v in ("True", "False") else (float(v) if v.replace(".", "", 1).isdigit() else None)


def compare(a: str, b: str) -> None:
    ra, rb = _read_scores(Path(a)), _read_scores(Path(b))
    ids = {r["id"] for r in ra} & {r["id"] for r in rb}
    ra, rb = [r for r in ra if r["id"] in ids], [r for r in rb if r["id"] in ids]
    print(f"Comparing on {len(ids)} shared questions (A={a}, B={b})")
    print(f"{'metric':<24}{'A':>10}{'B':>10}")
    for col in AUTO_COLS + MANUAL_COLS:
        vals = []
        for rows in (ra, rb):
            nums = [x for x in (_num(r.get(col, "")) for r in rows) if x is not None]
            vals.append(sum(nums) / len(nums) if nums else None)
        if any(v is not None for v in vals):
            print(f"{col:<24}" + "".join(f"{'-' if v is None else round(v, 3):>10}" for v in vals))


def _write_eval_header(path: Path) -> None:
    with open(path / "scores.csv", "w", newline="") as f:
        csv.writer(f).writerow(["id", "type", "session_id", *AUTO_COLS, *MANUAL_COLS])


def _write_eval_result(path: Path, question: dict, state) -> None:
    if state.report_md:
        (path / f"{question['id']}.md").write_text(state.report_md, encoding="utf-8")
    metrics = auto_metrics(state)
    with open(path / "scores.csv", "a", newline="") as f:
        csv.writer(f).writerow([question["id"], question["type"], state.session_id,
                                *[metrics[k] for k in AUTO_COLS], *[""] * len(MANUAL_COLS)])


def paired_eval(questions: list[dict], runtime, out: Path) -> None:
    """Run verified once, then compare debate using the exact same verified evidence."""
    verified_dir, debate_dir = out / "verified", out / "debate"
    verified_dir.mkdir(parents=True)
    debate_dir.mkdir()
    _write_eval_header(verified_dir)
    _write_eval_header(debate_dir)
    run = lambda state: run_pipeline(state, runtime.llm, runtime.searcher, runtime.store, runtime.cfg)  # noqa: E731
    for question in questions:
        verified = run(runtime.new_state(question["question"], "verified"))
        _summary(verified)
        _write_eval_result(verified_dir, question, verified)
        if verified.status.value != "done":
            print(f"Skipping debate for {question['id']}: verified run did not finish.")
            break
        debate = run(debate_from_verified(verified))
        _summary(debate)
        _write_eval_result(debate_dir, question, debate)
        if debate.status.value == "paused":
            print("Paused (quota/budget). Rerun remaining questions later with --only.")
            break
    print(f"Wrote paired evaluation to {out}; debate reuses each verified run's evidence.")
    print(f"Compare: python -m backend.cli compare {verified_dir} {debate_dir}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask"); a.add_argument("question"); a.add_argument("--mode", choices=MODES)  # noqa: E702
    r = sub.add_parser("resume"); r.add_argument("session_id")  # noqa: E702
    r.add_argument("--extra-calls", type=int, default=0); r.add_argument("--extra-searches", type=int, default=0)  # noqa: E702
    sub.add_parser("show").add_argument("session_id")
    sub.add_parser("list"); sub.add_parser("usage")  # noqa: E702
    e = sub.add_parser("eval"); e.add_argument("--limit", type=int, default=0)  # noqa: E702
    e.add_argument("--only", default=""); e.add_argument("--mode", choices=MODES)  # noqa: E702
    e.add_argument("--compare-modes", action="store_true")
    c = sub.add_parser("compare"); c.add_argument("a"); c.add_argument("b")  # noqa: E702
    args = ap.parse_args()

    if args.cmd == "compare":
        return compare(args.a, args.b)
    from backend.runtime import get_runtime
    rt = get_runtime()
    run = lambda s: run_pipeline(s, rt.llm, rt.searcher, rt.store, rt.cfg)  # noqa: E731

    if args.cmd == "ask":
        s = run(rt.new_state(args.question, args.mode))
        _summary(s)
        if s.report_md:
            print("\n" + s.report_md + f"\n\nSaved: {_save_report(s)}")
    elif args.cmd == "resume":
        s = rt.store.load_state(args.session_id)
        s = resume(s, rt.llm, rt.searcher, rt.store, rt.cfg, args.extra_calls, args.extra_searches)
        _summary(s)
        if s.report_md:
            print(f"Saved: {_save_report(s)}")
    elif args.cmd == "show":
        s = rt.store.load_state(args.session_id)
        _summary(s)
        print(s.report_md or "(no report yet)")
    elif args.cmd == "list":
        for row in rt.store.list_sessions():
            print(*row, sep="  ")
    elif args.cmd == "usage":
        print(f"Today (UTC): {rt.store.usage_today('llm')} LLM calls, {rt.store.usage_today('search')} live searches "
              f"(daily caps: llm={rt.settings.daily_llm_cap or 'off'}, search={rt.settings.daily_search_cap or 'off'})")
    elif args.cmd == "eval":
        if args.compare_modes and args.mode:
            ap.error("--compare-modes cannot be combined with --mode")
        qs = json.loads((ROOT / "eval" / "questions.json").read_text())
        if args.only:
            keys = set(args.only.split(","))
            qs = [q for q in qs if q["id"] in keys or q["type"] in keys]
        qs = qs[: args.limit] if args.limit else qs
        out = ROOT / "eval" / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
        if args.compare_modes:
            paired_eval(qs, rt, out)
            return
        out.mkdir(parents=True)
        with open(out / "scores.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "type", "session_id", *AUTO_COLS, *MANUAL_COLS])
            for q in qs:
                s = run(rt.new_state(q["question"], args.mode))
                _summary(s)
                if s.report_md:
                    (out / f"{q['id']}.md").write_text(s.report_md, encoding="utf-8")
                m = auto_metrics(s)
                w.writerow([q["id"], q["type"], s.session_id, *[m[k] for k in AUTO_COLS], *[""] * len(MANUAL_COLS)])
                f.flush()
                if s.status.value == "paused":
                    print("Paused (quota/budget). Rerun the remaining questions later with --only.")
                    break
        print(f"Wrote {out}. Fill the manual columns using eval/CHECKLIST.md, then: compare <dirA> <dirB>")


if __name__ == "__main__":
    main()
