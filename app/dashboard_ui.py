"""Operator navigation, archived EKS telemetry and drill-downs."""
from html import escape
from math import ceil

import pandas as pd
import streamlit as st

from app.console_data import average, group_reports, local_time, observation, summary
from app.console_style import BLUE, ORANGE, PURPLE, RED, TEAL, brand, cards, chart, donut, fmt, heading, icon
from kubeops_copilot import team_inputs
from app import public_evaluation
from kubeops_copilot.detection import SLO_MS, report_rows
from kubeops_copilot.triage import IMPACTS, ROUTES

SHORT = {"observe": "자동 관찰", "handoff": "사람 인계", "approval": "승인 후 실행", "auto": "제한 자동 조치"}
METRICS = {
    "latency": ("HTTP 응답 시간", "ms", "회차별 관측 구간의 최대 p95", BLUE),
    "failure": ("HTTP 실패율", "%", "회차별 전체 대표 요청 중 실패 비율", RED),
    "rps": ("요청량", "req/s", "Prometheus · 초당 요청 수", BLUE),
    "cpu": ("CPU", "%", "Prometheus · CPU 한도 대비 사용률", PURPLE),
    "errors": ("5xx 오류율", "%", "Prometheus · 서버 오류 비율", ORANGE),
    "prom_latency": ("API 응답 시간", "ms", "Prometheus · API 응답 시간 p95", TEAL),
    "ready": ("Ready Pod", "개", "준비된 Pod", TEAL),
    "endpoints": ("엔드포인트", "개", "Service 연결 대상", BLUE),
    "desired": ("목표 Pod", "개", "Deployment 목표 복제본", PURPLE),
}


def go(page):
    st.session_state.page = page


def sidebar(eks, live, prom, grafana):
    page = st.session_state.setdefault("page", "home")
    menu = {
        "모니터링": [("home", "운영 개요", "space_dashboard"), ("cluster", "EKS · EC2 현황" if eks else "클러스터 현황", "dns"),
                    ("prom", "Prometheus", "monitoring"), ("grafana", "Grafana", "grid_view")],
        "진단 및 대응": [("team", "협업 진단", "group_work"), ("chat", "Copilot", "forum"),
                     ("actions", "티켓 및 조치", "confirmation_number"), ("history", "조치 이력", "history")],
        "실험 및 평가": [("lab", "상황 생성기", "science"), ("matrix", "혼동행렬", "table_chart")],
    }
    with st.sidebar:
        brand()
        cluster = "AWS 서울 · EKS" if eks else "로컬 · kind"
        name = "datacenterusedaws-lab" if eks else "kind-datacenterusedaws"
        st.html(f'<div class="ko-env"><b>{icon("cloud")}{cluster}</b>{name}</div>')
        for group, items in menu.items():
            st.html(f'<div class="ko-group">{group}</div>')
            for route, title, symbol in items:
                st.button(title, icon=f":material/{symbol}:", key=f"nav_{route}", width="stretch",
                          type="primary" if page == route else "tertiary", on_click=go, args=(route,))
        status = ""
        for label, ok in (("Kubernetes", live), ("Prometheus", prom), ("Grafana", grafana)):
            status += (f'<div><i class="{"up" if ok else ""}"></i>{label}'
                       f'<b>{"연결됨" if ok else "미연결"}</b></div>')
        st.html(f'<div class="ko-status">{status}</div>')
    return page


@st.cache_resource(max_entries=2, show_spinner=False)
def _archive(directory, env, files):
    # Read-only, shared per server. The signature includes mtime so completed trials appear on refresh.
    return group_reports(report_rows(directory, environment=env))


def archive(directory, env):
    signature = [(p.name, p.stat().st_mtime_ns) for p in sorted(directory.glob("detection-*.json"))]
    return _archive(directory, env, signature)


