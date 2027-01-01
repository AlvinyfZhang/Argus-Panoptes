"""Public snapshots and optional licensed depth, all timestamps in UTC seconds."""

import datetime as dt
import html
import math
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import requests

from .watch import INDEX, MARKETS, bridge, symbol

CN = ZoneInfo("Asia/Shanghai")
NY = ZoneInfo("America/New_York")
EM = "https://push2.eastmoney.com/api/qt/"
OK = "https://www.okx.com/api/v5/market/"
RSS = {
    "CNBC": ("美股", "快讯", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    "SCMP": ("港股", "快讯", "https://www.scmp.com/rss/92/feed"),
    "Investing": ("期货", "快讯", "https://www.investing.com/rss/news_11.rss"),
    "Cointelegraph": ("加密", "快讯", "https://cointelegraph.com/rss"),
    "美联储": ("宏观", "公告", "https://www.federalreserve.gov/feeds/press_all.xml"),
    "SEC": ("美股", "公告", "https://www.sec.gov/news/pressreleases.rss"),
    "Fed 研究": ("宏观", "专题", "https://www.federalreserve.gov/feeds/feds.xml"),
}


def get(url, params=None, headers=None):
    with requests.get(
        url,
        params=params,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; ArgusPanoptes/1.0)",
            **(headers or {}),
        },
        timeout=(5, 16),
        stream=True,
    ) as r:
        r.raise_for_status()
        data = r.raw.read(5_000_001, decode_content=True)
        if len(data) > 5_000_000:
            raise ValueError("数据过大")
        return data


def js(*args):
    import json

    return json.loads(get(*args))


def stamp(s, zone=CN):
    return int(
        dt.datetime.fromisoformat(s[:19].replace("/", "-"))
        .replace(tzinfo=zone)
        .timestamp()
    )


def num(x):
    n = float(x)
    if not math.isfinite(n):
        raise ValueError("无效数值")
    return n


def quote(sym, name, last, prev, ts, source, series=None, **extra):
    last, prev = num(last), num(prev)
    if prev <= 0 or last <= 0 or int(ts) <= 0:
        raise ValueError("报价不完整")
    return dict(
        sym=sym,
        name=INDEX.get(sym, name),
        market=MARKETS[sym.split(":")[0]],
        last=last,
        pct=round(100 * (last / prev - 1), 3),
        ts=int(ts),
        source=source,
        series=series or [],
        **extra,
    )


def yahoo(sym):
    k, c = sym.split(":")
    code = {"US:SPX": "^GSPC", "SH:000001": "000001.SS", "HK:HSI": "^HSI"}.get(
        sym, c + "=F" if k == "FUT" else c
    )
    data = js(
        "https://query1.finance.yahoo.com/v8/finance/chart/" + code,
        {"interval": "5m", "range": "1d"},
    )["chart"]["result"][0]
    m = data["meta"]
    line = [
        num(x) for x in data["indicators"]["quote"][0].get("close", []) if x is not None
    ]
    return quote(
        sym,
        {"CL": "WTI 原油", "SI": "白银", "ES": "标普期指", "NQ": "纳指期货"}.get(
            c, m.get("shortName", c)
        ),
        m["regularMarketPrice"],
        m["chartPreviousClose"],
        m["regularMarketTime"],
        "Yahoo Finance",
        line[-120:],
        period="5 分线",
    )


def tencent(symbols):
    keys = {s.replace(":", "")[:2].lower() + s[3:]: s for s in symbols}
    data = get("https://qt.gtimg.cn/q=" + ",".join(keys)).decode("gb18030", "replace")
    out = []
    for k, row in re.findall(r'v_([\w.-]+)="([^"]+)"', data):
        try:
            f = row.split("~")
            if k not in keys:
                continue
            t = (
                stamp(f[30], NY if k.startswith("us") else CN)
                if len(f[30]) > 14
                else int(
                    dt.datetime.strptime(f[30], "%Y%m%d%H%M%S")
                    .replace(tzinfo=CN)
                    .timestamp()
                )
            )
            q = quote(keys[k], f[1], f[3], f[4], t, "腾讯行情", vol=num(f[36]))
            if k[:2] in ["sh", "sz", "bj"]:
                q["book"] = book(
                    q["sym"],
                    t,
                    "腾讯行情 · 五档",
                    [[f[i], f[i + 1]] for i in range(9, 19, 2)],
                    [[f[i], f[i + 1]] for i in range(19, 29, 2)],
                    unit="手",
                )
            out.append(q)
        except (IndexError, KeyError, ValueError):
            continue
    return out


