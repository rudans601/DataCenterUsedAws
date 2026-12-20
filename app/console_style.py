"""Small, self-contained visual primitives shared by the Streamlit entry points."""
from base64 import b64encode
from html import escape
from math import ceil, floor, log10
from pathlib import Path

import streamlit as st

from kubeops_copilot.triage import IMPACTS

BLUE = "#2867ed"
TEAL = "#0aab89"
ORANGE = "#f38636"
RED = "#e74d60"
PURPLE = "#8261e9"
COLORS = {"critical": RED, "degraded": ORANGE, "warning": "#f2bd43", "healthy": TEAL, "unknown": "#b9c3d3"}
ICONS = {
    "activity": "M2 12h5l3-9 4 18 3-9h5",
    "alert": "M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3z M12 9v4m0 3v.3",
    "cpu": "M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
    "traffic": "M3 7h17l-4-4m4 4-4 4M21 17H4l4 4m-4-4 4-4",
    "cloud": "M6 18a4 4 0 0 1-.6-8 7 7 0 0 1 13.4 1A3.5 3.5 0 0 1 18 18z",
    "db": "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6 M4 12a8 3 0 0 0 16 0",
}


def _svg(markup, css_class=""):
    # st.html deliberately strips inline svg tags. Keep the chart as a local image.
    source = markup.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1)
    encoded = b64encode(source.encode()).decode()
    return f'<img class="{css_class}" alt="" src="data:image/svg+xml;base64,{encoded}">'


def icon(name, color="#60718b"):
    return _svg(f'<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round">'
            f'<path d="{ICONS[name]}"/></svg>')


def theme():
    st.html("<style>" + Path(__file__).with_name("console.css").read_text(encoding="utf-8") + "</style>")


def brand():
    logo = _svg("""<svg width="34" height="36" viewBox="0 0 34 36" aria-hidden="true">
    <path fill="#2867ed" d="M17 0 33 9 17 18 1 9Z"/><path fill="#163db2" d="M1 12 15.7 20.3V36L1 27.5Z"/>
    <path fill="#548dff" d="M33 12 18.3 20.3V36L33 27.5Z"/><path fill="white" d="M17 6 23 9 17 12.4 11 9Z"/>
    </svg>""")
    st.html(f'<div class="ko-brand">{logo}KubeOps<span>Copilot</span></div>')


def heading(title, subtitle=""):
    st.html(f'<div class="ko-heading"><h1>{escape(title)}</h1><span>{escape(subtitle)}</span></div>')


def fmt(value, places=1):
    return f"{value:,.{places}f}" if value is not None else "—"


def _paths(values, ceiling, minimum=0):
    """Coordinates normalized to the viewBox. Never interpolate across a missing sample."""
    segments = []
    segment = []
    for i, v in enumerate(values):
        x = i * 1000 / (len(values) - 1) if len(values) > 1 else 500
        if v is None:
            segment = []
            continue
        if not segment:
            segments.append(segment)
        y = 200 - (v - minimum) * 200 / (ceiling - minimum)
        segment.append((x, y))
    return segments


def plot(values, color, name, compact=False, maximum=None):
    valid = [v for v in values if v is not None]
    if not valid:
        return ""
    minimum = min(valid) if compact else 0
    ceiling = maximum or max(valid)
    if ceiling == minimum:
        ceiling += 1
    svg = (f'<svg class="ko-plot" viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">'
           f'<defs><linearGradient id="ko-{name}" x1="0" y1="0" x2="0" y2="1">'
           f'<stop offset="0%" stop-color="{color}" stop-opacity=".25"/>'
           f'<stop offset="100%" stop-color="{color}" stop-opacity=".025"/></linearGradient></defs>')
    for points in _paths(values, ceiling, minimum):
        if len(points) == 1:
            x, y = points[0]
            svg += f'<ellipse cx="{x:g}" cy="{y:g}" rx="4" ry="3" fill="{color}"/>'
            continue
        path = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in points)
        svg += (f'<path d="{path} L{points[-1][0]:g} 200 L{points[0][0]:g} 200Z" fill="url(#ko-{name})"/>'
                f'<path d="{path}" vector-effect="non-scaling-stroke" fill="none" stroke="{color}" '
                f'stroke-width="{1.7 if compact else 2.3}" stroke-linecap="round" stroke-linejoin="round"/>')
    return _svg(svg + "</svg>", "ko-plot")


