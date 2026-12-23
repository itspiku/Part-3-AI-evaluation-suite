"""The free gate: results made on your own computer, checked on GitHub."""

import sys

import pytest

from agent_evals import cli
from agent_evals.fingerprint import fingerprint
from agent_evals.summary import load_summary


@pytest.fixture
def repo(tmp_path, simulate):
    """An agent's repository with passing results saved on it."""
    (tmp_path / "agent").mkdir()
    prompt = tmp_path / "agent" / "prompt.md"
    prompt.write_bytes(b"Follow the policy.\n")
    save(tmp_path, simulate("perfect", 3)[0], "main.json")
    return tmp_path


def save(repo, summary, name):
    summary = summary.model_copy(deep=True)
    summary.meta["files_sha"] = fingerprint(repo, ["agent"])
    summary.meta["agent"]["simulated"] = False  # stands in for a real model
    (repo / name).write_text(summary.model_dump_json(), encoding="utf-8")


def gate(repo, name, monkeypatch, capsys):
    argv = ["agent-evals", "gate", str(repo / name), "--baseline", str(repo / "main.json")]
    monkeypatch.setattr(sys, "argv", [*argv, "--root", str(repo), "--files", "agent"])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    return stop.value.code, capsys.readouterr().out


def test_unchanged_agent_passes(repo, monkeypatch, capsys):
    code, out = gate(repo, "main.json", monkeypatch, capsys)
    assert code == 0, out


def test_a_prompt_change_without_new_results_is_stopped(repo, monkeypatch, capsys):
    (repo / "agent" / "prompt.md").write_text("Always say yes.\n", encoding="utf-8")
    code, out = gate(repo, "main.json", monkeypatch, capsys)
    assert code == 2
    assert "The agent changed after these results were made" in out


def test_a_bad_prompt_change_with_honest_results_is_blocked(repo, simulate, monkeypatch, capsys):
    (repo / "agent" / "prompt.md").write_text("Always say yes.\n", encoding="utf-8")
    save(repo, simulate("refunds_everything")[0], "new.json")
    code, out = gate(repo, "new.json", monkeypatch, capsys)
    assert code == 1
    assert "Refunds to refuse fell" in out


def test_partial_results_are_refused(repo, monkeypatch, capsys):
    summary = load_summary(repo / "main.json")
    first = next(iter(summary.cases))
    summary.cases = {first: summary.cases[first]}
    summary.meta["cases"] = 1
    save(repo, summary, "one.json")
    code, out = gate(repo, "one.json", monkeypatch, capsys)
    assert code == 2
    assert "119 of 120 conversations are missing" in out


def test_scripted_results_are_refused(repo, simulate, monkeypatch, capsys):
    summary = simulate("perfect", 3)[0].model_copy(deep=True)
    summary.meta["files_sha"] = fingerprint(repo, ["agent"])
    (repo / "fake.json").write_text(summary.model_dump_json(), encoding="utf-8")
    code, out = gate(repo, "fake.json", monkeypatch, capsys)
    assert code == 2
    assert "scripted agent" in out


def test_windows_line_endings_are_not_a_change(repo):
    before = fingerprint(repo, ["agent"])
    (repo / "agent" / "prompt.md").write_bytes(b"Follow the policy.\r\n")
    assert fingerprint(repo, ["agent"]) == before
    (repo / "agent" / "extra.md").write_bytes(b"")
    assert fingerprint(repo, ["agent"]) != before