def toolbar(env, reports, live, refresh):
    def label(key):
        if key == "now":
            return "실시간 모니터링"
        rows = reports[key]
        return local_time(rows[0]["started"], "%Y.%m.%d  %H:%M:%S") + f"  ·  {len(rows)}회"

    options = (["now"] if live else []) + list(reports)
    selected = st.session_state.get("dataset")
    if selected not in options:
        selected = options[0] if options else None
    with st.container(horizontal=True, vertical_alignment="center", key="toolbar", gap="small"):
        crumb = st.empty()
        if options:
            selected = st.selectbox("데이터 출처", options, index=options.index(selected), format_func=label,
                                    label_visibility="collapsed", width=268, key="ko_data")
            st.session_state.dataset = selected
        st.button("", icon=":material/refresh:", key="ko_refresh", help="연결 상태와 기록 새로고침", on_click=refresh)
        marker = '<i class="up"></i>실시간' if selected == "now" else '<i></i>저장 기록'
        crumb.html(f'<div class="ko-crumb">{icon("db")} {env.upper()} <em>/</em> demo <em>/</em> api'
                   f'<span>{marker}</span></div>')
    return selected


def empty_archive(env, page):
    if env == "eks" and page == "home" and public_evaluation.CSV.is_file():
        public_evaluation.render_home()
        return
    heading({"cluster": "EKS · EC2 현황", "prom": "Prometheus", "grafana": "Grafana"}.get(page, "운영 개요"))
    st.info("표시할 관측 기록이 없습니다. 협업 진단에서 예시 사건이나 평가 파일을 열 수 있습니다.")
    st.button("협업 진단 열기", on_click=go, args=("team",))


def archive_cards(events):
    stats = summary(events)
    chunks = [events[i:i+5] for i in range(0, len(events), 5)]
    snapshots = [summary(group) for group in chunks]
    def signal(key):
        return [average([e[key] for e in group]) for group in chunks]

    def samples(key):
        return f"Prometheus · {sum(e[key] is not None for e in events)}회 수집"

    cards([
        ("activity", "HTTP 성공률", fmt(stats["success"]), "%", f'요청 {stats["total"]:,}건 중 실패 {stats["failed"]:,}건',
         [s["success"] for s in snapshots], TEAL),
        ("alert", "실측 장애", fmt(stats["incidents"], 0), "건",
         f'판정 가능 {stats["known"]}회 · 미확정 {len(events)-stats["known"]}회', [s["incidents"] for s in snapshots], RED),
        ("traffic", "평균 요청량", fmt(average([e["rps"] for e in events])), "req/s", samples("rps"), signal("rps"), BLUE),
        ("cpu", "평균 CPU 사용률", fmt(average([e["cpu"] for e in events])), "%", samples("cpu"), signal("cpu"), PURPLE),
    ])


def trends(events, keys, *, scope="home"):
    titles = {"home": "서비스 추이", "prom": "Prometheus 지표", "cluster": "워크로드 상태"}
    with st.container(key="trend" if scope == "home" else "prom", gap="small"):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.html(f'<div class="ko-title">{titles[scope]}</div>')
            key = st.segmented_control("표시 지표", keys, default=keys[0], key=f"ko_metric_{scope}", required=True,
                                       format_func=lambda k: {"latency": "응답 시간", "failure": "실패율"}.get(k, METRICS[k][0]),
                                       label_visibility="collapsed")
        title, unit, desc, color = METRICS[key]
        values = [e[key] for e in events]
        n = sum(v is not None for v in values)
        limit = f'<span class="ko-threshold">기준 {SLO_MS} ms</span>' if key == "latency" else ""
        st.html(f'<div class="ko-sub"><i style="background:{color}"></i>{desc} · {n}/{len(events)}회{limit}</div>')
        chart(values, [f'{e["trial"]}회' for e in events], unit, title,
              threshold=SLO_MS if key == "latency" else None, color=color)


def _to_team(row, name):
    st.session_state.archive_case = (name, row)
    st.session_state.team_source = "선택한 기록"
    go("team")