def domestic(symbols):
    data = get(
        "https://hq.sinajs.cn/list="
        + ",".join("nf_" + s.split(":")[1] for s in symbols),
        headers={"Referer": "https://finance.sina.com.cn/"},
    ).decode("gb18030", "replace")
    out = []
    for k, row in re.findall(r'nf_(\w+)="([^"]+)"', data):
        try:
            f = row.split(",")
            ts = stamp(f[17] + " " + f[1].zfill(6))
            out.append(
                quote(
                    "CNF:" + k,
                    f[0],
                    f[8],
                    f[10],
                    ts,
                    "新浪期货 · 昨结",
                    vol=num(f[14]),
                    oi=num(f[13]),
                )
            )
        except (ValueError, IndexError):
            continue
    return out


def book(sym, ts, source, bids, asks, trades=None, unit="股"):
    def levels(rows, desc):
        return sorted(
            [[num(p), num(q)] for p, q, *_ in rows if num(p) > 0 and num(q) > 0],
            reverse=desc,
        )[:10]

    return dict(
        sym=sym,
        ts=int(ts),
        source=source,
        bids=levels(bids, True),
        asks=levels(asks, False),
        trades=trades or [],
        unit=unit,
    )


def okx(sym, method, **params):
    return js(OK + method, {"instId": sym.split(":")[1], **params})["data"]


def ticker(sym):
    m = okx(sym, "ticker")[0]
    return quote(
        sym,
        sym.split(":")[1],
        m["last"],
        m["open24h"],
        int(m["ts"]) // 1000,
        "OKX · 24h",
    )


def candles(sym):
    return [num(k[4]) for k in reversed(okx(sym, "candles", bar="5m", limit=96))]


def series(sym):
    if sym.startswith("SPOT:"):
        return candles(sym)
    code = sym.split(":")[1] + "=F"
    data = js(
        "https://query1.finance.yahoo.com/v8/finance/chart/" + code,
        {"interval": "1d", "range": "3mo"},
    )["chart"]["result"][0]
    return [num(x) for x in data["indicators"]["quote"][0]["close"] if x is not None][
        -96:
    ]


def tape(rows):
    out = []
    for t in rows[:100]:
        if t["side"] in ("buy", "sell") and num(t["px"]) > 0 and num(t["sz"]) > 0:
            ts = int(t["ts"])
            out.append(
                dict(
                    ts=ts // 1000 if ts > 10**11 else ts,
                    px=num(t["px"]),
                    sz=num(t["sz"]),
                    side=t["side"],
                )
            )
    return out


def crypto_book(sym):
    b = okx(sym, "books", sz=10)[0]
    trades = tape(okx(sym, "trades", limit=100))
    return book(
        sym,
        int(b["ts"]) // 1000,
        "OKX",
        b["bids"],
        b["asks"],
        trades,
        sym.split(":")[1].split("-")[0],
    )


def chief_depth(port, market, syms):
    ids = {str(int(s[3:])) if market == "HK" else s[3:]: s for s in syms}
    url = f"http://127.0.0.1:{int(port)}/api/v1/quote/symbol/basic/getDepth"
    with requests.Session() as client:
        client.trust_env = False
        resp = client.post(
            url,
            json={"exchange": market, "symbolIds": list(ids)},
            timeout=5,
            allow_redirects=False,
        )
        if resp.status_code != 200:
            raise ValueError("本机网关未就绪")
        data = resp.json()
        if data["code"] != 0:
            raise ValueError("请检查授权")
        return [
            book(ids[k], v["t"], "Chief Open Link", v["b"], v["a"])
            for k, v in data["data"].items()
            if k in ids
        ]


