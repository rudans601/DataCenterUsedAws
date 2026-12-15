import io
import json
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from eval import runbook_study as cli, single_detection as runner
from eval.lab_lock import lab_lock
from kubeops_copilot import graph, runbook_study as study
from kubeops_copilot.campaign import DEFAULT_MIX, campaign_plan
from kubeops_copilot.scenarios import single_plan


def sample(i, tier):
    critical = tier == "critical"
    incident = critical or tier == "degraded"
    batch = {"count": 4, "failed": 4 if critical else int(incident), "p95_ms": 10}
    event = {"id": "E1", "source": "probe", "target": "demo/api", "severity": "info",
             "title": "대표 요청", "detail": json.dumps(batch), "reference": "SECRET"}
    return {
        "trial": i, "incident_id": f"event-{i}", "case": "SECRET", "target_tier": "SECRET",
        "measurement_status": "complete", "conditions": {"visibility": "all"},
        "tier_criteria": "current-http-v1", "probes": [batch, batch],
        "injected": {"api_code": 503 if critical else 200, "endpoints": 0 if critical else 2,
                     "ready": 2, "desired": 2, "rps": 10, "error_ratio": 0, "p95_ms": 10,
                     "warning_seen": tier == "warning"},
        "evidence": [event, {**event, "title": "재측정 SECRET"}], "initial_evidence_count": 1,
        "reference": {"route": "SECRET"}, "after_action": {"service": "SECRET"},
    }


def report():
    tiers = list(Counter(DEFAULT_MIX).elements())
    return {"environment": "kind", "campaign_mix": DEFAULT_MIX,
            "cases": [sample(i, tier) for i, tier in enumerate(tiers, 1)]}


