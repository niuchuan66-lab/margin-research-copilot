"""Reproduce the selected CSV data with Python 3.11+ and Matplotlib 3.9+."""

import io
import math
from pathlib import Path
from threading import RLock

_lock = RLock()


def draw(columns, rows, title, kind, format="png", font=None):
    from matplotlib import font_manager, rc_context
    from matplotlib.figure import Figure

    if format not in {"png", "svg", "pdf"}:
        raise ValueError("不支持的导出格式")
    numeric = [c for c in columns if all(_number(row.get(c)) is not None for row in rows)]
    category = next((c for c in columns if c not in numeric), columns[0])
    metrics = [c for c in numeric if c != category][:8]
    if not metrics:
        raise ValueError("没有可绘制的数值指标")
    if kind == "radar3d" and len(metrics) < 3:
        raise ValueError("雷达图至少需要三个数值指标")
    labels = [str(row.get(category, i)) for i, row in enumerate(rows)]
    with _lock:
        font = Path(font) if font else Path(__file__).with_name("MarginResearchSans.ttf")
        available = {f.name for f in font_manager.fontManager.ttflist}
        family = next(
            (
                name
                for name in ("Noto Sans CJK SC", "Microsoft YaHei", "SimHei", "PingFang SC")
                if name in available
            ),
            "DejaVu Sans",
        )
        if font.is_file():
            if not any(str(f.fname) == str(font) for f in font_manager.fontManager.ttflist):
                font_manager.fontManager.addfont(str(font))
            family = font_manager.FontProperties(fname=str(font)).get_name()
        with rc_context(
            {
                "font.family": family,
                "axes.unicode_minus": False,
                "pdf.fonttype": 42,
                "svg.fonttype": "none",
                "text.usetex": False,
                "text.parse_math": False,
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
                    if index == len(metrics) - 1:
                        axis.set_xlabel(category)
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
