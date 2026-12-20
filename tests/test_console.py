"""The operator UI should be navigable even after the EKS lab is deleted."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

from app import operations_ui, scenario_ui
from app.console_data import average, group_reports, observation, summary
from app.console_style import _paths
from kubeops_copilot import k8s_tools, metrics, team_inputs
from kubeops_copilot.detection import PROTOCOL


class TelemetryTests(unittest.TestCase):
    def test_full_run_is_default_but_retest_is_available(self):
        runs = group_reports([{"report": "03"}] + [{"report": d} for d in ["01", "02"]] * 100)
        self.assertEqual(list(runs), ["02", "01", "03"])

    def test_missing_samples_do_not_count_as_zero_or_a_normal_case(self):
        row = {"case": "normal", "measurement_status": "timeout"}
        empty = observation(row, 1)
        self.assertIsNone(empty["failure"])
        self.assertIsNone(empty["latency"])
        self.assertIsNone(summary([empty])["incidents"])
        partial = observation({**row, "probes": [{"count": 4, "failed": 0, "p95_ms": 14}]}, 2)
        complete = observation({"case": "probe-fail", "truth": "incident", "measurement_status": "complete",
                                "model_impact": "healthy", "injected": {"ready": 0, "desired": 1, "endpoints": 0,
                                "cpu_util": .17, "p95_ms": 3.5, "error_ratio": 0},
                                "probes": [{"count": 4, "failed": 4, "p95_ms": 800, "at": "2026-11-24T01:02:03Z"},
                                           {"count": 4, "failed": 2, "p95_ms": 940}]}, 3)
        stats = summary([empty, partial, complete])
        self.assertEqual((stats["known"], stats["incidents"], stats["levels"]["unknown"]), (1, 1, 2))
        self.assertEqual((stats["total"], stats["success"]), (12, 50))
        self.assertEqual((complete["time"], complete["level"]), ("10:02:03", "degraded"))
        self.assertEqual((complete["latency"], complete["prom_latency"]), (940, 3.5))
        self.assertEqual(average([empty["cpu"], complete["cpu"]]), 17)
        self.assertEqual(len(_paths([1, None, 0, 2], 3)), 2)

    @patch.object(metrics.requests, "get")
    def test_range_preserves_numeric_zero_and_missing_intervals(self, get):
        get.return_value.json.return_value = {"data": {"result": [{"values": [[0, "0"], [30, "NaN"], [60, "2"]]}]}}
        self.assertEqual(metrics.range_series("test", 60, 1, 15),
                         [(0, 0.0), (15, None), (30, None), (45, None), (60, 2.0)])
        self.assertEqual(get.call_args.kwargs["params"]["start"], 0)
        get.side_effect = requests.Timeout()
        self.assertEqual(metrics.range_series("test", 60, 1, 15), [])
        with self.assertRaises(ValueError):
            metrics.range_series("test", 600, 60, 1)


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        case = team_inputs.example(next(iter(team_inputs.EXAMPLES)))
        case.update(case="probe-fail", trial=22, truth="incident")
        doc = dict(protocol=PROTOCOL, environment="eks", cases=[case], started="2026-11-24T11:10:00Z",
                   model="test", seed=44, fixtures_only=True)
        (directory / "detection-sample.json").write_text(json.dumps(doc))
        self.enterContext(patch.object(scenario_ui, "RESULTS", directory))
        self.enterContext(patch.dict(os.environ, KUBEOPS_WEB_TARGET="eks", KUBEOPS_EKS_VERIFIED_ENDPOINT=""))
        self.app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app/streamlit_app.py"),
                                     default_timeout=20)

    def click(self, key):
        self.app.button(key=key).click().run()
        self.assertFalse(self.app.exception)

    def test_public_archive_without_private_reports(self):
        (scenario_ui.RESULTS / "detection-sample.json").unlink()
        app = self.app.run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe[0].value), 100)
        self.assertFalse(any(b.key == "case_22" for b in app.button))
        self.click("nav_matrix")
        for widget, expected in zip(app.dataframe, [(99, 99), (80, 99), (83, 94)], strict=True):
            cells = widget.value.iloc[:, 1:].to_numpy()
            self.assertEqual((cells.trace(), cells.sum()), expected)
        self.click("nav_prom")
        self.assertFalse(app.dataframe)
        self.assertTrue(app.info)

    @patch.object(k8s_tools, "list_deployments")
    @patch.object(metrics, "is_up")
    @patch.object(scenario_ui, "run_local")
    def test_offline_navigation_and_handoff_do_not_call_the_cluster(self, launch, prom, cluster):
        app = self.app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="ko_data").value, "detection-sample.json")
        self.click("case_22")
        next(b for b in app.button if b.label == "협업 진단에서 열기").click().run()
        self.assertEqual(app.radio(key="team_source").value, "선택한 기록")
        self.assertIn("22회차", app.session_state["archive_case"][0])
        for page in ("cluster", "prom", "grafana", "lab"):
            self.click("nav_" + page)
        next(b for b in app.button if b.label == "상황 생성").click().run()
        self.assertFalse(app.exception)
        self.assertFalse(any("클러스터에서 재현" in b.label for b in app.button))
        cluster.assert_not_called()
        prom.assert_not_called()
        launch.assert_not_called()

    def test_connected_view_uses_dashboard_queries_and_live_events(self):
        os.environ["KUBEOPS_EKS_VERIFIED_ENDPOINT"] = "https://eks.invalid"
        sample = dict(rps=50, p95_ms=4, error_ratio=0.1, cpu_util=.25)
        with (patch.object(k8s_tools, "list_deployments", return_value=[]),
              patch.object(metrics, "is_up", return_value=True),
              patch.object(operations_ui, "grafana_up", return_value=True),
              patch.object(metrics, "deployment_metrics", return_value=sample),
              patch.object(metrics, "range_series", return_value=[(100, 1), (120, 2)]) as series,
              patch.object(k8s_tools, "recent_events", return_value=[]) as events):
            self.app.run()
            self.assertFalse(self.app.exception)
            self.assertEqual(self.app.selectbox(key="ko_data").value, "now")
            events.assert_called_with("demo")
            self.assertIn('namespace="demo"', series.call_args.args[0])
            self.click("nav_prom")
            self.click("nav_grafana")
            self.assertEqual(self.app.selectbox[0].value, "최근 30분")
