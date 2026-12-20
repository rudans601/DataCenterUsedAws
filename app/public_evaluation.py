"""Read-only views of the published CSV when no local EKS reports are available."""
from collections import Counter

import pandas as pd
import streamlit as st

from app.console_style import BLUE, PURPLE, RED, TEAL, cards, chart, donut, heading
from kubeops_copilot.config import ROOT
from kubeops_copilot.triage import IMPACTS

CSV = ROOT / "docs/evaluations/eks-100-2026-11-24.csv"
AXES = {
    "서비스": ["정상", "장애"],
    "위험 등급": ["정상", "주의", "장애", "중대 장애"],
    "처리 방식": ["자동 관찰", "사람 직접 처리", "운영자 승인 후 실행"],
}


def decisions(frame, axis):
    pairs = frame[f"{axis}: 기준 → 판정"].str.split(" → ", n=1, expand=True)
    pairs.columns = ["기준", "판정"]
    return pairs


def matrix(frame, axis):
    pairs = decisions(frame, axis)
    labels = AXES[axis]
    table = pd.crosstab(pairs["기준"], pairs["판정"])
    return table.reindex(index=labels, columns=labels, fill_value=0)


def render_matrices():
    frame = pd.read_csv(CSV, keep_default_na=False)
    st.caption(f"2026.11.24 · 공개 평가 요약 · {len(frame)}회 · 원본 관측 파일이 없어 CSV의 판정 결과를 집계했습니다.")
    for axis in AXES:
        if axis != "서비스":
            st.subheader(f"{axis} 혼동행렬")
        table = matrix(frame, axis)
        total = int(table.values.sum())
        matched = int(table.values.trace())
        st.write(f"일치 {matched}/{total}건 · 기준 미확정 또는 미판정 {len(frame)-total}건 제외")
        st.dataframe(table.rename_axis("실제 기준 ↓ / 에이전트 판단 →").reset_index(), hide_index=True)


def render_home():
    frame = pd.read_csv(CSV, keep_default_na=False)
    truth = decisions(frame, "서비스")["기준"]
    levels = decisions(frame, "위험 등급")["기준"]
    keys = {label: key for key, label in IMPACTS.items()}
    counts = Counter(keys.get(label, "unknown") for label in levels)
    heading("운영 개요", f"2026.11.24 · 공개 평가 요약 · {frame['시나리오'].nunique()}개 시나리오 · {len(frame)}회 평가")
    incidents = truth.eq("장애")
    values = incidents.groupby(frame.index // 10).sum().tolist()
    cards([
        ("db", "평가 기록", len(frame), "회", "EKS · demo/api", [], BLUE),
        ("alert", "실측 장애", int(incidents.sum()), "건", "독립 HTTP 기준", values, RED),
        ("activity", "실측 정상", int(truth.eq("정상").sum()), "건", "독립 HTTP 기준", [], TEAL),
        ("traffic", "판정 미확정", int(truth.eq("미확정").sum()), "건", "탐지 집계에서 제외", [], PURPLE),
    ])
    with st.container(key="panels"):
        left, right = st.columns([1.75, 1])
        with left.container(key="trend"):
            st.html('<div class="ko-title">서비스 장애 추이</div><div class="ko-sub">10회씩 묶은 실측 장애 건수</div>')
            chart(values, [f"{i*10+1}~{i*10+10}회" for i in range(len(values))], "건", "서비스 장애", color=BLUE)
        with right.container(key="levels"):
            st.html('<div class="ko-title">위험 등급 분포</div><div class="ko-sub">독립 채점 기준 · 회차별 집계</div>')
            donut(counts)
    st.caption("공개 CSV에는 판정 결과만 포함됩니다. HTTP 표본과 지표가 있는 원본은 eval/results/에 넣고 새로고침하세요.")
    st.dataframe(frame, hide_index=True)
