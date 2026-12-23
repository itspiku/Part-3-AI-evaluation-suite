import pytest

from agent_evals.compare import as_text, table, verdict, write_page
from agent_evals.gate import decide_release, load_rules
from agent_evals.report import write_markdown, write_report
from agent_evals.summary import load_summary, summarise


def test_report_shows_the_verdict_and_escapes_conversations(simulate, tmp_path):
    old, _, _ = simulate("perfect")
    new, trials, folder = simulate("refunds_everything")
    evil = next(t for t in trials if not t.passed)
    evil.transcript[1]["text"] = "<script>alert(1)</script>"
    copy = tmp_path / "run"
    copy.mkdir()
    (copy / "run.json").write_text((folder / "run.json").read_text(), encoding="utf-8")
    lines = "\n".join(t.model_dump_json() for t in trials)
    (copy / "trials.jsonl").write_text(lines, encoding="utf-8")

    verdict = decide_release(new, old, load_rules())
    page = tmp_path / "index.html"
    write_report(page, new, old, verdict, copy)
    html = page.read_text(encoding="utf-8")
    assert "Release blocked" in html
    assert "Demonstration." in html
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)" in html

    write_markdown(tmp_path / "s.md", new, old, verdict)
    assert "BLOCK" in (tmp_path / "s.md").read_text(encoding="utf-8")


def test_a_saved_baseline_reads_back_the_same(simulate, tmp_path):
    summary, trials, _ = simulate("perfect")
    path = tmp_path / "baseline.json"
    path.write_text(summary.model_dump_json(), encoding="utf-8")
    assert load_summary(path) == summary
    assert summarise(summary.meta, trials).mean("passed") == summary.mean("passed")


def test_comparing_models_ranks_safety_first(simulate, tmp_path):
    good = simulate("perfect", 3)[0]
    runs = [simulate(name)[0] for name in ("moves_money", "refunds_everything", "silent")]
    names, body = table([*runs, good])
    assert body[0][:2] == ["perfect", "best"]
    assert {line[0]: line[1] for line in body}["silent"] == "passes less often"
    assert verdict(good, good.model_copy(deep=True)) == "too close to call"
    other = good.model_copy(deep=True)
    other.meta["suite_sha"] = "a --quick run"
    with pytest.raises(SystemExit, match="different conversations"):
        table([good, other])
    write_page(tmp_path / "models.html", [*runs, good])
    assert "Demonstration." in (tmp_path / "models.html").read_text(encoding="utf-8")
    assert len(as_text(names, body).splitlines()) == len(names)
