import collections
import concurrent.futures
import hashlib
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import requests

from . import feeds as f
from . import models, signals, watch

CONFIG = dict(
    day_pct=2.0,
    rapid_pct=1.0,
    stock_flow=5e8,
    crypto_flow=200000.0,
    priority=80,
    interval=60,
    auto=False,
)
KEYS = [
    "feishu",
    "secret",
    "wechat",
    "wecom",
    "chief_port",
    "depth_url",
    "depth_token",
] + [k + x for k in watch.BROKERS for x in ("_url", "_token")]


def error(exc):
    if isinstance(exc, requests.HTTPError):
        return "HTTP " + str(exc.response.status_code)
    if isinstance(exc, requests.RequestException):
        return "网络或上游异常"
    if isinstance(exc, LookupError):
        return "数据字段变化"
    return "未获得有效数据 · " + type(exc).__name__


def limited(values, n=200):
    return list(dict.fromkeys(values))[:n]


def identity(e):
    # Different research houses may use identical titles.
    key = (
        e["url"]
        if e["category"] in ("研报", "专题", "公告") and e["url"]
        else (str(e["ts"] // 86400) + "/" + re.sub(r"\W+", "", e["title"].casefold()))
    )
    return hashlib.sha256(key.encode()).hexdigest()[:24]


class Engine:
    def __init__(self, folder="data"):
        self.path = Path(folder)
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path / "argus.sqlite", check_same_thread=False)
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,ts INTEGER,v TEXT);
        CREATE INDEX IF NOT EXISTS recent ON events(ts DESC);
        CREATE INDEX IF NOT EXISTS by_symbol ON events(json_extract(v,'$.sym'),ts DESC);
        CREATE TABLE IF NOT EXISTS cooldown(k TEXT PRIMARY KEY,ts INTEGER);
        """)
        saved = {k: json.loads(v) for k, v in self.db.execute("SELECT k,v FROM state")}
        self.settings = {**CONFIG, **saved.get("config", {})}
        self.lists = saved.get(
            "lists", {"manual": [], **{b: [] for b in watch.BROKERS}}
        )
        self.q = saved.get("quotes", {})
        self.flows = saved.get("flows", {})
        self.books = {}
        self.history = collections.defaultdict(lambda: collections.deque(maxlen=180))
        self.series = {}
        self.status = {}
        self.running = set()
        self.due = {}
        self.round = collections.Counter()
        self.start = int(time.time())
        self.stop = threading.Event()
        self.last_flush = 0
        self.pending = []
        self.last_send = saved.get("last_send", {})
        self.sending = threading.Lock()
        self.model = saved.get("model", {})
        self.model_queue = collections.deque(maxlen=30)
        self.model_status = {}
        self.model_busy = False

    def configure_model(self, data):
        with self.lock:
            config = models.configure(self.model, data)
            self.save("model", config)
            self.model = config
            self.model_queue.clear()
            self.model_status = {}

    def review_one(self, config, item):
        try:
            result = models.review(config, item)
            with self.lock:
                if config is not self.model:
                    return
                self.db.execute(
                    "UPDATE events SET v=json_set(v,'$.review',json(?)) WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), item["id"]),
                )
                self.db.commit()
                self.model_status = dict(ok=True, ts=int(time.time()))
        except Exception as exc:
            with self.lock:
                if config is self.model:
                    self.model_status = dict(
                        ok=False, ts=int(time.time()), error=error(exc)
                    )
        finally:
            with self.lock:
                self.model_busy = False

    def dispatch_model(self, pool):
        if (
            not self.model.get("enabled")
            or self.model_busy
            or time.time() < self.due.get("model", 0)
        ):
            return
        while self.model_queue:
            item = self.model_queue.popleft()
            if not 0 <= time.time() - item["ts"] <= 900:
                continue
            self.due["model"] = time.time() + 60
            self.model_busy = True
            flows = [d for batch in self.flows.values() for d in batch]
            item = signals.combine(item.copy(), self.q, flows, int(time.time()))
            pool.submit(self.review_one, self.model, item)
            break

    def save(self, k, val):
        self.db.execute(
            "INSERT OR REPLACE INTO state VALUES (?,?)",
            (k, json.dumps(val, ensure_ascii=False, allow_nan=False)),
        )
        self.db.commit()

    def watch(self):
        return limited(
            [s for items in self.lists.values() for s in items], watch.MAX_WATCH
        )

    def scope(self):
        return limited([*watch.INDEX, *self.watch(), *watch.DEFAULTS], 250)

    def update(self, origin, items, replace=False):
        if origin not in self.lists:
            raise ValueError("来源未知")
        with self.lock:
            proposed = {
                **self.lists,
                origin: list(
                    dict.fromkeys(([] if replace else self.lists[origin]) + items)
                ),
            }
            if len({s for items in proposed.values() for s in items}) > watch.MAX_WATCH:
                raise ValueError("本机版最多 200 个不同的自选代码，请分批筛选")
            self.save("lists", proposed)
            self.lists = proposed
            for k in list(self.due):
                if k.startswith(
                    ("自选", "腾讯", "新浪", "Yahoo ·", "OKX", "授权", "致富")
                ):
                    self.due.pop(k)
            self.round.clear()

    def configure(self, data):
        with self.lock:
            c = dict(self.settings)
            for k in KEYS:
                if data.get(k):
                    v = str(data[k]).strip()
                    if len(v) > 2048 or any(ch.isspace() for ch in v):
                        raise ValueError("凭据格式错误")
                    if v == "-":
                        c.pop(k, None)
                    else:
                        c[k] = v
            for k, v in CONFIG.items():
                if k not in data:
                    continue
                if k == "auto":
                    if type(data[k]) != bool:
                        raise ValueError("开关错误")
                    c[k] = data[k]
                else:
                    n = f.num(data[k])
                    if (
                        not 0 < n <= 1e15
                        or k == "priority"
                        and n > 100
                        or k == "interval"
                        and not 5 <= n <= 1440
                    ):
                        raise ValueError("请检查阈值或间隔")
                    c[k] = n
            if c.get("chief_port") and not 1 <= int(c["chief_port"]) <= 65535:
                raise ValueError("端口无效")
            for key, pattern in [
                ("feishu", r"https://open\.feishu\.cn/open-apis/bot/v2/hook/[\w-]+"),
                (
                    "wecom",
                    r"https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[\w-]+",
                ),
                ("wechat", r"[\w-]{10,128}"),
            ]:
                if c.get(key) and not re.fullmatch(pattern, c[key]):
                    raise ValueError("请核对推送地址或令牌")
            if c["auto"] and not any(c.get(k) for k in ("feishu", "wechat", "wecom")):
                raise ValueError("先填写推送渠道")
            if not c["auto"] or not self.settings["auto"]:
                self.pending.clear()
                self.start = int(time.time())
            self.save("config", c)
            self.settings = c
            for k in ("授权深度", "致富 · HK", "致富 · US"):
                self.due.pop(k, None)

    def record(self, e):
        if (
            not e["title"]
            or e["ts"] > time.time() + 300
            or e["ts"] < time.time() - 100 * 86400
        ):
            return
        eid = identity(e)
        if "key" in e:
            last = self.db.execute(
                "SELECT ts FROM cooldown WHERE k=?", (e["key"],)
            ).fetchone()
            if last and e["ts"] - last[0] < 3600:
                return
            self.db.execute(
                "INSERT OR REPLACE INTO cooldown VALUES (?,?)", (e["key"], e["ts"])
            )
        e["id"] = eid
        e["collectedAt"] = int(time.time())
        prev = self.db.execute("SELECT v FROM events WHERE id=?", (eid,)).fetchone()
        if prev:
            old = json.loads(prev[0])
            if not old["sym"] and e["sym"]:
                old["sym"] = e["sym"]
                self.db.execute(
                    "UPDATE events SET v=? WHERE id=?", (json.dumps(old), eid)
                )
            return
        self.db.execute(
            "INSERT INTO events VALUES (?,?,?)",
            (eid, e["ts"], json.dumps(e, ensure_ascii=False)),
        )
        if (
            (self.settings["auto"] or self.model.get("enabled"))
            and self.start <= e["ts"] <= time.time()
            and time.time() - e["ts"] < 900
        ):
            item = signals.analyse(e, self.watch(), self.q)
            if item["priority"] >= self.settings["priority"]:
                if self.settings["auto"]:
                    self.pending.append(item)
                if self.model.get("enabled"):
                    self.model_queue.append(item)

    def ingest(self, key, kind, rows):
        now = int(time.time())
        if not rows:
            raise ValueError("空数据")
        if kind == "quotes":
            for q in rows:
                s = q["sym"]
                if q["ts"] > now + 60 or q["ts"] < self.q.get(s, {}).get("ts", 0):
                    continue
                if "book" in q:
                    self.ingest(key, "book", [q.pop("book")])
                hist = self.history[s]
                if not hist or hist[-1][0] != q["ts"]:
                    hist.append((q["ts"], q["last"]))
                if not q["series"]:
                    if s in self.series:
                        q["series"] = self.series[s] + [q["last"]]
                        q["period"] = "5 分线" if s.startswith("SPOT:") else "日线"
                    else:
                        q["series"] = [v for _, v in hist][-100:]
                        q["period"] = "本地采样"
                self.q[s] = q
                signal = signals.movement(q, hist, now, self.settings)
                if signal:
                    self.record(signal)
        elif kind == "series":
            for d in rows:
                s = d["sym"]
                self.series[s] = d["line"]
                if s in self.q and (
                    s.startswith("SPOT:") or len(self.q[s]["series"]) < 2
                ):
                    self.q[s]["series"] = d["line"] + [self.q[s]["last"]]
                    self.q[s]["period"] = "5 分线" if s.startswith("SPOT:") else "日线"
        elif kind == "book":
            for b in rows:
                if not (b["bids"] or b["asks"]):
                    continue
                s = b["sym"]
                if b["ts"] > now + 60:
                    continue
                old = self.books.get(s)
                if old and (
                    old["ts"] > b["ts"]
                    or b["source"].startswith("腾讯")
                    and not old["source"].startswith("腾讯")
                    and now - old["ts"] < 180
                ):
                    continue
                self.books[s] = b
                if s.startswith("SPOT:") and b["trades"]:
                    flow = signals.imbalance(b)
                    self.ingest("主动成交 " + s, "flows", [flow])
        elif kind == "flows":
            self.flows[key] = rows
            for row in rows:
                a = signals.flow_alert(row, now, self.settings)
                if a:
                    self.record(a)
        elif kind == "events":
            for e in rows:
                self.record(e)
        self.db.commit()

    def state(self):
        from .report import select

        with self.lock:
            now = int(time.time())
            chosen = self.watch()
            scope = self.scope()
            rows = self.db.execute(
                "SELECT v FROM events ORDER BY ts DESC LIMIT 800"
            ).fetchall()
            special = self.db.execute(
                "SELECT v FROM events WHERE json_extract(v,'$.category') IN ('资金','异动','研报','专题','公告') ORDER BY ts DESC LIMIT 350"
            ).fetchall()
            related = []
            if chosen:
                slots = ",".join("?" for _ in chosen)
                related = self.db.execute(
                    f"SELECT v FROM events WHERE json_extract(v,'$.sym') IN ({slots}) ORDER BY ts DESC LIMIT 300",
                    chosen,
                ).fetchall()
            events = {
                e["id"]: e for (v,) in rows + special + related if (e := json.loads(v))
            }
            flows = [
                d
                for r in self.flows.values()
                for d in r
                if d["market"] != "加密" or d["code"] in scope
            ]
            events = [
                signals.combine(signals.analyse(e, chosen, self.q), self.q, flows, now)
                for e in events.values()
            ]
            events.sort(key=lambda e: (e["ts"], e["priority"]), reverse=True)
            q = [self.q[s] for s in scope if s in self.q]
            config = {k: self.settings[k] for k in CONFIG}
            return dict(
                now=now,
                quotes=q,
                watch=chosen,
                lists=self.lists,
                indices=list(watch.INDEX),
                missing=[s for s in scope if s not in self.q],
                events=events,
                highlights=[
                    e["id"]
                    for e in select(
                        {
                            "now": now,
                            "events": [e for e in events if e["priority"] >= 55],
                        }
                    )
                ],
                books={s: b for s, b in self.books.items() if s in scope},
                flows=flows,
                status=self.status.copy(),
                running=list(self.running),
                config=config,
                analysis={
                    **models.public(self.model),
                    "status": self.model_status.copy(),
                    "pending": len(self.model_queue),
                    "busy": self.model_busy,
                },
                connected=[k for k in KEYS if self.settings.get(k)],
                last_send=self.last_send.copy(),
            )

    def rotate(self, k, options, n):
        if not options:
            return []
        start = self.round[k] % len(options)
        self.round[k] += n
        return (options[start:] + options[:start])[:n]

    def jobs(self):
        scope = self.scope()
        chosen = self.watch()
        cf = self.settings
        for s in watch.INDEX:
            if not s.startswith("SPOT:"):
                yield "Yahoo · " + s, 45, "quotes", lambda s=s: [f.yahoo(s)]
        shares = [
            s
            for s in scope
            if s not in watch.INDEX
            and s.startswith(("SH:", "SZ:", "BJ:", "HK:", "US:"))
        ]
        for i in range(0, len(shares), 50):
            yield (
                "腾讯行情 " + str(i // 50 + 1),
                12,
                "quotes",
                lambda batch=shares[i : i + 50]: f.tencent(batch),
            )
        cn = [s for s in scope if s.startswith("CNF:")]
        if cn:
            yield "新浪期货", 20, "quotes", lambda: f.domestic(cn)
        for s in [s for s in scope if s.startswith("FUT:") and s not in watch.INDEX]:
            yield "Yahoo · " + s, 60, "quotes", lambda s=s: [f.yahoo(s)]
        for s in [s for s in scope if s.startswith("SPOT:")]:
            yield "OKX 报价 " + s, 8, "quotes", lambda s=s: [f.ticker(s)]
            yield "OKX 深度 " + s, 10, "book", lambda s=s: [f.crypto_book(s)]
        for s in ("SPOT:BTC-USDT", "FUT:GC"):
            yield (
                "走势 " + s,
                300,
                "series",
                lambda s=s: [dict(sym=s, line=f.series(s), ts=int(time.time()))],
            )
        for market in f.UNIVERSE:
            yield "东财公告 · " + market, 120, "events", lambda m=market: f.notices(m)
            for positive in [True, False]:
                yield (
                    "东财 " + market + (" 流入" if positive else " 流出"),
                    90,
                    "flows",
                    lambda m=market, p=positive: f.ranking(m, p),
                )
        yield "CFTC 周持仓", 21600, "flows", f.cot
        yield "东方财富快讯", 45, "events", f.fast
        for k in f.RSS:
            yield (
                k,
                180 if k not in ("Fed 研究", "美联储", "SEC") else 900,
                "events",
                lambda k=k: f.rss(k),
            )
        for i, t in enumerate(("个股研报", "行业专题", "宏观专题")):
            yield "东方财富 · " + t, 1800, "events", lambda i=i: f.reports(i)
        if cf.get("depth_url"):
            yield "授权深度", 5, "book", lambda: f.licensed(cf)
        if cf.get("chief_port"):
            for k in ("HK", "US"):
                symbols = [s for s in shares if s.startswith(k + ":")]
                if symbols:
                    yield (
                        "致富 · " + k,
                        10,
                        "book",
                        lambda k=k, ls=symbols: f.chief_depth(cf["chief_port"], k, ls),
                    )
        if chosen:
            custom = [s for s in shares if s in chosen]
            if custom:

                def one_notice():
                    sym = self.rotate("公告", custom, 1)[0]
                    return f.notices(watch.MARKETS[sym[:2]], sym[3:])

                yield "自选 · 公司公告", 35, "events", one_notice
            for k in ("A股研报", "相关资讯"):
                options = [
                    s
                    for s in chosen
                    if s not in watch.INDEX
                    and s.startswith(
                        ("SH:", "BJ:", "SZ:")
                        if k == "A股研报"
                        else ("SH:", "SZ:", "HK:", "US:", "SPOT:", "FUT:")
                    )
                ]
                if options:

                    def rotate(items=options, key=k):
                        sym = self.rotate(key, items, 1)[0]
                        return (
                            f.reports(0, sym[3:])
                            if key == "A股研报"
                            else f.rss("Yahoo Finance", sym)
                        )

                    yield "自选 · " + k, 90 if k == "A股研报" else 40, "events", rotate

    def run(self, job):
        key, interval, kind, fn = job
        stat = dict(interval=interval)
        try:
            try:
                rows = fn()
            except (requests.Timeout, requests.ConnectionError):
                if kind != "flows" or self.stop.wait(3):
                    raise
                rows = fn()
            with self.lock:
                self.ingest(key, kind, rows)
            stat.update(ok=True, count=len(rows), latest=max(d["ts"] for d in rows))
        except Exception as exc:
            stat.update(ok=False, error=error(exc))
        with self.lock:
            self.running.discard(key)
            stat["at"] = int(time.time())
            self.status[key] = stat
            self.due[key] = time.time() + interval

    def flush(self):
        with self.lock:
            self.save("quotes", {s: self.q[s] for s in self.scope() if s in self.q})
            self.save("flows", self.flows)
            self.db.execute(
                "DELETE FROM events WHERE ts < ?", (time.time() - 100 * 86400,)
            )
            self.db.execute("DELETE FROM cooldown WHERE ts < ?", (time.time() - 86400,))
            self.db.commit()
            self.last_flush = time.time()

    def send(self, manual=False, only=None):
        from .report import deliver

        if not self.sending.acquire(blocking=False):
            return {}
        try:
            with self.lock:
                config = self.settings.copy()
                pending = [e for e in self.pending if time.time() - e["ts"] < 900]
                last = self.last_send.copy()
            due = []
            for k in ["feishu", "wechat", "wecom"]:
                if only and k not in only:
                    continue
                if not config.get(k):
                    continue
                prev = last.get(k, {})
                elapsed = time.time() - prev.get("ts", 0)
                unseen = any(e["collectedAt"] > prev.get("covered", 0) for e in pending)
                if (
                    manual
                    or config["auto"]
                    and elapsed
                    >= (
                        120
                        if prev.get("ok") is False
                        else 60
                        if unseen
                        else config["interval"] * 60
                    )
                ):
                    due.append(k)
            if not due:
                return {}
            snapshot = self.state()
            result = {}
            for k in due:
                try:
                    fresh = {
                        e["id"]
                        for e in pending
                        if e["collectedAt"] > last.get(k, {}).get("covered", 0)
                    }
                    selected = [
                        e for e in reversed(snapshot["events"]) if e["id"] in fresh
                    ]
                    deliver(k, snapshot, config, selected)
                    result[k] = dict(
                        ts=int(time.time()), ok=True, covered=snapshot["now"]
                    )
                except Exception as exc:
                    result[k] = dict(
                        ts=int(time.time()),
                        ok=False,
                        error=error(exc),
                        covered=last.get(k, {}).get("covered", 0),
                    )
                with self.lock:
                    self.last_send[k] = result[k]
                    self.save("last_send", self.last_send)
            return result
        finally:
            self.sending.release()

    def loop(self, once=False):
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            while not self.stop.is_set():
                with self.lock:
                    jobs = list(self.jobs())
                    active = {j[0] for j in jobs}
                    self.status = {k: v for k, v in self.status.items() if k in active}
                    for job in jobs:
                        key = job[0]
                        if (
                            key not in self.running
                            and self.due.get(key, 0) <= time.time()
                        ):
                            self.running.add(key)
                            pool.submit(self.run, job)
                    self.pending = [
                        e for e in self.pending if time.time() - e["ts"] < 900
                    ][-100:]
                    if not once:
                        self.dispatch_model(pool)
                if once:
                    break
                if time.time() - self.last_flush > 60:
                    self.flush()
                if (
                    self.settings["auto"]
                    and time.time() - self.start >= 25
                    and not self.sending.locked()
                    and time.time() > self.due.get("send", 0)
                ):
                    self.due["send"] = time.time() + 10
                    pool.submit(self.send)
                self.stop.wait(2)
        self.flush()
