"""Offline tests. Never contact brokerage or delivery endpoints."""

import json
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from argus import feeds as f
from argus import report, signals, watch
from argus.core import CONFIG, Engine
from argus.server import create


class DataTest(unittest.TestCase):
    def test_brief_diversity(self):
        entries = [
            dict(id=i, ts=100, market=m, sym=s, priority=90 - i, related=[])
            for i, (m, s) in enumerate(
                [
                    ("加密", "BTC"),
                    ("加密", "BTC"),
                    ("加密", "ETH"),
                    ("美股", "ABC"),
                    ("港股", "00700"),
                ]
            )
        ]
        s = {"now": 101, "events": entries}
        self.assertEqual([e["id"] for e in report.select(s)], [0, 3, 4])
        self.assertEqual(report.select(s, [entries[2]])[0]["id"], 2)

    def test_import(self):
        self.assertEqual(
            watch.parse("ths", "\ufeff证券代码,名称\n600519,示例\n000001,示例"),
            ["SH:600519", "SZ:000001"],
        )
        self.assertEqual(
            watch.parse("chief", "股份代號,市場\n700,HK\nAAPL,US"),
            ["HK:00700", "US:AAPL"],
        )
        self.assertEqual(
            watch.parse(
                "fosun",
                {"data": {"list": [{"security_code": "000001", "exchange": "SZ"}]}},
            ),
            ["SZ:000001"],
        )
        self.assertEqual(
            watch.parse("manual", "GC=F, CNF:AU0, BTC-USDT\n0700.HK,HK:00700"),
            ["FUT:GC", "CNF:AU0", "SPOT:BTC-USDT", "HK:00700"],
        )
        for s in ["", [], ["^"], ["../bad"], ["US:AAPL?token=a"]]:
            with self.assertRaises(ValueError):
                watch.parse("manual", s)

    def test_bridge(self):
        with self.assertRaises(ValueError):
            watch.bridge("http://example.org")
        with patch("argus.watch.bridge", return_value={"symbols": ["0700.HK"]}) as call:
            for broker in watch.BROKERS:
                self.assertEqual(
                    watch.sync(
                        broker,
                        {
                            broker + "_url": "https://example.org",
                            broker + "_token": "sample",
                        },
                    ),
                    ["HK:00700"],
                )
                call.assert_called_with("https://example.org", "sample")

    def test_quote(self):
        row = ["0"] * 39
        row[1:5] = ["样例", "600519", "101", "100"]
        row[30] = "20260105101100"
        row[9:13] = ["100", "20", "99", "12"]
        with patch(
            "argus.feeds.get",
            return_value=('v_sh600519="' + "~".join(row) + '";').encode("gb18030"),
        ):
            q = f.tencent(["SH:600519"])[0]
            self.assertEqual(q["pct"], 1)
            self.assertEqual(q["book"]["bids"], [[100, 20], [99, 12]])
            self.assertEqual(q["ts"], f.stamp("2026-01-05 10:11:00"))

    def test_flow(self):
        rows = f.tape(
            [
                dict(px="2", sz="3", side="buy", ts=1700000000000),
                dict(px="2", sz="4", side="sell", ts=1700000001),
            ]
        )
        flow = signals.imbalance(
            f.book("SPOT:BTC-USDT", 1700000001, "OKX", [], [], rows)
        )
        self.assertEqual(flow["amount"], -2)
        self.assertEqual(flow["ts"], 1700000001)
        self.assertIsNone(signals.flow_alert(flow, 1700000001, CONFIG))
        self.assertEqual(
            signals.flow_alert(flow, 1700000001, {**CONFIG, "crypto_flow": 1})[
                "direction"
            ],
            "风险",
        )

    def test_closed_market(self):
        with patch(
            "argus.feeds.js",
            return_value={
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "regularMarketPrice": 110,
                                "chartPreviousClose": 100,
                                "regularMarketTime": 100,
                            },
                            "indicators": {"quote": [{}]},
                        }
                    ]
                }
            },
        ):
            q = f.yahoo("FUT:GC")
            self.assertFalse(q["series"])
            self.assertIsNone(signals.movement(q, [], 500, CONFIG))
            self.assertIsNone(signals.movement(q, [], 50, CONFIG))
            self.assertEqual(signals.movement(q, [], 100, CONFIG)["direction"], "机会")

    def test_depth_bridge(self):
        payload = {
            "books": [
                {
                    "symbol": "600519.SH",
                    "ts": 123,
                    "asks": [[11, 12], [10, 8]],
                    "bids": [[9, 11], [8, 5]],
                    "trades": [],
                }
            ]
        }
        with patch("argus.feeds.bridge", return_value=payload):
            self.assertEqual(
                f.licensed({"depth_url": "https://example.org"})[0]["asks"][0], [10, 8]
            )
        with patch("argus.feeds.requests.Session") as session:
            client = session.return_value.__enter__.return_value
            client.post.return_value = Mock(
                status_code=200,
                json=lambda: {
                    "code": 0,
                    "data": {"700": {"t": 150, "b": [[80, 30]], "a": [[81, 20]]}},
                },
            )
            self.assertEqual(
                f.chief_depth(9000, "HK", ["HK:00700"])[0]["sym"], "HK:00700"
            )
            self.assertEqual(client.post.call_args.kwargs["json"]["symbolIds"], ["700"])

    def test_notice(self):
        row = dict(
            codes=[dict(stock_code="00700", short_name="样例")],
            title="公告",
            art_code="AN1",
            display_time="2026-12-31 14:00:00:030",
        )
        with patch("argus.feeds.js", return_value={"data": {"list": [row]}}):
            self.assertEqual(f.notices("港股", "00700")[0]["sym"], "HK:00700")
            self.assertEqual(f.notices("港股", "00999"), [])

    def test_negative_and_divergence(self):
        q = f.quote("US:ABC", "ABC", 98, 100, 500, "test")
        for title in ["ABC 取消回购", "ABC 业绩不及预期", "ABC 否认回购"]:
            e = f.event(title, 450, "美股", "快讯", "test", "")
            self.assertNotEqual(signals.analyse(e, [], {})["direction"], "机会")
        e = f.event("ABC 宣布回购", 450, "美股", "快讯", "test", "")
        a = signals.analyse(e, ["US:ABC"], {})
        self.assertEqual(a["related"], ["US:ABC"])
        self.assertIn("分歧", signals.combine(a, {"US:ABC": q}, [], 501)["entryPoint"])


class AppTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.e = Engine(temp.name)
        self.addCleanup(self.e.db.close)
        self.client = create(self.e).test_client()
        self.ts = int(time.time())
        self.story = f.event(
            "ABC 宣布回购",
            self.ts,
            "美股",
            "快讯",
            "测试",
            "https://example.org/a",
            sym="US:ABC",
        )

    def post(self, op, **data):
        return self.client.post("/api/" + op, json=data, headers={"X-Argus": "local"})

    def test_api(self):
        self.assertEqual(self.client.post("/api/save", json={}).status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/state", headers={"Host": "outside.example"}
            ).status_code,
            400,
        )
        self.assertEqual(self.post("save", auto=True).status_code, 400)
        self.assertEqual(
            self.post("save", wechat="sample-secret-input", auto=False).status_code, 200
        )
        self.assertNotIn(b"sample-secret-input", self.client.get("/api/state").data)
        self.assertEqual(
            self.post("save", feishu="https://example.org").status_code, 400
        )
        self.assertEqual(
            self.post("watch", origin="ths", items="600519").status_code, 200
        )
        self.assertEqual(self.post("sync", origin="ths").status_code, 400)
        self.assertEqual(self.e.watch(), ["SH:600519"])
        self.assertEqual(
            self.post("remove", origin="ths", symbol="600519").status_code, 200
        )
        self.assertEqual(self.e.watch(), [])

    def test_sync_protection(self):
        self.e.configure({"chief_url": "https://example.org"})
        self.e.update("chief", ["US:ABC"])
        with patch("argus.watch.bridge", return_value=[]):
            self.assertEqual(self.post("sync", origin="chief").status_code, 400)
        self.assertEqual(self.e.watch(), ["US:ABC"])
        with patch("argus.watch.bridge", return_value=["700.HK"]):
            self.assertEqual(self.post("sync", origin="chief").status_code, 200)
        self.assertEqual(self.e.watch(), ["HK:00700"])

    def test_dedup_and_export(self):
        self.e.ingest("test", "events", [self.story, self.story])
        self.e.ingest(
            "test", "events", [{**self.story, "url": "https://example.org/b"}]
        )
        body = self.client.get("/events.json").json
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["sourceUrl"], self.story["url"])
        self.assertIn("signal", body[0])
        self.assertEqual(body[0]["direction"], "机会")

    def test_alert_cooldown(self):
        for ts, last in [(self.ts - 300, 100), (self.ts, 102), (self.ts, 102)]:
            self.e.ingest(
                "test", "quotes", [f.quote("US:ABC", "ABC", last, 100, ts, "test")]
            )
        events = self.e.state()["events"]
        self.assertEqual(len(events), 1)
        self.assertIn("约5分钟", events[0]["title"])
        self.e.ingest(
            "test", "quotes", [f.quote("US:ABC", "ABC", 98, 100, self.ts - 100, "test")]
        )
        self.assertEqual(self.e.q["US:ABC"]["last"], 102)

    def test_delivery(self):
        self.e.ingest("test", "events", [self.story])
        c = {
            "feishu": "https://open.feishu.cn/open-apis/bot/v2/hook/sample",
            "secret": "dummy",
            "wechat": "dummy-token",
            "wecom": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=sample",
        }
        state = self.e.state()
        _, body = report.payload("feishu", state, c)
        self.assertIn("sign", body)
        self.assertIn("card", body)
        self.assertEqual(report.payload("wechat", state, c)[1]["template"], "html")
        self.e.configure(c)
        with (
            patch("argus.report.requests.post") as send,
            patch("argus.report.png", return_value=b"image"),
        ):
            send.side_effect = [
                Mock(status_code=200, json=lambda: dict(code=0)),
                Mock(status_code=200, json=lambda: dict(code=200)),
                Mock(status_code=200, json=lambda: dict(errcode=0)),
            ]
            self.assertFalse(self.e.send())
            result = self.e.send(True)
            self.assertEqual(send.call_count, 3)
            self.assertTrue(all(i["ok"] for i in result.values()))
            self.assertEqual(send.call_args.kwargs["json"]["msgtype"], "image")
            self.assertNotIn("dummy-token", json.dumps(self.e.state()))
            self.e.configure({"auto": True})
            self.assertFalse(self.e.send())

    def test_failure(self):
        self.e.configure({"wechat": "dummy-token", "auto": True})
        with patch(
            "argus.report.requests.post",
            return_value=Mock(status_code=200, json=lambda: dict(code=401)),
        ) as send:
            self.assertFalse(self.e.send()["wechat"]["ok"])
            self.assertFalse(self.e.send())
            self.assertEqual(send.call_count, 1)
