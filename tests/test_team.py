"""Exercise real LangGraph, tool binding, vector retrieval and Streamlit without cloud access."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.vectorstores import InMemoryVectorStore
from langchain_openai import ChatOpenAI
from langgraph.store.memory import InMemoryStore
from streamlit.testing.v1 import AppTest

from kubeops_copilot import llm, rag, team
from kubeops_copilot.team_inputs import example, prepare, reports

QUOTE = "CPU 요청과 노드 용량이 맞지 않으면 필요한 CPU·메모리와 대기 중인 Pod 수를 인프라 담당자에게 인계한다."
SAMPLE = "새 Pod 배치 대기"


def script(*verdicts):
    calls = [
        ("read_evidence", {"group": "all"}),
        ("Observation", {"facts": "HTTP 정상, 새 Pod 대기", "evidence_ids": ["E2", "E4"], "missing": "없음"}),
        ("search_runbooks", {"query": "FailedScheduling Insufficient cpu"}),
        ("Diagnosis", {"cause": "CPU 예약 여유 부족", "evidence_ids": ["E2"], "impact": "warning",
                       "doc_id": "D2", "quote": QUOTE}),
    ]
    for accepted in verdicts:
        calls.extend([
            ("check_policy", {"action": "handoff"}),
            ("Response", {"action": "handoff", "route": "handoff", "answer": "인프라 담당자가 용량을 검토하세요.",
                          "checks": ["Pod Ready와 예약 CPU 대조"]}),
            ("audit_basis", {}),
            ("Review", {"accept": accepted, "reason": "원문을 확인했습니다." if accepted else "용량을 다시 확인하세요."}),
        ])
    return calls


class TeamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = InMemoryVectorStore(DeterministicFakeEmbedding(size=12))
        cls.store.add_documents(rag.load_chunks())

    def setUp(self):
        self.memory = InMemoryStore()
        self.rows, _ = prepare(example(SAMPLE))
        self.requests = []
        self.calls = script(True)
        self.client = httpx.Client(transport=httpx.MockTransport(self.api))
        self.addCleanup(self.client.close)
        self.model = ChatOpenAI(model="gpt-4.1-mini", api_key="unit-test", max_retries=0, http_client=self.client)
        mock = patch.object(rag, "get_store", return_value=self.store)
        mock.start()
        self.addCleanup(mock.stop)

    def api(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        name, args = self.calls.pop(0)
        self.assertEqual(payload["tool_choice"], "required")
        self.assertFalse(payload["parallel_tool_calls"])
        return httpx.Response(200, json={
            "model": "gpt-4.1-mini", "object": "chat.completion", "id": "test", "created": 1,
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [{
                    "id": f"call-{len(self.requests)}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}}]})

    def run_team(self, question="배치가 멈춘 이유는?"):
        return team.investigate(question, self.rows, self.memory, model=self.model)

    def test_tool_messages_independent_prompts_and_rag(self):
        result = self.run_team()
        self.assertEqual([t["role"] for t in result["trace"]], list(team.ROLES))
        self.assertEqual(result["source"], "knowledge/runbooks/v3/scheduling-storage.md")
        self.assertEqual(len(self.requests), 8)
        self.assertEqual(len({r["messages"][0]["content"] for r in self.requests}), 4)
        for first, second in zip(self.requests[::2], self.requests[1::2]):
            self.assertEqual(len(first["tools"]), 1)
            self.assertEqual(len(second["tools"]), 2)
            self.assertEqual(second["messages"][-1]["role"], "tool")
        self.assertIn(QUOTE, self.requests[3]["messages"][-1]["content"])

    def test_react_policy_retry_and_review_revision(self):
        self.calls = script(False, True)
        self.calls.insert(4, ("check_policy", {"action": "rollback"}))
        result = self.run_team()
        self.assertFalse(json.loads(self.requests[5]["messages"][-1]["content"])["allowed"])
        self.assertEqual(len(result["trace"]), 7)
        self.assertIn("용량을 다시 확인하세요", self.requests[9]["messages"][1]["content"])

    def test_observation_retry_uses_field_errors_without_echoing_input(self):
        self.calls.insert(1, ("Observation", {"facts": "private-value", "evidence_ids": ["E2"], "missing": ""}))
        result = self.run_team()
        retry = self.requests[2]
        self.assertEqual([t["function"]["name"] for t in retry["tools"]], ["Observation"])
        feedback = retry["messages"][-1]["content"]
        self.assertNotIn("private-value", feedback)
        self.assertEqual(json.loads(feedback)["errors"], [{"field": "missing", "type": "string_too_short"}])
        self.assertEqual(result["observation"]["missing"], "없음")

    def test_invalid_output_stops_at_step_limit(self):
        self.calls[1:] = [("Observation", {})] * team.MAX_STEPS
        with self.assertRaisesRegex(team.ReviewError, "관측 단계"):
            self.run_team()
        self.assertEqual(len(self.requests), team.MAX_STEPS)
        self.assertEqual(self.memory.search(("review",)), [])

    def test_repeated_rejection_stops_without_remembering(self):
        self.calls = script(False, False)
        with self.assertRaises(team.ReviewError):
            self.run_team()
        self.assertEqual(len(self.requests), 12)
        self.assertEqual(self.memory.search(("review",)), [])

    def test_invalid_grounding_tool_or_unchecked_proposal_stops(self):
        for index, update in [(1, {"evidence_ids": ["E222"]}), (3, {"quote": "가짜 인용문입니다."}),
                              (5, {"route": "approval", "action": "restart"})]:
            self.calls = script(True)
            self.calls[index][1].update(update)
            with self.assertRaises(team.ReviewError):
                self.run_team()
        self.calls = [("execute", {"command": "untrusted"})]
        with self.assertRaises(team.ReviewError):
            self.run_team()

    def test_memory_is_bounded_and_scoped_to_observations(self):
        for n in range(5):
            self.calls = script(True)
            self.run_team(f"문의-{n}")
        context = json.loads(self.requests[-8]["messages"][1]["content"])
        self.assertEqual([r["question"] for r in context["이전 대화"]], ["문의-1", "문의-2", "문의-3"])
        self.rows[1]["detail"] += " changed"
        self.calls = script(True)
        self.run_team()
        self.assertEqual(json.loads(self.requests[-8]["messages"][1]["content"])["이전 대화"], [])

    def test_answer_fields_redaction_and_initial_boundary(self):
        row = example(SAMPLE)
        row.update(truth="hidden_answer", reference={"impact": "hidden_answer"}, diagnosis="hidden_answer",
                   initial_evidence_count=3)
        row["evidence"][0]["detail"] += " token=hidden_answer"
        row["evidence"].append({"title": "hidden_answer"})
        row["probes"][0]["label"] = "hidden_answer"
        self.rows, stats = prepare(reports(json.dumps({"cases": [row]}).encode())[0])
        self.assertEqual(stats["label"], "normal")
        self.run_team()
        self.assertNotIn("hidden_answer", json.dumps(self.requests))
        with self.assertRaises(ValueError):
            prepare({**row, "measurement_status": "started"})
        with self.assertRaises(ValueError):
            prepare({**row, "probes": [{"count": 1, "failed": 2}]})

    def test_streamlit_model_and_offline_modes(self):
        path = str(Path(__file__).resolve().parents[1] / "streamlit_app.py")
        with patch.object(llm, "is_configured", return_value=False):
            app = AppTest.from_file(path, default_timeout=20).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[3].value, "장애")
            self.assertTrue(app.info)
        with patch.object(llm, "is_configured", return_value=True), patch.object(llm, "chat_model", return_value=self.model):
            app = AppTest.from_file(path, default_timeout=20).run()
            app.selectbox[0].select(SAMPLE).run()
            app.button[-1].click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertEqual(app.metric[4].value, "주의")
            self.assertEqual(app.metric[5].value, "사람 인계")
            app.button[0].click().run()
            self.assertEqual(len(app.metric), 4)
            self.assertFalse(app.session_state["team_results"])