class LocalStudyTests(unittest.TestCase):
    def test_local_scope(self):
        self.assertEqual(len(single_plan(42)), 14)
        self.assertIn("metrics-gap", {c["case"] for c in single_plan(42)})
        for seed in (42, 55, 100):
            cases = campaign_plan(seed)
            self.assertEqual(len(cases), 100)
            self.assertNotIn("metrics-gap", {c["case"] for c in cases})
            self.assertEqual({c["conditions"]["visibility"] for c in cases + single_plan(seed)}, {"all"})
        self.assertIn("metrics-gap", {c["case"] for c in campaign_plan(42, include_replay=True)})

    def test_full_log_and_request_evidence(self):
        def collect(ns, targets, book, *, all_pod_logs):
            self.assertTrue(all_pod_logs)
            book.add("logs", "api", "정상 Pod", "ready")
            book.add("metrics", "api", "지표", "p95")
            return {"metrics": {"api": {"rps": 22}}}
        snapshot = {}
        with patch.object(runner, "EKS_LAB", False), patch.object(runner.k8s_tools, "collect_evidence", collect):
            rows = runner.model_evidence("all", {"rps": 22, "truth": "SECRET"}, snapshot)
        self.assertEqual(snapshot["metrics"]["api"]["rps"], 22)
        self.assertEqual({r["source"] for r in rows}, {"logs", "metrics"})
        self.assertNotIn("SECRET", str(rows))

    def test_split_by_measured_tier_without_overlap(self):
        cases, skipped = study.observations(report())
        self.assertFalse(skipped)
        fold = study.split(cases, 42)
        self.assertEqual(fold, study.split(cases, 42))
        self.assertNotEqual(set(fold["validation"]), set(study.split(cases, 43)["validation"]))
        self.assertFalse(set(fold["train"]) & set(fold["validation"]))
        for part, size in (("train", 70), ("validation", 30)):
            self.assertEqual(len(fold[part]), size)
            self.assertEqual({cases[k]["tier"] for k in fold[part]}, set(DEFAULT_MIX))

    def test_preview_uses_valid_rows_and_does_not_require_a_model(self):
        data = report()
        data["cases"][0]["measurement_status"] = "timeout"
        data["cases"][1]["conditions"]["visibility"] = "no_request_metrics"
        cases, excluded, folds = cli.prepare(data, [42, 43, 44], None)
        self.assertEqual(len(cases), 98)
        self.assertEqual(len(excluded), 2)
        self.assertEqual(len(folds), 3)
        for fold in folds:
            self.assertEqual((len(fold["train"]), len(fold["validation"])), (69, 29))
            self.assertEqual(set(fold["train"] + fold["validation"]), set(cases))
        for seeds in ([], [42, 42]):
            with self.assertRaises(ValueError):
                cli.prepare(data, seeds, None)
        with tempfile.TemporaryDirectory() as temp, patch.object(cli.llm, "is_configured") as configured, \
                patch.object(study, "judge") as judge, redirect_stdout(io.StringIO()):
            source = Path(temp) / "sample.json"
            source.write_text(json.dumps(data), encoding="utf-8")
            cli.run(source, [42], plan=True, output_dir=Path(temp))
            configured.assert_not_called()
            judge.assert_not_called()
            self.assertEqual(list(Path(temp).iterdir()), [source])

    def test_improved_book_only_uses_rules_for_observed_errors(self):
        def result(trial, truth, prediction, tier, impact):
            return dict(trial=trial, truth=truth, prediction=prediction, tier=tier, model_impact=impact,
                        measurement_status="complete", prediction_status="complete", fixtures_only=False)
        correct = result(1, "normal", "normal", "healthy", "healthy")
        self.assertEqual(study.improve("v0", [correct]), ("v0", {}))
        book, changes = study.improve("v0", [
            correct, result(2, "incident", "normal", "degraded", "healthy"),
            result(3, "incident", "unknown", "critical", "unknown"),
            result(4, "normal", "incident", "warning", "warning"),
        ])
        self.assertEqual(changes, {"FN": [2], "degraded": [2], "held": [3], "critical": [3], "FP": [4]})
        for key, rule in study.GUIDANCE.items():
            self.assertEqual(rule in book, key in changes)

    def test_incomplete_and_legacy_inputs(self):
        data = report()
        rows = data["cases"]
        rows[0]["measurement_status"] = "timeout"
        rows[1]["conditions"]["visibility"] = "no_app_logs"
        rows[2]["case"] = "metrics-gap"
        del rows[3]["initial_evidence_count"]
        cases, skipped = study.observations(data)
        self.assertEqual(len(skipped), 3)
        self.assertEqual(len(cases["event-4"]["evidence"]), 1)
        self.assertNotIn("SECRET", str(cases))
        with self.assertRaises(ValueError):
            study.observations({**data, "environment": "eks"})
        rows[1]["incident_id"] = rows[0]["incident_id"]
        with self.assertRaises(ValueError):
            study.observations(data)

    def test_three_variants_repeat_and_resume_without_actions_or_labels(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli.llm, "is_configured", return_value=True), \
                patch.object(study, "chat_model") as model, patch.object(graph, "execute") as execute, \
                patch.object(graph, "retrieve") as retrieve, redirect_stdout(io.StringIO()):
            folder = Path(temp)
            source = folder / "input.json"
            source.write_text(json.dumps(report()), encoding="utf-8")
            before = source.read_bytes()
            invoke = model.return_value.with_structured_output.return_value.invoke
            verdict = study.Verdict(service_detection="normal", impact="healthy", reason="E1")
            invoke.side_effect = [verdict, RuntimeError("interrupted")]
            with self.assertRaises(RuntimeError):
                cli.run(source, [42, 43], output_dir=folder)
            invoke.side_effect = None
            invoke.return_value = verdict
            path = cli.run(source, [42, 43], output_dir=folder)
            result = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(invoke.call_count, 321)
            self.assertEqual(len(result["folds"]), 2)
            for fold in result["folds"]:
                self.assertEqual(set(fold["training"]), set(fold["train"]))
                self.assertIn("FN", fold["changes"])
                training_trials = {r["trial"] for r in fold["training"].values()}
                for trials in fold["changes"].values():
                    self.assertLessEqual(set(trials), training_trials)
                for name in study.VARIANTS:
                    self.assertEqual(set(fold["results"][name]), set(fold["validation"]))
                    self.assertEqual(fold["scores"][name]["건수"], 30)
                for key in fold["validation"]:
                    self.assertEqual(len({v[key]["evidence_sha256"] for v in fold["results"].values()}), 1)
            for call in invoke.call_args_list:
                messages = call.args[0]
                self.assertNotIn("SECRET", str(messages))
                if not json.loads(messages[1][1])["런북"]:
                    self.assertNotIn("300ms", str(messages))
                    self.assertNotIn("5%", str(messages))
            self.assertEqual(path, cli.run(source, [42, 43], output_dir=folder))
            self.assertEqual(invoke.call_count, 321)
            execute.assert_not_called()
            retrieve.assert_not_called()
            self.assertEqual(source.read_bytes(), before)

    def test_single_replay_and_unknown(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli.llm, "is_configured", return_value=True), \
                patch.object(study, "judge") as judge, redirect_stdout(io.StringIO()):
            source = Path(temp) / "input.json"
            source.write_text(json.dumps({"cases": [sample(1, "healthy")]}))
            judge.return_value = study.Verdict(service_detection="unknown", impact="unknown", reason="보류")
            path = cli.run(source, [42], replay="off", output_dir=Path(temp))
            self.assertEqual(judge.call_args.args[1], "")
            scores = json.loads(path.read_text(encoding="utf-8"))["scores"]
            self.assertEqual(scores["판단 보류"], 1)
            self.assertIsNone(scores["정밀도"])
            self.assertEqual(scores["등급 정확도"], 0)

    def test_nonblocking_lock_is_released(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "study.lock"
            with lab_lock(path):
                with self.assertRaises(BlockingIOError), lab_lock(path):
                    self.fail("second lock was acquired")
            with lab_lock(path):
                self.assertTrue(path.exists())
