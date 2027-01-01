import base64
import datetime
import hashlib
import hmac
import html
import io
import os
import time
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

from .feeds import CN


def clock(ts):
    return datetime.datetime.fromtimestamp(ts, CN).strftime("%m/%d %H:%M")


def select(state, pending=()):
    recent = [e for e in state["events"] if 0 <= state["now"] - e["ts"] < 86400]
    recent.sort(
        key=lambda e: (bool(e["related"]), e["priority"], e["ts"]), reverse=True
    )
    items = list(reversed(pending))[:3]
    for diverse in (True, False):
        for e in recent:
            if len(items) >= 3:
                return items
            if any(
                a["id"] == e["id"] or (e["sym"] and a["sym"] == e["sym"]) for a in items
            ):
                continue
            if diverse and any(a["market"] == e["market"] for a in items):
                continue
            items.append(e)
    return items


def markets(s):
    result = []
    for q in s["quotes"]:
        if q["sym"] in s["indices"]:
            age = s["now"] - q["ts"]
            result.append(
                (
                    q["name"],
                    f"{q['last']:,.2f}",
                    q["pct"],
                    clock(q["ts"]),
                    age > 180 or age < 0,
                )
            )
    return result


def tops(s):
    rows = []
    for m in ["A股", "港股", "美股", "期货", "加密"]:
        g = [d for d in s["flows"] if d["market"] == m]
        if g:
            d = max(g, key=lambda x: abs(x["amount"]))
            rows.append(
                f"{m} · {d['name'][:10]} {d['kind']} {d['amount']:+,.0f} {d['unit']}  {clock(d['ts'])}"
            )
    return rows


@lru_cache
def font(size):
    for path in (
        os.getenv("ARGUS_FONT", ""),
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
    ):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    raise RuntimeError("请指定 ARGUS_FONT 中文字体路径")


def png(s, pending=()):
    canvas = Image.new("RGB", (1000, 1650), "#f3f5fa")
    d = ImageDraw.Draw(canvas)
    dark = "#152744"
    sub = "#475a76"

    def label(x, y, value, size=24, color=dark, width=910):
        v = str(value)
        if d.textlength(v, font=font(size)) > width:
            while v and d.textlength(v + "…", font=font(size)) > width:
                v = v[:-1]
            v += "…"
        d.text((x, y), v, font=font(size), fill=color, anchor="lt")

    d.rectangle((0, 0, 1000, 154), fill=dark)
    label(46, 34, "ARGUS   /   跨市场情报", 38, "white")
    label(
        46,
        99,
        clock(s["now"])
        + " 北京时间    ·    公开快照可能延迟    ·    * 超过 3 分钟或时钟异常",
        21,
        "#bbd1ec",
    )
    y = 185
    label(46, y, "市场概览    /    较前收或昨结，币种为 24h", 23, sub)
    y += 48
    for name, price, pct, at, old in markets(s):
        color = "#d04242" if pct > 0 else "#07816e" if pct < 0 else sub
        label(46, y, name, 26)
        label(239, y, price, 25)
        label(432, y, f"{pct:+.2f}%", 25, color)
        x = 650
        z = int(min(100, abs(pct) * 23))
        if z:
            d.rounded_rectangle(
                (
                    min(x, x + z if pct > 0 else x - z),
                    y + 5,
                    max(x, x + z if pct > 0 else x - z),
                    y + 20,
                ),
                4,
                color,
            )
        d.line((x, y, x, y + 25), fill=sub, width=2)
        label(776, y, at + (" *" if old else ""), 20, sub)
        y += 47
    if not markets(s):
        label(46, y, "等待报价")
        y += 44
    y += 15
    label(46, y, "资金与持仓    /    各市场样本绝对值最大项，口径不可相加", 23, sub)
    y += 48
    for row in tops(s):
        label(46, y, row, 22)
        y += 40
    y += 18
    label(46, y, "近 24 小时    /    重点跟踪", 23, sub)
    y += 48
    for e in select(s, pending):
        d.rounded_rectangle((36, y, 964, y + 193), 18, "white")
        label(
            58,
            y + 18,
            f"{e['direction']}  ·  {e['market']}  /  {e['source']}  ·  {clock(e['ts'])}  ·  研判置信度{e['confidence']}",
            20,
            "#335fb1",
            875,
        )
        label(58, y + 58, e["title"], 25, dark, 875)
        label(58, y + 108, "跟进   " + e["entryPoint"], 21, sub, 875)
        label(58, y + 149, "风险   " + e["risk"], 21, sub, 875)
        y += 208
    if not select(s, pending):
        label(46, y, "本期暂无符合条件的事件")
        y += 52
    label(
        46,
        y + 15,
        "公开数据与规则研判仅供研究，不代表交易指令。详见本机看板及来源。",
        20,
        sub,
    )
    buf = io.BytesIO()
    canvas.crop((0, 0, 1000, y + 70)).save(buf, "PNG")
    return buf.getvalue()


