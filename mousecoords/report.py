"""A self-contained HTML report: a picture of every action and why it happened."""

from __future__ import annotations

import base64
import io
from datetime import datetime
from html import escape
from pathlib import Path

from .annotate import thumbnail
from .files import write_private
from .runtime import Observer, RunResult
from .terminal import STOP_REASONS, clean, describe_action, format_value

MAX_PICTURES = 200

_STYLE = """
:root { color-scheme: light dark; --fg: #1c1e21; --soft: #63686f; --line: #dfe1e5; --bg: #fff;
  --good: #15803d; --bad: #b91c1c; }
@media (prefers-color-scheme: dark) { :root { --fg: #e6e7e9; --soft: #9a9fa7; --line: #33363b; --bg: #17181b;
  --good: #4ade80; --bad: #f87171; } }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 860px; padding: 40px 20px 80px; background: var(--bg); color: var(--fg);
  font: 15px/1.5 system-ui, sans-serif; font-variant-numeric: tabular-nums; }
h1 { font-size: 26px; line-height: 1.2; margin: 0 0 4px; }
h2 { font-size: 17px; margin: 40px 0 8px; }
p { margin: 0; overflow-wrap: anywhere; }
.soft { color: var(--soft); }
.good { color: var(--good); }
.bad { color: var(--bad); }
table { border-collapse: collapse; width: 100%; }
td, th { padding: 6px 16px 6px 0; text-align: left; border-bottom: 1px solid var(--line); }
th { color: var(--soft); font-weight: 400; }
.n { text-align: right; }
ol { list-style: none; margin: 0; padding: 0; }
li { display: grid; grid-template-columns: 240px 1fr; gap: 20px; padding: 16px 0;
  border-bottom: 1px solid var(--line); }
li img { width: 100%; height: auto; border-radius: 4px; border: 1px solid var(--line); display: block; }
li.state { display: block; padding: 10px 0; }
@media (max-width: 600px) { li { grid-template-columns: 1fr; gap: 10px; } }
"""


class Report(Observer):
    """Collects a run as it happens. Call :meth:`html` or :meth:`save` afterwards."""

    def __init__(self) -> None:
        self._rows: list[str] = []
        self._actions = 0
        self._found_by: dict[str, dict] = {}
        self._result: RunResult | None = None

    def started(self, profile, result: RunResult) -> None:
        self._result = result

    def acted(self, record, detection, frame) -> None:
        self._actions += 1
        seen = self._found_by.setdefault(record.button_name, {"count": 0, "detectors": {}, "low": None})
        seen["count"] += 1
        seen["detectors"][record.detector] = None
        if record.detector != "color" and record.score is not None:
            seen["low"] = record.score if seen["low"] is None else min(seen["low"], record.score)
        if self._actions > MAX_PICTURES:
            return
        buffer = io.BytesIO()
        thumbnail(frame, detection).save(buffer, "PNG", optimize=True)
        picture = base64.b64encode(buffer.getvalue()).decode("ascii")
        offset = record.timestamp - self._result.started_at
        self._rows.append(
            f'<li><img alt="{_text(record.button_name)} on screen" src="data:image/png;base64,{picture}">'
            f"<div><p><strong>{_text(describe_action(record))}</strong></p>"
            f'<p class="soft">{offset:.2f} s, state {_text(record.phase_before)}</p>'
            f'<p class="soft">{_text(detection.best.selector.type)}: {_text(detection.best.detail)}</p></div></li>'
        )

    def moved(self, before: str, after: str, trigger: str) -> None:
        if self._actions <= MAX_PICTURES:
            self._rows.append(
                f'<li class="state">State <strong>{_text(before)}</strong> to <strong>{_text(after)}</strong>'
                f' <span class="soft">after {_text(trigger)}</span></li>'
            )

    def html(self) -> str:
        result = self._result
        when = datetime.fromtimestamp(result.started_at).strftime("%Y-%m-%d %H:%M:%S")
        verb = "found, none executed (dry run)" if result.dry_run else "actions"
        outcome = STOP_REASONS[result.stop_reason].capitalize()
        parts = [
            f"<h1>{_text(result.profile)}</h1>",
            f'<p><strong class="{"good" if result.ok else "bad"}">{outcome}</strong>, '
            f"{self._actions} {verb} in {result.elapsed:.1f} s over {result.cycle_count} looks at the screen</p>",
            f'<p class="soft">{when}, final state {_text(result.final_phase)}</p>',
            *(f'<p class="bad">{_text(message)}</p>' for message in result.errors),
        ]
        if self._found_by:
            parts.append(
                '<h2>Targets</h2><table><tr><th>Target<th>Found by<th class="n">Lowest score<th class="n">Times</tr>'
            )
            for name, seen in self._found_by.items():
                low = f"{seen['low']:.2f}" if seen["low"] is not None else "-"
                parts.append(
                    f"<tr><td>{_text(name)}<td>{', '.join(seen['detectors'])}"
                    f'<td class="n">{low}<td class="n">{seen["count"]}</tr>'
                )
            parts.append("</table>")
        if result.ocr:
            parts.append("<h2>Text on screen</h2><table>")
            parts += [
                f"<tr><td>{_text(name)}<td>{_text(format_value(value))}</tr>" for name, value in result.ocr.items()
            ]
            parts.append("</table>")
        parts.append(f"<h2>Timeline</h2><ol>{''.join(self._rows)}</ol>")
        if self._actions > MAX_PICTURES:
            parts.append(f'<p class="soft">{self._actions - MAX_PICTURES} later actions are not pictured.</p>')
        elif not self._actions:
            parts.append('<p class="soft">No target was found.</p>')
        return (
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width">'
            f"<title>{_text(result.profile)} run report</title><style>{_STYLE}</style>"
            f"<body>{''.join(parts)}</body></html>\n"
        )

    def save(self, path: str | Path) -> Path:
        """Write the page, readable only by its owner: it shows what was on the screen."""
        return write_private(path, self.html())


def _text(value: object) -> str:
    return escape(clean(value))
