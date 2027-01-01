"""Read-only watchlists. Never request trading credentials."""

import csv
import io
import json
import re
from urllib.parse import urlsplit

import requests

BROKERS = {"ths": "同花顺", "chief": "致富证券", "fosun": "星财富"}
MARKETS = {
    "SH": "A股",
    "SZ": "A股",
    "BJ": "A股",
    "HK": "港股",
    "US": "美股",
    "FUT": "期货",
    "CNF": "期货",
    "SPOT": "加密",
}
INDEX = {
    "SH:000001": "上证指数",
    "HK:HSI": "恒生指数",
    "US:SPX": "标普 500",
    "FUT:GC": "纽约黄金",
    "SPOT:BTC-USDT": "比特币",
}
DEFAULTS = [
    "US:AAPL",
    "US:NVDA",
    "HK:00700",
    "SH:600519",
    "SZ:300750",
    "CNF:AU0",
    "FUT:CL",
    "SPOT:ETH-USDT",
]
MAX_WATCH = 200


def symbol(raw, hint=""):
    s = str(raw).strip().strip("'\"").upper()
    hint = str(hint).strip().upper()
    if not s or len(s) > 36:
        raise ValueError("代码为空或过长")
    hint = {
        "沪市": "SH",
        "沪A": "SH",
        "上交所": "SH",
        "深市": "SZ",
        "深A": "SZ",
        "深交所": "SZ",
        "美股": "US",
        "港股": "HK",
        "NASDAQ": "US",
        "NYSE": "US",
        "HKEX": "HK",
        "SEHK": "HK",
        "XHKG": "HK",
        "XNAS": "US",
        "XNYS": "US",
        "SSE": "SH",
        "SZSE": "SZ",
        "SS": "SH",
        "1": "SH",
        "0": "SZ",
        "116": "HK",
        "105": "US",
        "106": "US",
        "107": "US",
    }.get(hint, hint)
    if ":" in s:
        hint, s = s.split(":", 1)
    elif re.fullmatch(r"[\w-]+\.(SH|SS|SZ|BJ|HK|US|OQ|N)", s):
        s, hint = s.rsplit(".", 1)
        hint = {"SS": "SH", "OQ": "US", "N": "US"}.get(hint, hint)
    elif m := re.fullmatch(r"(SH|SZ|BJ|HK|US)[.]?(\d+)", s):
        hint, s = m.groups()
    elif s.endswith("=F"):
        hint, s = "FUT", s[:-2]
    elif not hint or hint == "A股":
        if re.fullmatch("[0-9]{6}", s):
            hint = (
                "SH"
                if s[0] in "569" and not s.startswith("92")
                else ("BJ" if s[0] in "48" or s.startswith("92") else "SZ")
            )
        elif re.fullmatch("[0-9]{1,5}", s):
            hint = "HK"
        elif re.fullmatch("[A-Z0-9]+-(USDT|USDC|USD)", s):
            hint = "SPOT"
        else:
            hint = "US"
    if hint in ("SH", "SZ", "BJ") and re.fullmatch("[0-9]{1,6}", s):
        s = s.zfill(6)
    elif hint == "HK" and re.fullmatch("[0-9]{1,5}", s):
        s = s.zfill(5)
    elif (
        hint == "HK"
        and s == "HSI"
        or hint == "US"
        and re.fullmatch("[A-Z][A-Z0-9.-]{0,11}", s)
        or hint == "FUT"
        and re.fullmatch("[A-Z0-9]{1,12}", s)
        or hint == "CNF"
        and re.fullmatch("[A-Z]{1,3}[0-9]{1,4}", s)
        or hint == "SPOT"
        and re.fullmatch("[A-Z0-9]{2,15}-(USDT|USDC|USD)", s)
    ):
        pass
    else:
        raise ValueError("不支持的代码或市场，请检查前缀")
    return f"{hint}:{s}"


def convert(origin, row):
    if isinstance(row, str):
        return symbol(row)
    if not isinstance(row, dict):
        raise ValueError("列表格式错误")
    keys = {
        "ths": ("stockcode", "证券代码", "股票代码"),
        "chief": ("stock code", "stockno", "股份代號", "股票編號"),
        "fosun": ("stock_code", "securitycode", "security_code", "ticker"),
    }
    d = {str(k).lower().strip(): v for k, v in row.items()}
    ident = next(
        (
            d[k]
            for k in (
                *keys.get(origin, ()),
                "symbol",
                "code",
                "代码",
                "代號",
                "证券代码",
                "股票代码",
                "股份代號",
            )
            if k in d
        ),
        None,
    )
    if ident is None:
        raise ValueError("缺少代码列")
    hint = next(
        (
            d[k]
            for k in ("market", "exchange", "市场", "市場", "交易所", "marketcode")
            if k in d
        ),
        "",
    )
    return symbol(ident, hint)


def parse(origin, raw):
    if origin not in (*BROKERS, "manual"):
        raise ValueError("无此渠道")
    if isinstance(raw, str):
        raw = raw.lstrip("\ufeff").strip()
        if raw.startswith(("[", "{")):
            raw = json.loads(raw)
        else:
            raw = raw.replace("\t", ",").replace("，", ",")
            rows = [r for r in csv.reader(io.StringIO(raw)) if r and r[0].strip()]
            if rows and re.search(
                "代码|代號|編號|symbol|code|ticker|market|exchange|stockno|市场|市場",
                ",".join(rows[0]),
                re.IGNORECASE,
            ):
                raw = [dict(zip(rows[0], r)) for r in rows[1:]]
            else:
                raw = [s for r in rows for v in r for s in v.split()]
    if isinstance(raw, dict):
        raw = raw.get("data", raw.get("symbols", raw.get("watchlist")))
    if isinstance(raw, dict):
        raw = raw.get("list", raw.get("items", raw.get("symbols")))
    if not isinstance(raw, list) or not raw:
        raise ValueError("自选列表为空，请核对导出格式")
    result = []
    for i, item in enumerate(raw, 1):
        try:
            result.append(convert(origin, item))
        except ValueError as e:
            raise ValueError(f"第 {i} 项：{e}") from None
    return list(dict.fromkeys(result))


def bridge(url, token=""):
    u = urlsplit(url)
    if (
        not u.hostname
        or u.username
        or u.password
        or not (
            u.scheme == "https"
            or u.scheme == "http"
            and u.hostname in ("127.0.0.1", "localhost", "::1")
        )
    ):
        raise ValueError("仅支持 HTTPS 或本机只读桥")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with requests.get(
        url, headers=headers, timeout=(4, 10), allow_redirects=False, stream=True
    ) as r:
        if r.status_code != 200:
            raise RuntimeError("接口请求失败")
        buf = r.raw.read(2_000_001, decode_content=True)
        if len(buf) > 2_000_000:
            raise ValueError("响应过大")
        return json.loads(buf)


def sync(origin, config):
    if origin not in BROKERS:
        raise ValueError("请选择券商")
    return parse(origin, bridge(config[origin + "_url"], config.get(origin + "_token")))
