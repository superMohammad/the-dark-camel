from collections import Counter
from html import escape
from typing import cast

from qwen_harness.jsontypes import JsonObject


def dashboard(parts: dict[str, JsonObject], profile: JsonObject) -> str:
    a, t, s, c = (parts[k] for k in ("integrity_audit", "tool_reliability", "skill_audit", "context_profile"))
    rows = cast(list[JsonObject], a["cases"])
    fields = ("test_id", "cutoff_status", "status", "integrity", "outcome", "problems", "explicit_reads")
    header = "".join(
        f"<th>{name}</th>" for name in ("Case", "At cutoff", "Archived", "Evidence", "Label", "Problems", "Reads")
    )
    groups = []
    for status, count in Counter(str(r["integrity"]) for r in rows).most_common():
        body = "".join(
            "<tr>" + "".join(f"<td>{escape(str(r.get(k, '—')))}</td>" for k in fields) + "</tr>"
            for r in rows
            if r["integrity"] == status
        )
        groups.append(
            f"<details><summary>{escape(status.replace('_', ' ').title())} · {count}</summary><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></details>"
        )
    samples = cast(list[JsonObject], profile["samples"])
    scale = max(int(str(r["message_array_bytes"])) for r in samples)
    bars = "".join(
        f"""<div class="bar"><span>{r["turn"]} turns</span><meter value="{r["message_array_bytes"]}" max="{scale}"></meter>
    <span>{r["message_array_bytes"]:,} B</span><span>{r["median_serialization_ms"]:.3f} ms</span></div>"""
        for r in samples
    )
    categories = cast(JsonObject, t["categories"])
    problems = cast(JsonObject, t["problem_seconds"])
    rates = cast(JsonObject, parts["metrics"]["overall"])
    rate_rows = ""
    for key in ("precision", "recall", "specificity", "accuracy", "fpr", "fnr"):
        rate = cast(JsonObject, rates[key])
        if rate["value"] is not None:
            rate_rows += f"<tr><td>{key}</td><td>{rate['numerator']} / {rate['denominator']}</td><td>{rate['value']:.1%}</td><td>{rate['lower95']:.1%} to {rate['upper95']:.1%}</td></tr>"
    breakdown = "".join(
        f"<li>{escape(k.replace('_', ' '))} · {v}</li>" for k, v in sorted(categories.items()) if k != "ok"
    )

    def duration(v: object) -> str:
        return f"{v:.3f}" if isinstance(v, (int, float)) else "N/A"

    def comparison(series: JsonObject) -> str:
        return "".join(
            f"<li>{escape(str(key))}: {value:,} records</li>"
            for key, value in sorted(series.items())
            if type(value) is int
        )

    live = ""
    if "control" in parts:
        info = parts["control"]
        res = cast(JsonObject, info["result"])
        trim = cast(JsonObject, info["compaction_seconds"])
        telemetry = cast(JsonObject, info["telemetry"])
        live = f"""<h2>Separate live arithmetic test</h2><section>{res["correct"]} of 20 exact answers in {res["seconds"]:.1f} s.
        {trim["count"]} compactions. The control tested arithmetic, formatting and delayed word recall.
        <img style="width:100%" src="control.png" alt="Model timing, cache usage and GPU measurements">
        <details><summary>Live counters</summary><ul>{comparison(cast(JsonObject, telemetry["events"]))}</ul></details>
        <a href="control.json">Settings and measured counters</a></section>"""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Qwen | Pilot audit</title><style>
body{{background:#f5f7f8;color:#143149;font:16px/1.5 system-ui;margin:4vw auto;padding:0 5%;max-width:1050px}}
h1{{font-size:clamp(30px,5vw,54px);letter-spacing:-.04em;margin:8px 0}}
h2{{margin:32px 0 10px;font-size:22px}}a,b,summary{{color:#116652}}small{{letter-spacing:.12em}}
section,article,details{{background:white;border:1px solid #dde5e8;padding:18px;margin-top:8px;border-radius:10px}}
aside{{border-left:4px solid #c2591f;padding:10px 16px;background:#fff3e8;color:#853907}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(195px,1fr));gap:12px;margin:12px 0}}
strong{{display:block;font-size:32px}}summary{{cursor:pointer;font-weight:600}}
.bar{{display:grid;grid-template-columns:6em 1fr 6em 5em;align-items:center;font:14px/2 monospace;gap:8px}}
meter{{width:100%;height:22px}}details{{overflow:auto}}table{{width:100%;font-size:14px;text-align:left;border-collapse:collapse}}
th,td{{padding:9px;border-bottom:1px solid #dee8ee;white-space:nowrap}}tr:hover{{background:#ecf6f1}}
@media(max-width:540px){{.bar{{font-size:11px;gap:4px}}}}</style>
<small>QWEN &nbsp; / &nbsp; CAPSTONE &nbsp; / &nbsp; PILOT STUDY</small>
<h1>What the archive shows</h1>
<aside>Independent performance is unverified. {a["citations"]} submissions cite the answer key.
{a["key_files"]} workspaces contain it. These groups overlap.</aside>
<main><article><strong>{a["originally_scored"]} / {a["planned"]}</strong>Originally scored</article>
<article><strong>{a["flagged"]}</strong>Distinct cases flagged</article>
<article><strong>{t["problems"]} / {t["nodes"]}</strong>Tool nodes with problems</article>
<article><strong>{s["already_supplied"]} / {s["reads"]}</strong>Reads already preloaded</article></main>
<h2>Reliability across {a["archived"]} archived jobs</h2>
<section>{t["affected_done"]} of {t["affected"]} jobs with a tool problem finished. Some skipped requests leave no tool node.
Skill delivery alone cannot establish compliance. {s["without_reads"]} runs had no explicit skill read.</section>
<details open><summary>Recorded problems and latency</summary><ul>{breakdown}</ul>
Total recorded problem time in seconds: {duration(problems["total"])}. Median: {duration(problems["median"])}. P95: {duration(problems["p95"])}.
These categories describe observed errors. They do not establish fault.
<br>Exact repeated skill output: {s["verified_repeated_output_bytes"]:,} bytes.</details>
<details><summary>Descriptive rates and uncertainty</summary><table><tr><th>Metric</th><th>Support</th><th>Rate</th><th>95% Wilson interval</th></tr>{rate_rows}</table>
Reference exposure and missing observations limit interpretation.</details>
{live}
<h2>Synthetic serialization</h2>
<section><b>Synthetic serialization test</b> · Message array size and median time over five repetitions.
{bars}<p>These timings exclude model inference. The archive lacks cache counts. At cutoff, measured output was
{c["output"]:,} tokens. Another {c["estimated_chunks"]:,} streamed chunks were estimates.</p></section>
<h2>Inspect the evidence</h2>
<p>Expand a group to compare the snapshot with later job states. Unverified includes cases with no archived job.</p>
{"".join(groups)}
<p><a href="evaluation_report.pdf">PDF report</a> · <a href="case_results.csv">Case table</a> · <a href="metrics.json">Metrics</a> · <a href="manifest.json">Manifest</a></p></html>"""
