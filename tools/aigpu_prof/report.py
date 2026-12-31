# SPDX-License-Identifier: Apache-2.0
"""Render portable, self-contained profiles with an inspectable timeline."""

from __future__ import annotations

from collections import defaultdict
from html import escape
from pathlib import Path

from .charts import balance, compression, roofline
from .export import _number
from .profile import Capture
from .records import json_bytes

ASSETS = Path(__file__).with_name("assets")


def _table(capture: Capture) -> str:
    sections = defaultdict(list)
    for item in capture.measures:
        sections[item.group].append(
            '<tr><th scope="row">' + escape(item.key) + '</th><td>' +
            escape(_number(item.value)) + '</td><td>' + escape(item.unit) +
            '</td><td>' + escape(item.description) + '</td></tr>'
        )
    columns = ('<thead><tr><th>Measurement</th><th>Value</th>'
               '<th>Unit</th><th>Definition</th></tr></thead>')
    return "".join(
        f'<section class="section counter"><h3>{escape(group)}</h3>'
        f'<div class="scroll"><table>{columns}<tbody>{"".join(rows)}</tbody></table></div></section>'
        for group, rows in sections.items()
    )


def _summary(capture: Capture) -> str:
    priority = {
        "dxa": ("cycles", "committed_ops", "packing_efficiency", "physical_traffic"),
        "dxa-stream": ("cycles", "submitted", "compression", "physical_traffic"),
        "pmu": ("cycles", "instructions", "ipc", "cycles_per_inst"),
    }
    index = capture.index()
    keys = [key for key in priority.get(capture.kind, ()) if key in index]
    if not keys:
        keys = list(index)[:4]
    cards = []
    for key in keys:
        item = index[key]
        cards.append(
            f'<div class="stat"><span>{escape(key.replace("_", " "))}</span>'
            f'<strong>{escape(_number(item.value))} <small>{escape(item.unit)}</small></strong>'
            f'<p>{escape(item.description)}</p></div>'
        )
    return '<div class="summary">' + "".join(cards) + "</div>"


def _timeline(capture: Capture) -> str:
    if not capture.timelines:
        return ""
    options = "".join(f'<option value="{i}">{escape(t.name)}</option>'
                      for i, t in enumerate(capture.timelines))
    return f"""
    <section class="section" id="trace">
      <div class="toolbar">
        <h2>Timeline</h2>
        <label>Track <select id="track">{options}</select></label>
        <button type="button" id="zoom-out" aria-label="Zoom out">−</button>
        <button type="button" id="zoom-in" aria-label="Zoom in">+</button>
        <button type="button" id="reset">Fit</button>
      </div>
      <p id="track-info" class="detail"></p>
      <p id="guide">Drag to zoom. Select a span for details. Use arrow keys to pan.</p>
      <div class="canvas-wrap"><canvas tabindex="0" aria-label="Local timeline"
        aria-describedby="guide" id="chart"></canvas></div>
      <div class="toolbar position">
        <label for="pan">Window</label><input id="pan" type="range" min="0" max="10000" value="0">
        <output id="extent" for="pan"></output>
      </div>
      <div id="inspect" class="inspect" aria-live="polite"></div>
      <details>
        <summary>Intervals and markers</summary>
        <div class="scroll"><table id="interval-list">
          <thead><tr><th>Lane</th><th>Start</th><th>End</th><th>Event</th></tr></thead>
          <tbody></tbody>
        </table></div>
        <div class="toolbar"><button id="back">Previous</button><span id="page"></span>
          <button id="next">Next</button></div>
      </details>
    </section>
    """


def _identity(capture: Capture) -> str:
    values = {"source_sha256": capture.source_sha256, **capture.attributes}
    return "".join(f"<dt>{escape(key)}</dt><dd>{escape(str(value))}</dd>"
                   for key, value in values.items())


def html_report(capture: Capture) -> bytes:
    css = (ASSETS / "profile.css").read_text("utf-8")
    script = (ASSETS / "profile.js").read_text("utf-8")
    # Script data is parsed as raw text even for application/json.
    data = json_bytes(capture.as_record()["timelines"]).decode("ascii").replace("<", "\\u003c")
    notes = "".join(f"<li>{escape(note)}</li>" for note in capture.notes)
    outcome = "ok" if capture.outcome == "complete" else "failure"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(capture.name)} · AI-GPU Profiler</title>
<style>{css}</style>
</head>
<body>
<main>
  <header>
    <div class="brand"><span>AI-GPU</span> / PROFILER <span class="tag {outcome}">{escape(capture.outcome)}</span></div>
    <h1>{escape(capture.name)}</h1>
    <p>{escape(capture.scope)}</p>
  </header>
  {_summary(capture)}
  <section class="section notes"><h2>Measurement scope</h2><ul>{notes}</ul></section>
  {roofline(capture)}
  {balance(capture)}
  {compression(capture)}
  {_timeline(capture)}
  <section id="measurements">
    <div class="toolbar"><h2>Measurements</h2>
      <label>Filter <input id="filter" type="search" placeholder="Name, unit or definition"></label>
      <output id="count" aria-live="polite"></output>
    </div>
    {_table(capture)}
  </section>
  <details class="section">
    <summary>Capture details</summary>
    <dl>{_identity(capture)}</dl>
  </details>
</main>
<script id="timelines" type="application/json">{data}</script>
<script>{script}</script>
</body>
</html>""".encode("utf-8")