def payload(channel, s, c, pending=()):
    title = "Argus 跨市场" + ("预警" if pending else "简报") + " · " + clock(s["now"])
    summary = []
    for name, price, pct, ts, old in markets(s):
        summary.append(
            f"{name}  {price}  {pct:+.2f}%  {ts}"
            + (" 旧快照" if old else "")
            + "  "
            + ("▲" if pct > 0 else "▼" if pct < 0 else "·")
            + "▮" * min(10, round(abs(pct) * 2))
        )
    parts = [
        "【市场概览 · 每格约 0.5%，上限 5%】\n" + "\n".join(summary),
        "【资金与持仓 · 分市场最大绝对值样本】\n" + "\n".join(tops(s)),
    ]
    for e in select(s, pending):
        parts.append(
            f"【{e['direction']} · {e['market']}】{e['title'][:88]}\n{e['source']} · {clock(e['ts'])} · 研判置信度{e['confidence']}\n跟进  {e['entryPoint']}\n风险  {e['risk']}"
            + ("\n" + e["context"] if e.get("context") else "")
            + (
                "\n模型复核 · "
                + e["review"]["model"]
                + "　"
                + e["review"]["signal"]
                + "\n核实　"
                + e["review"]["check"]
                if e.get("review")
                else ""
            )
        )
    parts.append("北京时间 · 报价可能延迟 · 仅供研究，不自动交易")
    if channel == "feishu":
        card = {
            "header": {
                "template": "orange" if pending else "blue",
                "title": {"tag": "plain_text", "content": title},
            },
            "elements": [],
        }
        for p in parts:
            if card["elements"]:
                card["elements"].append({"tag": "hr"})
            card["elements"].append(
                {"tag": "div", "text": {"tag": "plain_text", "content": p}}
            )
        body = {"msg_type": "interactive", "card": card}
        if c.get("secret"):
            ts = str(int(time.time()))
            sign = hmac.new(
                (ts + "\n" + c["secret"]).encode(), b"", hashlib.sha256
            ).digest()
            body.update(timestamp=ts, sign=base64.b64encode(sign).decode())
        return c["feishu"], body
    if channel == "wechat":
        rows = "".join(
            "<tr><td>"
            + html.escape(n)
            + "</td><td>"
            + price
            + '</td><td style="color:'
            + ("#c33" if pct > 0 else "#087d63")
            + '">'
            + f"{pct:+.2f}%</td><td>{at}"
            + (" 旧" if old else "")
            + "</td></tr>"
            for n, price, pct, at, old in markets(s)
        )
        content = (
            '<table style="width:100%">'
            + rows
            + "</table>"
            + "".join(
                "<hr><p>" + html.escape(p).replace("\n", "<br>") + "</p>"
                for p in parts[1:]
            )
        )
        return "https://www.pushplus.plus/send", dict(
            token=c["wechat"],
            title=title,
            content=content,
            template="html",
            channel="wechat",
        )
    if channel == "wecom":
        img = png(s, pending)
        return c["wecom"], dict(
            msgtype="image",
            image={
                "base64": base64.b64encode(img).decode(),
                "md5": hashlib.md5(img, usedforsecurity=False).hexdigest(),
            },
        )
    raise ValueError("渠道未知")


def deliver(channel, s, c, pending):
    url, body = payload(channel, s, c, pending)
    r = requests.post(url, json=body, timeout=(4, 10), allow_redirects=False)
    if r.status_code != 200:
        raise RuntimeError("请求失败")
    result = r.json()
    code = result.get("code", result.get("errcode", result.get("StatusCode")))
    if code != (200 if channel == "wechat" else 0):
        raise RuntimeError("平台拒收")
