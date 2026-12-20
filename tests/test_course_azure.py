"""AI Talent Lab 설정과 기존 모델 우선순위를 실제 네트워크 호출 없이 확인한다."""
import os
import unittest
from unittest.mock import patch

from kubeops_copilot import config, llm


COURSE = {
    "AOAI_ENDPOINT": "https://course.invalid/",
    "AOAI_API_KEY": "fake-course-key",
    "AOAI_DEPLOY_GPT41_MINI": "course-chat",
    "AOAI_DEPLOY_EMBED_3_SMALL": "course-embed",
}


def settings_for(env):
    with patch.dict(os.environ, env, clear=True):
        return config.Settings(**config._azure_config())


class CourseAzureTests(unittest.TestCase):
    def test_course_clients_use_same_endpoint_and_separate_deployments(self):
        cfg = settings_for({**COURSE, "AZURE_OPENAI_ENDPOINT": " ", "AOAI_MODEL_GPT41_MINI": "model-only"})
        self.assertNotIn(COURSE["AOAI_API_KEY"], repr(cfg))
        with patch.object(llm, "settings", cfg), patch.object(llm, "AzureChatOpenAI") as chat, \
                patch.object(llm, "AzureOpenAIEmbeddings") as embed:
            self.assertTrue(llm.is_configured())
            llm.chat_model.__wrapped__()
            llm.embeddings.__wrapped__()
            for client, name in ((chat, "course-chat"), (embed, "course-embed")):
                args = client.call_args.kwargs
                self.assertEqual(args["azure_endpoint"], COURSE["AOAI_ENDPOINT"])
                self.assertEqual(args["api_key"], COURSE["AOAI_API_KEY"])
                self.assertEqual(args["azure_deployment"], name)
                self.assertEqual(args["api_version"], "2024-10-21")

    def test_incomplete_course_settings_do_not_use_other_credentials(self):
        for key in COURSE:
            with self.subTest(key=key):
                cfg = settings_for({**COURSE, key: " ", "AZURE_OPENAI_API_KEY": "other"})
                with patch.object(llm, "settings", cfg):
                    self.assertFalse(llm.is_configured())

    def test_standard_azure_never_uses_course_key(self):
        cfg = settings_for({**COURSE, "AZURE_OPENAI_ENDPOINT": "https://own.invalid/",
                            "AZURE_OPENAI_CHAT_DEPLOYMENT": "own-chat"})
        self.assertEqual(cfg.aoai_endpoint, "https://own.invalid/")
        self.assertEqual(cfg.chat_deployment, "own-chat")
        self.assertEqual(cfg.embed_deployment, "text-embedding-3-small")
        self.assertEqual(cfg.aoai_api_key, "")

    def test_openai_keeps_priority(self):
        cfg = settings_for({**COURSE, "OPENAI_API_KEY": "fake-openai-key"})
        self.assertEqual(cfg.llm_provider, "OpenAI")
        self.assertNotIn("fake-openai-key", repr(cfg))