def licensed(config):
    data = bridge(config["depth_url"], config.get("depth_token"))
    return [
        book(
            symbol(d["symbol"]),
            d["ts"],
            "授权深度",
            d["bids"],
            d["asks"],
            tape(d.get("trades", [])),
            str(d.get("unit", "股"))[:8],
        )
        for d in data["books"]
    ]


UNIVERSE = {
    "A股": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
    "港股": "m:128+t:3,m:128+t:4,m:128+t:1,m:128+t:2",
    "美股": "m:105,m:106,m:107",
}


def ranking(market, positive):
    data = js(
        EM + "clist/get",
        {
            "fid": "f62",
            "po": int(positive),
            "pz": 10,
            "pn": 1,
            "fltt": 2,
            "invt": 2,
            "fields": "f12,f14,f62,f124",
            "fs": UNIVERSE[market],
        },
    )["data"]["diff"]
    out = []
    for d in data.values() if isinstance(data, dict) else data:
        if d.get("f62") in ("-", None, 0) or d.get("f124") in ("-", None, 0):
            continue
        val = num(d["f62"])
        if (val > 0) != positive:
            continue
        out.append(
            dict(
                market=market,
                name=d["f14"],
                code=d["f12"],
                amount=val,
                ts=int(d["f124"]),
                kind="主力估算",
                unit={"A股": "元", "港股": "港元", "美股": "美元"}[market],
            )
        )
    return out


def cot():
    fields = "market_and_exchange_names,report_date_as_yyyy_mm_dd,noncomm_positions_long_all,noncomm_positions_short_all,cftc_contract_market_code"
    names = {
        "088691": "黄金",
        "067651": "WTI 原油",
        "084691": "白银",
        "13874A": "E-mini 标普",
        "099741": "欧元",
        "133741": "比特币",
    }
    data = js(
        "https://publicreporting.cftc.gov/resource/6dca-aqww.json",
        {
            "$select": fields,
            "$where": "cftc_contract_market_code in ("
            + ",".join("'" + k + "'" for k in names)
            + ")",
            "$order": "report_date_as_yyyy_mm_dd DESC",
            "$limit": 48,
        },
    )
    prev = {}
    out = []
    for d in data:
        k = d["cftc_contract_market_code"]
        net = int(d["noncomm_positions_long_all"]) - int(
            d["noncomm_positions_short_all"]
        )
        if k not in prev:
            prev[k] = (
                net,
                d["report_date_as_yyyy_mm_dd"],
                d["market_and_exchange_names"],
            )
        elif prev[k]:
            cur, date, full = prev[k]
            out.append(
                dict(
                    market="期货",
                    name=names[k],
                    code=k,
                    amount=cur - net,
                    ts=stamp(date),
                    kind="CFTC 非商业净持仓周变动",
                    unit="张",
                    full=full,
                )
            )
            prev[k] = None
    return out


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]*>", "", text or ""))).strip()


def event(title, ts, market, category, source, url, summary="", sym="", **extra):
    return dict(
        title=clean(title)[:200],
        ts=int(ts),
        market=market,
        category=category,
        source=source,
        url=url if re.match(r"^https?://", url) else "",
        summary=clean(summary)[:320],
        sym=sym,
        **extra,
    )


def rss(source, sym=""):
    if sym:
        k, c = sym.split(":")
        code = {
            "HK": c.lstrip("0").zfill(4) + ".HK",
            "SH": c + ".SS",
            "SZ": c + ".SZ",
            "FUT": c + "=F",
            "SPOT": c.split("-")[0] + "-USD",
        }.get(k, c)
        market, category, url = (
            MARKETS[k],
            "快讯",
            "https://feeds.finance.yahoo.com/rss/2.0/headline?s="
            + code
            + "&region=US&lang=en-US",
        )
    else:
        market, category, url = RSS[source]
    out = []
    for item in ET.fromstring(get(url)).findall(".//item")[:25]:
        try:
            t = (
                stamp(item.findtext("pubDate"), dt.UTC)
                if source == "Investing"
                else parsedate_to_datetime(item.findtext("pubDate")).timestamp()
            )
            e = event(
                item.findtext("title"),
                t,
                market,
                category,
                source,
                item.findtext("link", ""),
                item.findtext("description"),
                sym,
            )
            if e["title"]:
                out.append(e)
        except (ValueError, TypeError, AttributeError):
            continue
    return out


