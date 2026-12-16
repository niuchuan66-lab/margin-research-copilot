"""Deterministic, data-bound source exports. User labels are text, never code."""

from decimal import Decimal
from pathlib import Path


def _tex(text):
    escapes = {
        "\\": r"\textbackslash{}",
        "^": r"\textasciicircum{}",
        "~": r"\textasciitilde{}",
        **{c: "\\" + c for c in "#$%&_{}"},
    }
    return "".join(escapes.get(c, c) for c in " ".join(text.split()))


def _decimal(text):
    return format(Decimal(text.replace(",", "")), "f")


def _mermaid(text):
    return (
        '"' + " ".join(text.split()).replace('"', "”").replace("<", "＜").replace(">", "＞") + '"'
    )


def chart_sources(chart, title, kind):
    columns, rows = chart.columns, chart.rows
    category, *metrics = columns
    program = Path(__file__).with_name("chart_program.py").read_text(encoding="utf-8")
    scripts = {
        "py": program
        + (
            "\n\n# Selected data in display order\n"
            f"columns = {columns!r}\nrows = {rows!r}\n"
            f"title = {title!r}\nkind = {kind!r}\n"
            "if __name__ == '__main__':\n"
            "    Path('figure.png').write_bytes(draw(columns, rows, title, kind))\n"
        )
    }
    if kind not in {"line", "bar"}:
        return scripts
    labels = [row[category] for row in rows]
    mmd = [
        "xychart-beta",
        "  title " + _mermaid(title + " · " + " / ".join(metrics)),
        "  x-axis " + _mermaid(category) + " [" + ", ".join(map(_mermaid, labels)) + "]",
    ]
    stride = max(1, len(labels) // 12)
    ticks = ",".join(str(i) for i in range(1, len(rows) + 1, stride))
    tick_labels = ",".join("{" + _tex(label) + "}" for label in labels[::stride])
    tex = [
        "% Compile with XeLaTeX, ctex and pgfplots",
        r"\documentclass[UTF8]{ctexart}",
        r"\usepackage{pgfplots}",
        r"\pgfplotsset{compat=1.18}",
        r"\begin{document}",
        r"\begin{center}",
        r"\textbf{" + _tex(title) + r"}\par",
    ]
    for metric in metrics:
        values = [_decimal(row[metric]) for row in rows]
        mmd.append("  " + kind + " [" + ", ".join(values) + "]")
        points = " ".join(f"({i},{v})" for i, v in enumerate(values, 1))
        bar_width = min(24, 160 / len(values))
        style = (
            f"ybar,bar width={bar_width:.2f}pt,mark=none,fill=teal!75,draw=teal!90!black"
            if kind == "bar" else "thick,mark=*,teal!80!black"
        )
        limits = ""
        if kind == "bar":
            limits = (
                ",ymin=0"
                if min(map(float, values)) >= 0
                else (",ymax=0" if max(map(float, values)) <= 0 else "")
            )
        tex.extend(
            [
                r"\begin{tikzpicture}",
                r"\begin{axis}[width=.93\linewidth,height=6cm,",
                r"xlabel={" + _tex(category) + r"},ylabel={" + _tex(metric) + "},",
                "xtick={" + ticks + "},xticklabels={" + tick_labels + "},",
                r"xticklabel style={rotate=25,anchor=north east},enlarge x limits=0.08,ymajorgrids"
                + limits
                + "]",
                r"\addplot+[" + style + "] coordinates {" + points + "};",
                r"\end{axis}",
                r"\end{tikzpicture}\par",
            ]
        )
    scripts["tex"] = "\n".join(tex + [r"\end{center}", r"\end{document}"])
    scripts["mmd"] = "\n".join(mmd)
    return scripts
