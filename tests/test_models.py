import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from argus import feeds, models, signals
from argus.core import CONFIG, Engine
from argus.server import create


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(d.cleanup)
        self.e = Engine(d.name)
        self.addCleanup(self.e.db.close)
        self.client = create(self.e).test_client()
        self.reply = dict(signal="潜在利好", risk="可能落空", check="核对原文")

    def post(self, op, **kwargs):
        return self.client.post("/api/" + op, json=kwargs, headers={"X-Argus": "local"})

    def test_thresholds_both_directions(self):
        self.assertEqual((CONFIG["day_pct"], CONFIG["rapid_pct"]), (2, 1))
        for sign in [-1, 1]:
            quote = feeds.quote("US:XYZ", "test", 100 + 2 * sign, 100, 1000, "test")
            self.assertIn("较基准", signals.movement(quote, [], 1000, CONFIG)["title"])
            quote = feeds.quote("US:XYZ", "test", 100 + sign, 100, 1000, "test")
            self.assertIsNone(signals.movement(quote, [], 1000, CONFIG))
            self.assertIn(
                "约5分钟", signals.movement(quote, [(700, 100)], 1000, CONFIG)["title"]
            )
            quote = feeds.quote("US:XYZ", "test", 100 + 0.99 * sign, 100, 1000, "test")
            self.assertIsNone(signals.movement(quote, [(700, 100)], 1000, CONFIG))

    @patch("argus.models.requests.post")
    def test_providers(self, post):
        reply = json.dumps(self.reply)
        for provider, data in [
            ("deepseek", dict(choices=[dict(message=dict(content=reply))])),
            (
                "grok",
                dict(
                    output=[
                        dict(
                            type="message",
                            content=[dict(type="output_text", text=reply)],
                        )
                    ]
                ),
            ),
        ]:
            res = post.return_value.__enter__.return_value
            res.status_code = 200
            res.raw.read.return_value = json.dumps(data).encode()
            cfg = models.configure(
                {}, dict(provider=provider, enabled=True, key="fake-value")
            )
            out = models.review(
                cfg,
                dict(title="模拟", watch=["private"], secret="private", url="private"),
            )
            self.assertEqual(out["provider"], provider)
            self.assertEqual(out["risk"], self.reply["risk"])
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertNotIn("private", str(post.call_args.kwargs["json"]))
            self.assertNotIn("fake-value", str(models.public(cfg)))

    def test_custom_key_isolation(self):
        saved = dict(
            provider="custom",
            endpoint="https://example.org/v1/chat/completions",
            model="example/model",
            key="dummy-value",
            enabled=True,
        )
        self.assertEqual(self.post("model", **saved).status_code, 200)
        self.assertNotIn(b"dummy-value", self.client.get("/api/state").data)
        altered = {
            **saved,
            "endpoint": "https://other.example.org/v1/chat/completions",
            "key": "",
        }
        self.assertEqual(self.post("model", **altered).status_code, 400)
        self.assertEqual(
            self.post("model", provider="grok", enabled=True).status_code, 400
        )
        self.assertEqual(
            self.post(
                "model",
                **{**altered, "endpoint": "http://example.org/chat/completions"},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.post(
                "model",
                **{**altered, "endpoint": "http://127.0.0.1:11434/v1/chat/completions"},
            ).status_code,
            200,
        )
        self.assertFalse(self.e.model["custom"]["key"])

    @patch("argus.models.review")
    def test_automatic_review_without_push(self, review):
        self.e.configure_model(dict(provider="grok", key="example", enabled=True))
        ts = int(time.time())
        self.e.ingest(
            "test", "quotes", [feeds.quote("US:ABC", "测试", 102, 100, ts, "测试")]
        )
        self.assertEqual(len(self.e.model_queue), 1)
        self.assertFalse(self.e.pending)
        review.return_value = {
            **self.reply,
            "provider": "grok",
            "model": "sample",
            "ts": ts,
        }
        with ThreadPoolExecutor(1) as pool:
            self.e.dispatch_model(pool)
        self.assertEqual(self.e.state()["events"][0]["review"]["model"], "sample")
        self.assertEqual(review.call_count, 1)

    @patch("argus.models.review", side_effect=ValueError("mock"))
    def test_review_failure_preserves_rules(self, review):
        self.e.configure_model(dict(provider="deepseek", key="example", enabled=True))
        self.e.ingest(
            "test",
            "quotes",
            [feeds.quote("US:ABC", "测试", 98, 100, int(time.time()), "测试")],
        )
        with ThreadPoolExecutor(1) as pool:
            self.e.dispatch_model(pool)
        self.assertFalse(self.e.model_status["ok"])
        self.assertEqual(self.e.state()["events"][0]["direction"], "风险")

    @patch("argus.report.requests.post")
    def test_bind_only_requested_recipient(self, post):
        post.side_effect = [
            Mock(status_code=200, json=lambda: dict(code=0)),
            Mock(status_code=200, json=lambda: dict(code=200)),
        ]
        self.assertEqual(
            self.post(
                "connect",
                channel="feishu",
                feishu="https://open.feishu.cn/open-apis/bot/v2/hook/sample",
            ).status_code,
            200,
        )
        self.assertEqual(
            self.post("connect", channel="wechat", wechat="sample-token").status_code,
            200,
        )
        self.assertTrue(self.e.settings["auto"])
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args.kwargs["json"]["channel"], "wechat")
        self.assertNotIn(b"sample-token", self.client.get("/api/state").data)