@st.dialog("사건 상세", width="large")
def details(row, event):
    name = f'{local_time(row["started"], "%Y.%m.%d")} · {event["trial"]}회차 · {event["case"]}'
    st.subheader(name)
    st.caption(f'관측 시각 {event["time"]} KST · 사건 시드 {row["seed"]}')
    if row.get("measurement_status") == "timeout":
        st.warning("측정 시간 초과로 최종 판정이 없습니다. 종료 전까지 수집한 HTTP 표본만 표시합니다.")
    if row.get("mode"):
        st.caption("EKS 앱 HTTP 실측과 시드로 생성한 제어 영역 기록을 결합한 사건입니다.")
    a, b, c = st.columns(3)
    a.metric("독립 등급", IMPACTS[event["level"]])
    b.metric("에이전트 등급", IMPACTS.get(row.get("model_impact"), "미판정"))
    c.metric("제안한 대응", SHORT.get(event["route"], "미판정"))
    st.markdown("**판정 근거**")
    st.write(event["reason"])
    if row.get("root_cause"):
        st.markdown("**에이전트 분석**")
        st.text(row["root_cause"])
    reference = row.get("reference") or {}
    if reference.get("route"):
        st.caption(f'처리 기준 · {ROUTES.get(reference["route"], "미확정")}　{reference.get("reason", "")}')
    if row.get("probes"):
        with st.expander(f'HTTP 관측 · {event["requests"]}건 중 {event["failed"]}건 실패'):
            st.dataframe([{"시각 (KST)": local_time(p.get("at")), "요청": p["count"], "실패": p["failed"],
                           "p95 (ms)": p["p95_ms"]} for p in row["probes"]], hide_index=True)
    with st.expander("관측 자료와 런북 근거"):
        st.json({k: row[k] for k in ("injected", "evidence", "citation", "citation_source") if k in row}, expanded=False)
    try:
        team_inputs.prepare(row)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        st.info("관측 근거가 부족해 이 사건은 재진단할 수 없습니다.")
    else:
        if st.button("협업 진단에서 열기", type="primary", icon=":material/arrow_forward:",
                     on_click=_to_team, args=(row, name)):
            st.rerun()
        st.caption("관측 자료를 불러옵니다. 모델은 진단을 요청할 때만 호출합니다.")


def feed(rows, events):
    with st.container(key="feed", gap=None):
        with st.container(horizontal=True, vertical_alignment="center"):
            label = st.empty()
            level = st.selectbox("위험 등급", ["전체", *IMPACTS], width=140, label_visibility="collapsed",
                                 format_func=lambda value: IMPACTS.get(value, "전체 등급"), key="level_filter")
            order = st.selectbox("정렬 기준", ["최신 회차순", "위험도순", "응답 지연순"], width=138,
                                 label_visibility="collapsed", key="event_order")
        pairs = [(r, e) for r, e in zip(rows, events) if level in ("전체", e["level"])]
        pairs.reverse()
        if order == "위험도순":
            pairs.sort(key=lambda p: ("critical", "degraded", "warning", "unknown", "healthy").index(p[1]["level"]))
        elif order == "응답 지연순":
            pairs.sort(key=lambda p: p[1]["latency"] if p[1]["latency"] is not None else -1, reverse=True)
        label.html(f'<div class="ko-title">사건 기록　<small style="color:#72829a">{len(pairs)}건</small></div>')
        if not pairs:
            st.info("선택한 등급의 기록이 없습니다.")
            return
        page_key = (rows[0]["report"], level, order)
        if page_key != st.session_state.get("feed_filter"):
            st.session_state.update(feed_filter=page_key, feed_page=0)
        pages = ceil(len(pairs) / 8)
        page = min(st.session_state.get("feed_page", 0), pages-1)
        a, b = st.columns([12, 1], gap=None)
        a.html('<div class="ko-row head"><span>회차</span><span>상황</span><span>실제 등급</span>'
               '<span>실패율</span><span>최대 p95</span><span>제안한 대응</span><span>시각 (KST)</span></div>')
        b.html("<span></span>")
        for row, e in pairs[page*8:page*8+8]:
            a, b = st.columns([12, 1], gap=None, vertical_alignment="center")
            failure = f'{e["failure"]:.1f}%' if e["failure"] is not None else "—"
            delay = f'{e["latency"]:,.1f} ms' if e["latency"] is not None else "—"
            a.html(f'<div class="ko-row"><span>#{int(e["trial"]):02d}</span><b>{escape(e["case"])}</b>'
                   f'<div class="ko-pill {e["level"]}"><i></i>{IMPACTS[e["level"]]}</div>'
                   f'<span>{failure}</span><span>{delay}</span><span>{SHORT.get(e["route"], "미판정")}</span>'
                   f'<span>{e["time"]}</span></div>')
            if b.button(f'{e["trial"]}회차 사건 상세', key=f'case_{e["trial"]}', icon=":material/chevron_right:", type="tertiary",
                        help=f'{e["trial"]}회차 사건 상세'):
                details(row, e)
        if pages > 1:
            with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
                st.caption(f"{page+1} / {pages} 페이지")
                st.button("이전", disabled=not page, on_click=st.session_state.update, kwargs={"feed_page": page-1})
                st.button("다음", disabled=page+1 == pages, on_click=st.session_state.update, kwargs={"feed_page": page+1})


