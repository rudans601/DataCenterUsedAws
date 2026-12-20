"""Allowlist the same observation fields for examples, uploaded reports and live data."""
import json
import math
import re

from .detection import ground_truth
from .runbook_study import initial_evidence

EXAMPLES = {
    "배포 직후 요청 실패": (
        [([503] * 4, 16), ([503] * 4, 21)],
        [("pods", "Pod 준비 상태", "api Running, Ready=False. Service Ready endpoints=0"),
         ("events", "현재 경고", "[Warning] Unhealthy Readiness probe failed: HTTP 404 GET /ready"),
         ("rollout", "배포 이력", "Recreate. rev 8 /ready, rev 7 /readyz. 직전 버전의 정상 HTTP 기록 없음.")]),
    "새 Pod 배치 대기": (
        [([200] * 4, 48), ([200] * 4, 63)],
        [("deployment", "복제본", "desired=3, Ready=2, 새 Pod 1개 Pending, nodeName 미지정"),
         ("events", "최근 2분간 4회", "[Warning] FailedScheduling 0/2 nodes are available: Insufficient cpu"),
         ("capacity", "워커 예약 가능 CPU", "worker A 150m, worker B 90m, 새 Pod requests.cpu=500m")]),
    "점검 후 서비스 확인": (
        [([200] * 4, 44), ([200] * 4, 39)],
        [("deployment", "복제본", "desired=2, Ready=2, Available=2, Ready endpoints=2"),
         ("events", "점검 이력", "10분 전 워커 점검 종료. 현재 두 워커 모두 Ready, 활성 경고 없음.")]),
}

_SECRET = re.compile(r"(?i)(bearer\s+|(?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^\s,;]+|sk-[\w-]{12,}")


def example(name):
    batches, facts = EXAMPLES[name]
    return {"measurement_status": "complete", "probes": [
        {"count": len(codes), "failed": sum(c != 200 for c in codes), "p95_ms": delay}
        for codes, delay in batches],
        "evidence": [dict(id=f"E{i}", source=source, title=title, target="demo/api",
                          detail=detail, severity="info") for i, (source, title, detail) in enumerate(facts, 1)]}


def reports(raw):
    if len(raw) > 20_000_000:
        raise ValueError("20MB 이하의 파일을 선택하세요.")
    data = json.loads(raw)
    cases = data.get("cases", [data]) if isinstance(data, dict) else None
    if not isinstance(cases, list) or not 1 <= len(cases) <= 100 or not all(isinstance(c, dict) for c in cases):
        raise ValueError("평가 기록의 사건 목록을 확인하세요.")
    return cases


def prepare(row):
    if row.get("measurement_status") != "complete":
        raise ValueError("측정이 완료된 회차를 선택하세요.")
    items = row.get("evidence")
    if not isinstance(items, list) or not 1 <= len(items) <= 200:
        raise ValueError("관측 근거가 없거나 너무 많습니다.")
    evidence = []
    for i, item in enumerate(initial_evidence(row), 1):
        if not all(isinstance(v, str) for v in item.values()):
            raise ValueError("관측값은 문자열이어야 합니다.")
        clean = {k: _SECRET.sub("[가림]", v) for k, v in item.items()}
        evidence.append({**clean, "id": f"E{i}"})
    probes = []
    for p in row.get("probes", []):
        count, failed, delay = p["count"], p["failed"], p.get("p95_ms")
        if not (type(count) is int and type(failed) is int and 0 <= failed <= count and
                (delay is None or type(delay) in (int, float) and math.isfinite(delay) and delay >= 0)):
            raise ValueError("HTTP 표본이 올바르지 않습니다.")
        probes.append({"count": count, "failed": failed, "p95_ms": delay})
    if probes:
        evidence.append({"id": f"E{len(evidence)+1}", "target": "demo/api", "source": "probe",
                         "title": "대표 Service HTTP 묶음 · 시간순", "severity": "info",
                         "detail": json.dumps(probes)})
    if len(json.dumps(evidence, ensure_ascii=False)) > 80000:
        raise ValueError("관측 근거가 너무 큽니다. 구간을 나눠 주세요.")
    # This rule baseline stays in the UI. Only evidence is passed to the team.
    return evidence, {"count": sum(p["count"] for p in probes), "failed": sum(p["failed"] for p in probes),
                      "p95": max((p["p95_ms"] for p in probes if p["p95_ms"] is not None), default=None),
                      "label": ground_truth(probes)}
