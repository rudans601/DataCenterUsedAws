"""로컬에 저장한 관측 기록으로 검증 세트와 단일 조건 판정을 확인한다."""
from collections import Counter
import hashlib
import json
import os

import streamlit as st

from eval.runbook_study import prepare, run
from kubeops_copilot import llm
from kubeops_copilot.detection import LABELS
from kubeops_copilot.runbook_study import VARIANTS
from kubeops_copilot.triage import IMPACTS


def score_row(name, values):
    row = {"조건": VARIANTS[name]}
    for key, value in values.items():
        if isinstance(value, float):
            row[key] = f"{value:.1%}"
        elif not isinstance(value, dict):
            row[key] = value if value is not None else "계산 불가"
    return row


def preview(raw, seeds, replay):
    cases, excluded, folds = prepare(json.loads(raw), seeds, replay)
    if excluded:
        st.caption(f"제외 {len(excluded)}건 · " + " · ".join(
            f"{reason} {count}건" for reason, count in Counter(excluded.values()).items()))
    if not folds:
        st.caption(f"유효 사건 {len(cases)}건을 한 번씩 판정합니다. 3단계 비교는 100회 기록을 선택하세요.")
        return
    calls = sum(len(f["train"]) + 3 * len(f["validation"]) for f in folds)
    st.caption(f"유효 사건 {len(cases)}건을 실측 등급에 따라 70:30으로 나눕니다. 최대 {calls}회 모델 판정을 요청합니다.")
    with st.expander("실측 등급별 분할 미리보기"):
        rows = []
        for fold in folds:
            for group, label in (("train", "작성"), ("validation", "검증")):
                counts = Counter(cases[k]["tier"] for k in fold[group])
                rows.append({"시드": fold["seed"], "용도": label, "합계": len(fold[group]),
                             **{title: counts[key] for key, title in IMPACTS.items()}})
        st.dataframe(rows, hide_index=True)


def show_result(result):
    meta = result["metadata"]
    st.caption(f"{meta['source']} · {meta['model']} · 관측 제외 {len(result['excluded'])}건")
    if result["excluded"]:
        st.write(dict(Counter(result["excluded"].values())))
    if meta["replay"]:
        scores = {meta["replay"]: result["scores"]}
        answers = {meta["replay"]: result["answers"]}
    else:
        folds = {f["seed"]: f for f in result["folds"]}
        seed = st.selectbox("분할 시드", list(folds))
        fold = folds[seed]
        scores, answers = fold["scores"], fold["results"]
        st.caption(f"작성 {len(fold['train'])}건 · 검증 {len(fold['validation'])}건 · 아래 표는 검증 사건만 집계합니다.")
        with st.expander("개선 런북과 보강 근거"):
            st.text(fold["improved"])
            for rule, trials in fold["changes"].items():
                st.write(f"{rule} · 작성용 회차 {', '.join(map(str, trials))}")
            if not fold["changes"]:
                st.caption("작성용 사건에서 보강할 오판이 없어 v0을 그대로 사용했습니다.")
    st.dataframe([score_row(name, score) for name, score in scores.items()], hide_index=True)
    name = st.radio("판정 상세", list(scores), format_func=VARIANTS.get, horizontal=True)
    st.dataframe([{"실측 등급 ↓ / 예측 →": tier, **counts}
                  for tier, counts in scores[name]["등급 혼동행렬"].items()], hide_index=True)
    st.dataframe([{"회차": row["trial"], "HTTP 정답": LABELS[row["truth"]],
                   "모델 판정": LABELS[row["prediction"]], "실측 등급": IMPACTS[row["tier"]],
                   "모델 등급": IMPACTS[row["model_impact"]], "근거": row["reason"]}
                  for row in answers[name].values()], hide_index=True)


def render(directory, rows):
    reports = Counter(r["report"] for r in rows)
    if not reports:
        return
    with st.expander("저장된 관측 재판정 · 런북 비교"):
        selected = st.selectbox("로컬 관측 기록", list(reports), format_func=lambda p: f"{p} · {reports[p]}건")
        options = {"off": "런북 없음", "v0": "초기 v0"}
        if reports[selected] == 100:
            options = {"compare": "3단계 비교 · 없음 / v0 / 개선", **options}
        mode = st.radio("비교 방식", list(options), format_func=options.get, horizontal=True)
        seeds = [42]
        if mode == "compare":
            seed_text = st.text_input("분할 시드 (쉼표로 구분)", "42")
            try:
                seeds = [int(token.strip()) for token in seed_text.split(",")]
            except ValueError:
                seeds = []
                st.warning("분할 시드를 정수로 입력하세요.")
        replay = None if mode == "compare" else mode
        try:
            raw = (directory / selected).read_bytes()
            if seeds:
                preview(raw, seeds, replay)
        except (ValueError, OSError, KeyError) as exc:
            st.warning(str(exc))
            return
        local = os.getenv("KUBEOPS_LOCAL_LAB") == "1" and st.get_option("server.address") in {"127.0.0.1", "localhost", "::1"}
        if local and llm.is_configured():
            if st.button("최초 관측으로 판정 실행", disabled=not seeds):
                try:
                    with st.spinner("모델 판정 중 · 완료한 사건은 자동 저장됩니다."):
                        run(directory / selected, seeds, replay=replay)
                except (ValueError, OSError, KeyError) as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(f"판정 중단 ({type(exc).__name__}). 같은 설정으로 다시 실행하면 이어서 진행합니다.")
        else:
            st.caption("새 판정에는 로컬 실습 모드와 모델 연결이 필요합니다.")
        files = sorted((directory.parent / "comparisons").glob("kind-study-*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        results = {}
        source_digest = hashlib.sha256(raw).hexdigest()
        for path in files:
            try:
                record = json.loads(path.read_bytes())
            except (OSError, ValueError):
                st.warning(f"{path.name} 파일을 읽을 수 없습니다.")
                continue
            meta = record.get("metadata", {})
            if meta.get("source") == selected and meta.get("sha256") == source_digest and record.get("finished"):
                results[path.name] = record
        if results:
            chosen = st.selectbox("비교 기록", list(results), format_func=lambda p: results[p]["started"][:19] + " · " + p)
            show_result(results[chosen])
            st.download_button("비교 결과 JSON", json.dumps(results[chosen], ensure_ascii=False, indent=2),
                               file_name=chosen, mime="application/json")