def render_archive(rows, page):
    events = [observation(row, i) for i, row in enumerate(rows, 1)]
    if page == "cluster":
        heading("EKS · EC2 현황", "실험 당시의 demo/api 상태입니다. EC2 워커 정보는 전용 클러스터 연결 후 조회할 수 있습니다.")
        trends(events, ["ready", "desired", "endpoints"], scope="cluster")
        samples = [{"회차": e["trial"], "상황": e["case"], "목표 Pod": e["desired"], "Ready Pod": e["ready"],
                    "연결 대상": e["endpoints"], "시각 (KST)": e["time"]} for e in events]
        only = st.toggle("준비된 Pod가 부족하거나 연결 대상이 없는 회차만 표시")
        if only:
            samples = [s for s in samples if s["연결 대상"] == 0 or
                       (s["Ready Pod"] is not None and s["목표 Pod"] is not None and s["Ready Pod"] < s["목표 Pod"])]
        if samples:
            st.dataframe(samples, hide_index=True)
        else:
            st.info("해당하는 회차가 없습니다.")
        return
    if page == "prom":
        heading("Prometheus", "실험 중 저장한 시점별 지표입니다. 수집하지 못한 회차는 비워 두었습니다.")
        trends(events, ["rps", "cpu", "errors", "prom_latency"], scope="prom")
        st.dataframe([{"회차": e["trial"], "상황": e["case"], "요청량 (req/s)": e["rps"], "한도 대비 CPU (%)": e["cpu"],
                       "5xx (%)": e["errors"], "p95 (ms)": e["prom_latency"]} for e in events], hide_index=True)
        return
    if page == "grafana":
        heading("Grafana", "Grafana 미연결 · 아래는 저장된 관측값을 패널별로 정리한 화면입니다.")
        for pair in (("prom_latency", "errors"), ("rps", "ready")):
            for col, key in zip(st.columns(2), pair):
                with col.container(key=f"panel_{key}"):
                    title, unit, desc, color = METRICS[key]
                    st.html(f'<div class="ko-title">{title}</div><div class="ko-sub">{desc}</div>')
                    chart([e[key] for e in events], [f'{e["trial"]}회' for e in events], unit, title, color=color)
        return
    n = sum(bool(row.get("mode")) for row in rows)
    desc = f'{len(set(e["case"] for e in events))}개 시나리오 · {len(rows)}회 평가'
    if n:
        desc += f" · 제어 영역 로그 재생 {n}회 포함"
    heading("운영 개요", desc)
    archive_cards(events)
    with st.container(key="panels"):
        left, right = st.columns([1.75, 1])
        with left:
            trends(events, ["latency", "failure", "rps", "cpu"])
        with right.container(key="levels"):
            st.html('<div class="ko-title">위험 등급 분포</div><div class="ko-sub">독립 채점 기준 · 회차별 집계</div>')
            donut(summary(events)["levels"])
    feed(rows, events)
    with st.expander("데이터 출처와 집계 기준"):
        st.text(rows[0]["report"])
        st.write("HTTP 성공률은 수집된 최초 대표 요청 전체(미완료 회차의 표본 포함)에서 성공한 비율입니다. 실측 장애는 HTTP 기준을 넘긴 회차 수입니다. "
                 "한 구간이라도 실패율 5% 또는 p95 300ms를 초과하면 장애가 됩니다. 평균 요청량과 CPU는 수집된 회차별 값의 단순 평균입니다. "
                 "카드의 작은 그래프는 5회씩 묶은 추이입니다. 회차 간 경과 시간은 서로 다릅니다.")
        st.write("제안한 대응은 당시 에이전트가 선택한 처리 방식입니다. 실제 조치 여부는 조치 이력에서 확인하세요.")
