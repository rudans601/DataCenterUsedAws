"""Read-only incident review for saved observations and the live operations console."""
import hashlib
import json
from datetime import datetime

import streamlit as st
from langgraph.store.memory import InMemoryStore

from app.console_style import heading
from kubeops_copilot import llm, team, team_inputs
from kubeops_copilot.config import settings
from kubeops_copilot.detection import LABELS
from kubeops_copilot.triage import IMPACTS

ROUTES = {"observe": "추가 관찰", "approval": "승인 검토", "handoff": "사람 인계"}
ACTIONS = {"observe": "추가 관찰", "restart": "재시작", "rollback": "롤백", "handoff": "담당자 확인"}


def _select(live):
    choices = ["예시 사건", "평가 파일"] + (["클러스터 조회"] if live else [])
    if "archive_case" in st.session_state:
        choices.insert(0, "선택한 기록")
    source = st.radio("자료 출처", choices, horizontal=True, key="team_source")
    if source == "선택한 기록":
        name, row = st.session_state.archive_case
        st.write(name)
        return name, row
    if source == "예시 사건":
        name = st.selectbox("상황", list(team_inputs.EXAMPLES))
        st.caption("시연용으로 구성한 가상 관측값입니다. 실제 평가 기록에 합산하지 않습니다.")
        return name, team_inputs.example(name)
    if source == "평가 파일":
        file = st.file_uploader("detection-*.json 또는 사건 JSON · 최대 20MB", type=["json"], key="team_file")
        if file is None:
            return None
        if file.size > 20_000_000:
            st.warning("20MB 이하의 JSON 파일을 사용하세요.")
            return None
        rows = team_inputs.reports(file.getvalue())
        number = st.number_input("회차 순번", min_value=1, max_value=len(rows), value=1, step=1)
        return f"평가 파일 · {number}번째 사건", rows[number-1]
    if st.button("demo/api 현재 상태 수집", key="team_live"):
        from kubeops_copilot import k8s_tools
        st.session_state.pop("team_live_case", None)
        book = k8s_tools.EvidenceBook()
        k8s_tools.collect_evidence("demo", ["api"], book)
        st.session_state.team_live_case = (datetime.now().astimezone().isoformat(timespec="seconds"),
            {"evidence": [e.to_dict() for e in book.items], "measurement_status": "complete"})
    snapshot = st.session_state.get("team_live_case")
    if snapshot:
        st.caption(f"수집 시각 {snapshot[0]} · 다시 수집할 때까지 같은 관측값을 사용합니다.")
    return snapshot


def _show(result):
    diagnosis, response = result["diagnosis"], result["response"]
    with st.container(border=True):
        st.text(result["question"])
        a, b, c = st.columns(3)
        a.metric("위험 등급", IMPACTS[diagnosis["impact"]])
        b.metric("처리 방식", ROUTES[response["route"]])
        c.metric("권장 조치", ACTIONS[response["action"]])
        st.markdown("**운영자 답변**")
        st.text(response["answer"])
        st.markdown("**진단 근거 · " + ", ".join(diagnosis["evidence_ids"]) + "**")
        st.text(diagnosis["cause"])
        for i, step in enumerate(response["checks"], 1):
            st.text(f"{i}. {step}")
        with st.expander("관측 보고 · 런북 원문 · 검토 결과"):
            st.text(result["observation"]["facts"])
            st.text("추가로 필요한 정보 · " + result["observation"]["missing"])
            st.caption(f"{diagnosis['doc_id']} · {result['source']} · {result['revision']}")
            st.text(diagnosis["quote"])
            st.text("검토 의견 · " + result["review"]["reason"])
            st.dataframe([{"담당": team.ROLES[t["role"]], "호출 도구": t["tool"], "단계 내 순서": t["step"]}
                          for t in result["trace"]], hide_index=True)
        st.download_button("인계 보고서 저장", json.dumps(result, ensure_ascii=False, indent=2),
                           file_name="incident-review.json", mime="application/json", key="team_download")


