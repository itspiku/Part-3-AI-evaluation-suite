"""Puts several runs side by side, for example the same agent on different models."""

from __future__ import annotations

from html import escape
from pathlib import Path

from .gate import chance_of_drop
from .report import CSS, ROWS, seconds
from .summary import Summary

HEAD = "Run"


def ranked(runs: list[Summary]) -> list[Summary]:
    """Best first: fewest critical failures, then most conversations passed."""
    return sorted(runs, key=lambda s: (len(s.critical()), -(s.mean("passed") or 0)))


def verdict(best: Summary, other: Summary) -> str:
    """Whether `other` really passes less often, or the gap could be luck."""
    if best is other:
        return "best"
    pairs = [
        (c.mean("passed"), other.cases[i].mean("passed"))
        for i, c in best.cases.items()
        if i in other.cases and other.cases[i].sha == c.sha
    ]
    diffs = [b - a for a, b in pairs if a is not None and b is not None]
    if len(diffs) < 5:
        return "can't tell"
    # Swapping which run is which should rarely give a gap this big, in either direction.
    clear = min(chance_of_drop(diffs), chance_of_drop([-d for d in diffs])) <= 0.025
    if not clear:
        return "too close to call"
    return "passes less often" if sum(diffs) < 0 else "passes more, but less safe"


def table(runs: list[Summary]) -> tuple[list[str], list[list[str]]]:
    for key in ("suite_sha", "grader_version"):
        if len({s.meta[key] for s in runs}) > 1:
            raise SystemExit(
                "These runs used different conversations or a different version of the suite, "
                "so they can't be compared."
            )
    best, *_ = order = ranked(runs)
    names = [HEAD, "Against the best", "Critical failures"]
    body = [[str(s.meta["label"]), verdict(best, s), str(len(s.critical()))] for s in order]
    simulated = any(s.meta["agent"].get("simulated") for s in runs)
    for name, read, show, _ in ROWS:
        if (show is seconds and simulated) or all(read(s) is None for s in order):
            continue
        names.append(name)
        for line, s in zip(body, order, strict=True):
            line.append(show(read(s)))
    return names, body


def as_text(names: list[str], body: list[list[str]]) -> str:
    """Turned on its side, so that long names still fit in a terminal."""
    columns = [names, *body]
    widths = [max(len(cell) for cell in column) for column in columns]
    return "\n".join(
        "  ".join(column[i].ljust(width) for column, width in zip(columns, widths, strict=True))
        for i in range(len(names))
    )


def write_page(path: Path, runs: list[Summary]) -> None:
    names, body = table(runs)
    head = "".join(f'<th scope="col">{escape(line[0])}</th>' for line in body)
    rows = "".join(
        f'<tr><th scope="row">{escape(name)}</th>'
        + "".join(f"<td>{escape(line[i])}</td>" for line in body)
        + "</tr>"
        for i, name in enumerate(names)
        if i
    )
    simulated = any(s.meta["agent"].get("simulated") for s in runs)
    note = (
        '<p class="simulated"><strong>Demonstration.</strong> Some of these are scripted agents, '
        "not AI models.</p>"
        if simulated
        else ""
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Support agent: models compared</title><style>{CSS}</style></head>
<body class="viz-root"><main><header><p class="kicker">Support agent</p>
<h1>Models compared</h1>{note}<p>Best first. A run with fewer critical failures always ranks higher.
Every run answered the same conversations.</p></header>
<section><div class="scroll"><table><thead><tr><th scope="col">Measure</th>{head}</tr></thead>
<tbody>{rows}</tbody></table></div></section></main></body></html>
""",
        encoding="utf-8",
        newline="\n",
    )