def fast():
    url = "https://np-listapi.eastmoney.com/comm/web/getFastNewsList"
    rows = js(
        url,
        dict(
            client="web",
            biz="web_724",
            fastColumn=102,
            sortEnd="",
            pageSize=50,
            req_trace=1,
        ),
    )["data"]["fastNewsList"]
    out = []
    for d in rows:
        title = d.get("title") or d["summary"][:65]
        market = next(
            (
                m
                for m, p in [
                    ("港股", "港股|港交所|恒生"),
                    ("美股", "美股|纳指|标普|道指"),
                    ("加密", "比特币|以太坊|加密货币"),
                    ("期货", "期货|原油|黄金|沪金"),
                    ("A股", "A股|沪市|深交所|上交所|科创板|涨停|北交所|沪深"),
                ]
                if re.search(p, title)
            ),
            "宏观",
        )
        out.append(
            event(
                title,
                stamp(d["showTime"]),
                market,
                "快讯",
                "东方财富",
                f"https://finance.eastmoney.com/a/{d['code']}.html",
                d["summary"].replace(f"【{title}】", ""),
                flag=bool(d.get("titleColor")),
            )
        )
    return out


def reports(kind, code=None):
    today = dt.datetime.now(CN).date()
    params = dict(
        industryCode="*",
        pageSize=35,
        pageNo=1,
        qType=kind,
        beginTime=str(today - dt.timedelta(days=90 if code else 14)),
        endTime=str(today),
    )
    if code:
        params["code"] = code
    rows = js("https://reportapi.eastmoney.com/report/list", params)["data"]
    out = []
    for d in rows:
        name = d.get("stockName") or ""
        stock = d.get("stockCode") or ""
        if code and stock != code:
            continue
        sym = symbol(stock) if re.fullmatch("[0-9]{6}", stock) else ""
        path = "info"
        url = f"https://data.eastmoney.com/report/{path}/{d['infoCode']}.html"
        out.append(
            event(
                (name + " · " if name else "") + d["title"],
                stamp(d["publishDate"]),
                "A股" if kind != 2 else "宏观",
                "研报" if not kind else "专题",
                d["orgSName"] or d["orgName"],
                url,
                "机构评级：" + d["emRatingName"]
                if d.get("emRatingName")
                else "研报索引 · 点击查看原文及假设",
                sym,
            )
        )
    return out


def notices(market, code=None):
    typ = {"A股": "A", "港股": "H", "美股": "U"}[market]
    params = dict(sr=-1, page_size=50, page_index=1, client_source="web", ann_type=typ)
    if code:
        params["stock_list"] = code
    rows = js("https://np-anotice-stock.eastmoney.com/api/security/ann", params)[
        "data"
    ]["list"]
    out = []
    for d in rows:
        if not d["codes"]:
            continue
        entity = d["codes"][0]
        ticker = entity["stock_code"]
        if code and ticker != code:
            continue
        if typ == "A" and (
            not re.fullmatch("[0-9]{6}", ticker) or entity.get("ann_type") == "SB"
        ):
            continue
        try:
            sym = symbol(ticker, market)
        except ValueError:
            continue
        title = d["title"]
        name = entity.get("short_name") or ticker
        if not title.startswith(name):
            title = name + " · " + title
        url = f"https://data.eastmoney.com/notices/detail/{ticker}/{d['art_code']}.html"
        columns = " / ".join(i["column_name"] for i in d.get("columns", []))
        out.append(
            event(
                title,
                stamp(d.get("display_time") or d["notice_date"]),
                market,
                "公告",
                "东财公告",
                url,
                columns,
                sym,
            )
        )
    return out
