"""Read-only view of evaluation telemetry. Keep raw probes separate from Prometheus."""
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo

from kubeops_copilot.detection import experiment_impact
from kubeops_copilot.scenarios import EKS_NAMES

KST = ZoneInfo("Asia/Seoul")


def local_time(value, fmt="%H:%M:%S"):
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(value).astimezone(KST).strftime(fmt)
    except (ValueError, TypeError):
        return "—"


def group_reports(rows):
    reports = defaultdict(list)
    for row in rows:
        reports[row["report"]].append(row)
    # Newest complete campaign first. Keep the latest individual retests available.
    return dict(sorted(reports.items(), key=lambda item: (len(item[1]) == 100, item[0]), reverse=True))


def number(value, scale=1):
    if isinstance(value, (int, float)) and isfinite(value):
        return value * scale
    return None


def observation(row, index):
    probes = row.get("probes") or []
    sample = row.get("injected") or {}
    count = sum(p["count"] for p in probes)
    failed = sum(p["failed"] for p in probes)
    p95 = [number(p.get("p95_ms")) for p in probes]
    level, reason = experiment_impact(row)
    at = (probes[0].get("at") if probes else None) or row.get("baseline_at")
    return dict(
        trial=row.get("trial") or index, time=local_time(at), case=EKS_NAMES.get(row["case"], row["case"]),
        level=level, reason=reason, route=row.get("model_route"), truth=row.get("truth", "unknown"),
        requests=count, failed=failed, failure=100 * failed / count if count else None,
        latency=max((v for v in p95 if v is not None), default=None),
        rps=number(sample.get("rps")), cpu=number(sample.get("cpu_util"), 100),
        errors=number(sample.get("error_ratio"), 100), prom_latency=number(sample.get("p95_ms")),
        ready=number(sample.get("ready")), desired=number(sample.get("desired")), endpoints=number(sample.get("endpoints")),
    )


def summary(events):
    total = sum(e["requests"] for e in events)
    failed = sum(e["failed"] for e in events)
    known = [e for e in events if e["truth"] in ("incident", "normal")]
    return dict(total=total, failed=failed, success=100 * (total - failed) / total if total else None,
                incidents=sum(e["truth"] == "incident" for e in known) if known else None,
                known=len(known), levels=Counter(e["level"] for e in events))


def average(values):
    valid = [v for v in values if v is not None]
    return sum(valid) / len(valid) if valid else None
