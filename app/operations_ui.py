"""Live Prometheus telemetry and the provisioned Grafana dashboard."""
import json
import os
import time
from datetime import datetime

import requests
import streamlit as st

from app.console_data import KST, number
from app.console_style import BLUE, PURPLE, RED, TEAL, cards, chart, fmt, heading
from app.detection_ui import dashboard_period, dashboard_url
from kubeops_copilot import metrics, k8s_tools
from kubeops_copilot.config import ROOT, settings
from kubeops_copilot.detection import report_rows
from kubeops_copilot.scenarios import EKS_NAMES as NAMES

DASHBOARD = ROOT / "k8s/monitoring/demo-api.json"
PERIODS = {"15분": 15, "30분": 30, "1시간": 60, "6시간": 360}
UNITS = {"reqps": "req/s", "percentunit": "%", "ms": "ms"}


def grafana_up():
    if not dashboard_url():
        return False
    try:
        base = dashboard_url().split("/d/")[0]
        return requests.get(f"{base}/api/health", timeout=2).json().get("database") == "ok"
    except (requests.RequestException, ValueError, AttributeError):
        return False


def panels():
    return json.loads(DASHBOARD.read_bytes())["panels"]


def queries():
    st.subheader("Grafana 패널과 PromQL")
    st.caption("demo/api 대시보드에 설정된 Prometheus 조회식입니다.")
    for panel in panels():
        with st.expander(panel["title"]):
            for query in panel["targets"]:
                st.caption(query.get("legendFormat", ""))
                st.code(query["expr"], language="promql", wrap_lines=True)
    st.download_button("대시보드 JSON 저장", DASHBOARD.read_bytes(), "demo-api.json", "application/json")


@st.fragment(run_every="30s")
def live(prom_only=False):
    now = int(time.time())
    heading("Prometheus" if prom_only else "운영 개요",
            f'demo/api · {datetime.fromtimestamp(now, KST):%H:%M:%S} KST 조회 · 30초마다 갱신')
    if not prom_only:
        m = metrics.deployment_metrics("demo", "api")
        cards([("traffic", "요청량", fmt(m["rps"]), "req/s", "최근 2분", [], BLUE),
               ("activity", "API 응답 시간", fmt(m["p95_ms"]), "ms", "최근 2분 · p95", [], TEAL),
               ("alert", "5xx 오류율", fmt(number(m["error_ratio"], 100)), "%", "최근 2분", [], RED),
               ("cpu", "CPU 사용률", fmt(number(m["cpu_util"], 100)), "%", "설정한 CPU 한도 대비", [], PURPLE)])
    with st.container(key="prom"):
        choices = {p["title"]: p for p in panels() if p["fieldConfig"]["defaults"].get("unit") in UNITS}
        with st.container(horizontal=True, vertical_alignment="center"):
            title = st.selectbox("Prometheus 지표", list(choices), label_visibility="collapsed", width=232)
            period = st.segmented_control("조회 시간", list(PERIODS), default="30분", required=True, label_visibility="collapsed")
        panel = choices[title]
        expr = panel["targets"][0]["expr"]
        unit = UNITS[panel["fieldConfig"]["defaults"]["unit"]]
        minutes = PERIODS[period]
        points = metrics.range_series(expr, now, minutes, max(15, minutes // 2))
        chart([number(v, 100 if unit == "%" else 1) for _, v in points],
              [datetime.fromtimestamp(t, KST).strftime("%H:%M") for t, _ in points], unit, title)
        if prom_only:
            st.code(expr, language="promql", wrap_lines=True)
            st.link_button("Prometheus 열기", settings.prometheus_url)
    if not prom_only:
        with st.container(key="events"):
            st.subheader("Kubernetes 이벤트 · 최근 15분")
            try:
                events = k8s_tools.recent_events("demo")
                if events:
                    st.dataframe([{"유형": e["type"], "대상": e["object"], "사유": e["reason"], "메시지": e["message"],
                                   "횟수": e["count"], "경과": e["age"]} for e in events], hide_index=True)
                else:
                    st.caption("최근 이벤트가 없습니다.")
            except Exception:
                st.warning("Kubernetes 이벤트를 조회하지 못했습니다. 클러스터 연결을 확인하세요.")


@st.fragment
def render(directory):
    base = dashboard_url()
    heading("Grafana", "demo/api · Prometheus 데이터 소스")
    periods = {f"최근 {t}": f"from=now-{m}m&to=now&refresh=15s" for t, m in PERIODS.items()}
    active_env = "eks" if os.getenv("KUBEOPS_EKS_LAB") == "1" else "kind"
    for row in report_rows(directory, environment=active_env):
        period = dashboard_period(row)
        if period:
            start, _, query = period
            label = f"{start:%Y-%m-%d %H:%M:%S} · {NAMES[row['case']]} · 시드 {row['seed']}"
            periods[label] = query
    with st.container(horizontal=True, vertical_alignment="center"):
        choice = st.selectbox("표시할 시간대", list(periods), index=1, label_visibility="collapsed")
        url = f"{base}?{periods[choice]}"
        st.link_button("Grafana 열기", url)
    if hasattr(st, "iframe"):
        st.iframe(url + "&kiosk&theme=light", height=780)
    else:
        import streamlit.components.v1 as components
        components.iframe(url + "&kiosk&theme=light", height=780, scrolling=True)
    queries()
