import json
import subprocess
import sys
import tempfile
from pathlib import Path

from qwen_harness.registry import Tool

_RUNNER = r"""
import json, sys, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

spec = json.loads(sys.argv[1])
fig, ax = plt.subplots(figsize=spec.get("figsize", (10, 6)))
for series in spec["series"]:
    kind = series.get("kind", "line")
    label = series.get("label")
    xs = series["x"]
    ys = series["y"]
    if kind == "line":
        ax.plot(xs, ys, label=label)
    elif kind == "scatter":
        ax.scatter(xs, ys, label=label)
    elif kind == "bar":
        ax.bar(xs, ys, label=label)
    else:
        raise ValueError(f"unknown series kind: {kind!r}")
for line in spec.get("hlines", []):
    ax.axhline(line["y"], color=line.get("color", "red"),
               linestyle=line.get("linestyle", "--"),
               label=line.get("label"))
for marker in spec.get("markers", []):
    ax.scatter([marker["x"]], [marker["y"]],
               marker=marker.get("marker", "o"),
               s=marker.get("size", 120),
               color=marker.get("color", "black"),
               label=marker.get("label"), zorder=5)
if spec.get("title"):
    ax.set_title(spec["title"])
if spec.get("xlabel"):
    ax.set_xlabel(spec["xlabel"])
if spec.get("ylabel"):
    ax.set_ylabel(spec["ylabel"])
if any(s.get("label") for s in spec["series"]) or spec.get("hlines") or spec.get("markers"):
    ax.legend(loc="best")
ax.grid(True, alpha=0.3)
fig.tight_layout()
fig.savefig(spec["out"], dpi=spec.get("dpi", 120))
print(spec["out"])
"""


def make_chart_tool(cwd: str | Path, timeout_seconds: int = 60) -> Tool:
    """Render a matplotlib chart from a structured spec. Works for lines, bars,
    scatter plus horizontal lines and point markers — enough for entry/stop-loss
    annotations, A/B comparisons, time series. The agent passes JSON, not code."""
    cwd_path = Path(cwd).resolve()
    cwd_path.mkdir(parents=True, exist_ok=True)
    charts_dir = cwd_path / "charts"
    charts_dir.mkdir(exist_ok=True)

    def make_chart(
        spec: dict,
        out: str = "",
    ) -> str:
        if not isinstance(spec, dict):
            raise ValueError("spec must be a JSON object")
        if "series" not in spec or not spec["series"]:
            raise ValueError("spec.series is required and must be non-empty")
        output = Path(out) if out else charts_dir / f"chart-{next_number(charts_dir)}.png"
        if not output.is_absolute():
            output = cwd_path / output
        output.parent.mkdir(parents=True, exist_ok=True)
        spec = {**spec, "out": str(output)}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, dir=cwd_path, encoding="utf-8") as sink:
            sink.write(_RUNNER)
            runner_path = sink.name
        try:
            result = subprocess.run(
                [sys.executable, "-I", runner_path, json.dumps(spec, default=str)],
                cwd=str(cwd_path),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        finally:
            Path(runner_path).unlink(missing_ok=True)
        if result.returncode != 0:
            raise RuntimeError(f"matplotlib error: {result.stderr.strip() or result.stdout.strip()}")
        return str(output)

    return Tool(
        name="make_chart",
        description=(
            "Render a chart to PNG from a spec and return the path. "
            "Spec keys: series[{kind:line|scatter|bar, x:[...], y:[...], label?}], "
            "title?, xlabel?, ylabel?, hlines[{y, color?, linestyle?, label?}], "
            "markers[{x, y, marker?, color?, size?, label?}]. Needs matplotlib."
        ),
        parameters={
            "type": "object",
            "properties": {
                "spec": {"type": "object", "description": "Chart spec, see description."},
                "out": {"type": "string", "description": "Optional output path; auto-named under charts/ if empty."},
            },
            "required": ["spec"],
        },
        run=make_chart,
    )


def next_number(folder: Path) -> int:
    existing = list(folder.glob("chart-*.png"))
    return len(existing) + 1
