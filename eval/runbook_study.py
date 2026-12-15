"""로컬 관측 보고서로 런북을 비교하거나 저장된 사건을 한 번씩 재판정한다."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.lab_lock import lab_lock
from eval.single_detection import save_report
from kubeops_copilot import llm, runbook_study as study
from kubeops_copilot.config import settings


def prepare(report, seeds, replay):
    if replay not in (None, "off", "v0"):
        raise ValueError("단일 재판정에는 off 또는 v0을 선택하세요.")
    cases, excluded = study.observations(report)
    if not replay and len(report["cases"]) != 100:
        raise ValueError("3단계 비교에는 100회 기록이 필요합니다. 개별 사건은 --replay off 또는 v0로 판정하세요.")
    if not replay and not seeds:
        raise ValueError("분할 시드를 하나 이상 지정하세요.")
    if len(set(seeds)) != len(seeds):
        raise ValueError("분할 시드가 중복됩니다.")
    folds = [] if replay else [{"seed": seed, **study.split(cases, seed)} for seed in seeds]
    return cases, excluded, folds


def run(source, seeds, *, replay=None, plan=False, output_dir=None):
    raw = source.read_bytes()
    cases, excluded, folds = prepare(json.loads(raw), seeds, replay)
    if not replay and any(case["tier"] == "unknown" for case in cases.values()):
        print("실측 등급 미확정 사건은 등급 정확도 분모에서 제외합니다.")
    v0 = (settings.knowledge_dir / "runbooks/v0/service-impact.md").read_text(encoding="utf-8")
    print(f"관측 {len(cases)}건 · 제외 {len(excluded)}건", flush=True)
    for fold in folds:
        for name in ("train", "validation"):
            tiers = Counter(cases[k]["tier"] for k in fold[name])
            print(f"시드 {fold['seed']} · {name} {len(fold[name])}건 · {dict(tiers)}", flush=True)
    if plan:
        return
    if not llm.is_configured():
        raise ValueError("모델 연결을 설정하세요. --plan은 모델 호출 없이 분할을 확인합니다.")

    metadata = {
        "version": "kind-study-v1", "source": source.name, "sha256": hashlib.sha256(raw).hexdigest(),
        "prompt": study.SYSTEM, "model": settings.llm_model, "provider": settings.llm_provider,
        "v0": v0, "guidance": study.GUIDANCE, "seeds": [] if replay else seeds, "replay": replay,
    }
    directory = output_dir or ROOT / "eval/comparisons"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"kind-study-{study.digest(metadata)[:20]}.json"
    with lab_lock(path.with_suffix(".lock")):
        result = {"metadata": metadata, "started": datetime.now().astimezone().isoformat(),
                  "excluded": excluded, "folds": folds}
        if path.exists():
            result = json.loads(path.read_text(encoding="utf-8"))
            if result["metadata"] != metadata or len(result["folds"]) != len(folds):
                raise ValueError("기존 비교 기록과 설정이 다릅니다.")
            for expected, stored in zip(folds, result["folds"]):
                if any(stored[k] != value for k, value in expected.items()):
                    raise ValueError("저장된 분할이 현재 사건 목록과 다릅니다.")

        def checkpoint():
            save_report(path, result)

        checkpoint()
        if replay:
            answers = result.setdefault("answers", {})
            study.evaluate_cases(cases, cases, "" if replay == "off" else v0, answers, checkpoint)
            result["scores"] = study.summary(list(answers.values()))
            print(replay, result["scores"])
        for fold in result["folds"]:
            study.compare(cases, fold, v0, checkpoint)
            for name, score in fold["scores"].items():
                print(f"{fold['seed']} · {study.VARIANTS[name]}", {k: v for k, v in score.items() if not isinstance(v, dict)})
        result.setdefault("finished", datetime.now().astimezone().isoformat())
        checkpoint()
    print("REPORT", path, flush=True)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="kind detection-*.json")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--seeds", nargs="+", type=int, default=[42], help="독립적으로 작성·검증할 분할 시드")
    mode.add_argument("--replay", choices=["off", "v0"], help="분할 없이 전체 저장 사건을 한 조건으로 재판정")
    parser.add_argument("--plan", action="store_true", help="입력과 분할만 점검")
    args = parser.parse_args()
    try:
        run(args.report, args.seeds, replay=args.replay, plan=args.plan)
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