def cards(items):
    html = ""
    for key, title, value, unit, detail, values, color in items:
        spark = plot(values, color, key, compact=True) if len(values) > 1 else ""
        html += (f'<div class="ko-card" style="--accent:{color}"><div class="ko-kpi">{icon(key, color)}{escape(title)}</div>'
                 f'<div class="ko-number">{value}<small>{unit if value != "—" else ""}</small>'
                 f'<div class="ko-spark">{spark}</div></div><div class="ko-desc">{escape(detail)}</div></div>')
    st.html(f'<div class="ko-cards">{html}</div>')


def donut(counts):
    total = sum(counts.values())
    if not total:
        return
    offset, legend, arcs = 0, "", ""
    for level, color in COLORS.items():
        count = counts[level]
        size = count / total * 100
        if count:
            gap = min(.5, size / 5) if size < 100 else 0
            arcs += (f'<circle cx="100" cy="100" r="85" fill="none" stroke="{color}" stroke-width="25" '
                     f'pathLength="100" stroke-dasharray="{size-gap:.4f} 100" stroke-dashoffset="{-offset:.4f}" />')
        offset += size
        legend += (f'<div><i style="background:{color}"></i>{IMPACTS[level]}'
                   f'<b>{count}</b><span>{size:.0f}%</span></div>')
    ring = _svg(f'<svg viewBox="0 0 200 200">{arcs}</svg>')
    st.html(f'<div class="ko-donut"><div class="ko-ring">{ring}<div><strong>{total}</strong>전체 회차</div></div>'
            f'<div class="ko-legend">{legend}</div></div>')


def chart(values, labels, unit, title, *, threshold=None, color=BLUE):
    valid = [v for v in values if v is not None]
    if not valid:
        st.html('<div class="ko-empty">이 구간에는 수집된 표본이 없습니다.</div>')
        return
    top = max(max(valid), threshold or 0) or 1
    magnitude = 10 ** floor(log10(top / 4))
    step = ceil(top / 4 / magnitude) * magnitude
    if unit in ("개", "건"):
        step = ceil(step)
    elif unit == "%" and 80 < top <= 100:
        step = 25
    maximum = step * 4
    html = ""
    for i in range(5):
        html += f'<div class="ko-grid" style="bottom:{i*25}%"><span>{i*step:,g}</span></div>'
    if threshold:
        html += f'<div class="ko-limit" style="bottom:{100*threshold/maximum}%"></div>'
    html += plot(values, color, "trend", maximum=maximum)
    ticks = {round(i * (len(values) - 1) / 3) for i in range(4)} if len(values) == 10 else {0, len(values) - 1}
    for i, (v, label) in enumerate(zip(values, labels)):
        x = 100 * i / (len(values) - 1) if len(values) > 1 else 50
        if i in ticks or (len(values) > 10 and (i+1) % ceil(len(values)/5) == 0 and i < len(values)-3):
            html += f'<span class="ko-tick" style="left:{x:.3f}%">{escape(label)}</span>'
        value = fmt(v, 0 if unit in ("개", "건") else 2)
        text = f"{value} {unit}" if v is not None else "미수집"
        side = "right:9px" if x > 60 else "left:9px"
        hit_width = 100 / max(len(values) - 1, 1)
        if len(values) < 6:
            side = "left:50%;transform:translateX(-50%)"
            hit_width = min(hit_width, 8)
        dot = (f'<i style="bottom:{v/maximum*100:.2f}%;background:{color}"></i>' if v is not None else "")
        html += (f'<div class="ko-point" style="left:{x:.3f}%;width:{hit_width:.3f}%">'
                 f'{dot}<span style="{side}">{escape(label)}<b>{text}</b></span></div>')
    st.html(f'<div class="ko-trend"><div class="ko-axis">{unit}</div><div class="ko-chart" role="img" '
            f'aria-label="{escape(title)} · 최댓값 {max(valid):,.2f} {unit}">{html}</div></div>')
