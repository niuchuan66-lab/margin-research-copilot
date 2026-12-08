"""Trusted CSV rendering; model-generated Python is never executed here."""

import io
import math
from pathlib import Path
from threading import RLock

_lock = RLock()


def render_chart(chart, title, kind, format="png"):
    from matplotlib import font_manager, rc_context
    from matplotlib.figure import Figure

    if format not in {"png", "svg", "pdf"}:
        raise ValueError("不支持的导出格式")
    columns, rows = chart.columns, chart.rows
    numeric = [c for c in columns if all(_number(row.get(c)) is not None for row in rows)]
    category = next((c for c in columns if c not in numeric), columns[0])
    metrics = [c for c in numeric if c != category][:8]
    if not metrics:
        raise ValueError("没有可绘制的数值指标")
    if kind == "radar3d" and len(metrics) < 3:
        raise ValueError("雷达图至少需要三个数值指标")
    labels = [str(row.get(category, i)) for i, row in enumerate(rows)]
    with _lock:
        font = Path(__file__).resolve().parents[1] / "assets/MarginResearchSans.ttf"
        family = "DejaVu Sans"
        if font.exists():
            font_manager.fontManager.addfont(str(font))
            family = font_manager.FontProperties(fname=str(font)).get_name()
        with rc_context(
            {
                "font.family": family,
                "axes.unicode_minus": False,
                "pdf.fonttype": 42,
                "svg.fonttype": "none",
                "text.usetex": False,
            }
        ):
            figure = Figure(
                figsize=(8, 6 if kind in {"radar", "radar3d"} else max(4, 2.6 * len(metrics))),
                layout="constrained",
            )
            if kind in {"radar", "radar3d"}:
                angles = [2 * math.pi * i / len(metrics) for i in range(len(metrics))]
                maxima = [max(abs(_number(row[c])) for row in rows) or 1 for c in metrics]
                axis = figure.add_subplot(111, projection="3d" if kind == "radar3d" else "polar")
                for index, row in enumerate(rows[:20]):
                    values = [_number(row[c]) / maxima[i] for i, c in enumerate(metrics)]
                    radius = values + values[:1]
                    theta = angles + angles[:1]
                    if kind == "radar3d":
                        axis.plot(
                            [r * math.cos(t) for r, t in zip(radius, theta, strict=True)],
                            [r * math.sin(t) for r, t in zip(radius, theta, strict=True)],
                            [index] * len(radius),
                            label=labels[index],
                            linewidth=1.5,
                        )
                    else:
                        axis.plot(theta, radius, label=labels[index])
                if kind == "radar3d":
                    axis.set_zlabel(category)
                    axis.set_zticks(range(min(len(rows), 20)), labels[:20])
                    for theta, metric in zip(angles, metrics, strict=True):
                        axis.text(math.cos(theta) * 1.1, math.sin(theta) * 1.1, 0, metric)
                else:
                    axis.set_xticks(angles, metrics)
                    axis.legend(fontsize=8, loc="upper right", bbox_to_anchor=(1.25, 1.15))
                axis.set_title(title + "\n各指标按列最大绝对值归一化")
            else:
                for index, column in enumerate(metrics):
                    axis = figure.add_subplot(len(metrics), 1, index + 1)
                    values = [_number(row[column]) for row in rows]
                    if kind == "bar":
                        axis.bar(range(len(rows)), values)
                    else:
                        axis.plot(range(len(rows)), values, marker="o" if len(rows) <= 30 else None)
                    stride = max(1, len(rows) // 12)
                    axis.set_xticks(range(0, len(rows), stride), labels[::stride], rotation=25)
                    axis.set_ylabel(column)
                    axis.grid(axis="y", alpha=0.2)
                    if index == 0:
                        axis.set_title(title)
            target = io.BytesIO()
            figure.savefig(target, format=format, dpi=300, bbox_inches="tight")
            figure.clear()
            return target.getvalue()


def _number(value):
    try:
        number = float(str(value).replace(",", "").strip())
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None