def render(live=False):
    heading("협업 진단", "관측 → 진단 → 대응 → 독립 검토　·　읽기 전용")
    try:
        with st.container(key="source"):
            selected = _select(live)
        if not selected:
            return
        name, row = selected
        evidence, stats = team_inputs.prepare(row)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        st.warning("완료된 사건의 관측 자료와 HTTP 표본을 확인하세요. 예시 JSON과 같은 형식을 사용해 주세요.")
        return
    except Exception as exc:
        st.error(f"관측 자료를 가져오지 못했습니다. 연결 상태를 확인하세요. ({type(exc).__name__})")
        return

    key = hashlib.sha256(json.dumps([name, evidence], sort_keys=True).encode()).hexdigest()
    reset = st.button("대화 초기화", key="team_reset")
    if reset or key != st.session_state.get("team_case"):
        st.session_state.update(team_case=key, team_memory=InMemoryStore(), team_results=[])
    with st.container(key="team_probes"):
        st.subheader("대표 HTTP 관측")
        a, b, c, d = st.columns(4)
        a.metric("요청", f"{stats['count']}건" if stats["count"] else "—")
        b.metric("실패", f"{stats['failed']}건" if stats["count"] else "—")
        c.metric("구간별 p95 최댓값", f"{stats['p95']:g} ms" if stats["p95"] is not None else "—")
        d.metric("규칙 기반 탐지", LABELS[stats["label"]])
        st.caption("한 묶음에서 실패율 5% 또는 p95 300ms를 초과하면 장애로 표시합니다. 이 결과는 모델에 전달하지 않습니다.")
    with st.expander(f"모델에 제공할 관측 자료 {len(evidence)}건", expanded=not llm.is_configured()):
        for item in evidence:
            st.text(f"{item['id']}  {item['title']}\n{item['detail']}")
        if st.session_state.team_source == "예시 사건":
            st.download_button("예시 JSON 내려받기", json.dumps(row, ensure_ascii=False, indent=2),
                               file_name="example.json", mime="application/json")
    if not llm.is_configured():
        st.info("AI 검토를 사용하려면 .env에 OpenAI 또는 Azure OpenAI의 채팅·임베딩 설정을 입력하고 다시 시작하세요.")
        return
    st.subheader("운영팀에 질문")
    st.caption(f"{settings.llm_model} · 최근 3회 대화를 기억합니다. 질문과 자료를 모델에 보냅니다. 질문당 보통 8회, 최대 24회 채팅을 요청하며 임베딩과 함께 비용이 발생할 수 있습니다. 민감한 내용은 제거해 주세요.")
    with st.form("team_ask", clear_on_submit=True):
        question = st.text_input("질문", max_chars=600, placeholder="서비스에 영향이 있어? 우선 확인할 근거와 다음 조치를 알려줘.")
        submitted = st.form_submit_button("후속 질문 보내기" if st.session_state.team_results else "사건 분석", type="primary")
    if submitted:
        question = question.strip() or "서비스 영향과 원인을 구분하고 다음 조치와 확인할 지표를 알려줘."
        try:
            with st.status("에이전트 협업 중", expanded=True) as status:
                result = team.investigate(question, evidence, st.session_state.team_memory,
                                          progress=lambda role: status.write(f"{role} 담당 검토 중"))
                status.update(label="검토 완료", state="complete", expanded=False)
            result["case"] = name
            st.session_state.team_results = [result, *st.session_state.team_results[:2]]
        except team.ReviewError as exc:
            st.warning(f"{exc} 검증되지 않은 제안은 표시하지 않습니다.")
        except Exception as exc:
            st.error(f"검토가 중단됐습니다. 모델의 도구 호출 지원과 임베딩 설정을 확인하세요. ({type(exc).__name__})")
    results = st.session_state.team_results
    if results:
        _show(results[0])
        if len(results) > 1:
            with st.expander("이전 질문과 답변"):
                for prior in results[1:]:
                    st.text(prior["question"])
                    st.text(prior["response"]["answer"])
