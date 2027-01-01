"""Deterministic, explanatory watch signals. No trade execution."""

import re

from .feeds import event

FRESH = 180
RULES = [
    (
        "不再回购|终止回购|取消回购|不及预期|低于预期|暂停买卖|被冻结|下修|资不抵债|破产|misses estimates|suspend.{0,8}trading",
        "风险",
        "原有预期可能落空，留意交易受限。",
        "消息涉及的范围或比例仍需核对。",
        "先确认生效日期和受影响金额，再评估是否降低相关敞口。",
    ),
    (
        "油轮|霍尔木兹|opec|原油库存|减产|限产|crude oil|oil prices|oil surges|shipping lane",
        "双向",
        "供应扰动可能影响能源期货与运输成本。",
        "若航运恢复或库存足以缓冲，风险溢价可能回落。",
        "核对官方库存、现货升贴水和近远月价差，避免单凭消息追价。",
    ),
    (
        "关税|tariff",
        "双向",
        "贸易成本变化可能改变进口商毛利和出口订单。",
        "最终影响取决于豁免、提价能力和供应链调整。",
        "先查生效时间及覆盖品类，比较相关公司的地区收入占比。",
    ),
    (
        "黑客|hack\\b|exploit\\b",
        "风险",
        "安全事件可能影响平台可用性和客户信任。",
        "漏洞披露不代表已发生损失。",
        "核实官方安全通告、受影响范围与资金损失，再评估相关敞口。",
    ),
    (
        "调查|违约|退市|处罚|爆仓|停牌|制裁|风险警示|诉讼|下调评级|亏损|黑客|hack\\b|charges\\b|fraud|default\\b|probe\\b|downgrad|delist|bankrupt|liquidation",
        "风险",
        "合规、信用或流动性可能承压。",
        "若后续澄清，价格可能迅速修复。",
        "核对监管原文和敞口，澄清前避免新增杠杆。",
    ),
    (
        "降息|加息|利率决议|通胀|非农|关税|央行|美联储|fomc|inflation|payroll|tariff|rate cut|rate hike",
        "双向",
        "政策预期变化可能重估利率敏感资产。",
        "消息可能已计价，汇率和利率也可能给出相反信号。",
        "先比较公布值和预期，再用美元与美债收益率验证方向。",
    ),
    (
        "回购|增持|上调评级|中标|预增|超预期|buyback|repurchase|upgrad|beats estimates",
        "机会",
        "潜在正向催化，需验证兑现条件。",
        "公告计划可能未执行，短期估值可能已透支。",
        "核对金额占比与执行期限，量价确认后再评估分批参与。",
    ),
    (
        "减持|预减|解禁|暴跌|跳水|跌停|plunge|profit warning|selloff|cuts guidance",
        "风险",
        "卖压或盈利预期可能恶化。",
        "短期波动也可能来自一次性因素。",
        "核对公告和成交量，评估集中度，避免盲目补仓。",
    ),
    (
        "财报|营收|业绩|earnings|profit|revenue|并购|收购|合并|merger|acqui[rs]",
        "双向",
        "基本面预期可能调整。",
        "标题未必反映现金流、一次性损益或并购条款。",
        "对照上季与市场预期，核实指引变化后再调整观察优先级。",
    ),
]


def analyse(e, watch, quotes):
    e = dict(e)
    title = e["title"]
    text = title + " " + e["summary"]
    hits = set([e["sym"]]) if e["sym"] in watch else set()
    for s in watch:
        prefix, code = s.split(":")
        name = quotes.get(s, {}).get("name", "")
        if (len(name) >= 3 and name in text) or (
            len(code) >= 3
            and prefix not in ("FUT", "CNF")
            and re.search(
                r"(?<![\w.])" + re.escape(code) + r"(?![\w.])",
                text,
                re.IGNORECASE | re.ASCII,
            )
        ):
            hits.add(s)
    e["related"] = sorted(hits)
    if "signal" in e:
        return e
    official = e["source"] in ("SEC", "美联储", "Fed 研究")
    result = next((r[1:] for r in RULES if re.search(r[0], title, re.IGNORECASE)), None)
    if re.search("辟谣|否认|澄清|传闻|网传|rumou?r|denies", title, re.IGNORECASE):
        direction, signal, risk, action = (
            "跟踪",
            "信息仍存在争议。",
            "单一标题可能遗漏否定语境。",
            "先核实原文和独立来源。",
        )
    elif result:
        direction, signal, risk, action = result
    elif e["category"] in ("研报", "专题"):
        direction, signal, risk, action = (
            "跟踪",
            "可作为研究假设的补充。",
            "作者的预测依赖估值和样本假设。",
            "先读原报告，核对基准情景、盈利假设及下行空间。",
        )
    else:
        direction, signal, risk, action = (
            "跟踪",
            "未识别明确方向。",
            "单一来源或标题可能缺少上下文。",
            "查阅原文并等待独立来源确认，暂不据此改变仓位。",
        )
    score = (
        30
        + 25 * bool(result)
        + 25 * bool(hits)
        + 15 * official
        + 10 * bool(e.get("flag"))
        + 10 * (direction == "风险")
    )
    e.update(
        direction=direction,
        signal=signal,
        risk=risk,
        entryPoint=action,
        priority=min(score, 100),
        confidence="中" if official else "低",
        basis="标题规则" if result else "资料归档",
    )
    return e


def alert(q, delta, window):
    up = delta > 0
    return event(
        f"{q['name']} · {window} {delta:+.2f}%",
        q["ts"],
        q["market"],
        "异动",
        q["source"],
        "",
        f"{q['sym']} 最新 {q['last']:g}，{window}变动 {delta:+.2f}%。",
        q["sym"],
        direction="机会" if up else "风险",
        signal="上行动量触发观察阈值。" if up else "下行波动触发防守阈值。",
        risk="价格可能因消息、低流动性或换月跳空而反转。",
        entryPoint="等待回踩企稳并核对成交量，突破失效则撤销观察。"
        if up
        else "核查公告和杠杆风险，未企稳前避免摊低成本。",
        priority=92,
        confidence="低",
        basis="价格阈值",
        key=f"{q['sym']}:{window}:{up}",
    )


def movement(q, history, now, config):
    if not 0 <= now - q["ts"] <= FRESH:
        return
    prev = next(
        ((ts, last) for ts, last in reversed(history) if 270 <= q["ts"] - ts <= 360),
        None,
    )
    if prev:
        delta = round(100 * (q["last"] / prev[1] - 1), 9)
        if abs(delta) >= config["rapid_pct"]:
            return alert(q, delta, "约5分钟")
    if abs(q["pct"]) >= config["day_pct"]:
        return alert(q, q["pct"], "24h" if q["market"] == "加密" else "较基准")


def imbalance(b):
    t = b["trades"]
    if not t:
        return
    amount = sum(v["px"] * v["sz"] * (1 if v["side"] == "buy" else -1) for v in t)
    return dict(
        market="加密",
        name=b["sym"].split(":")[1],
        code=b["sym"],
        amount=amount,
        ts=max(v["ts"] for v in t),
        kind=f"最近{len(t)}笔主动买卖差",
        unit=b["sym"].split("-")[-1],
    )


def flow_alert(d, now, config):
    if not 0 <= now - d["ts"] <= FRESH or d["market"] == "期货":
        return
    val = d["amount"]
    crypto = d["market"] == "加密"
    if abs(val) < (config["crypto_flow"] if crypto else config["stock_flow"]):
        return
    if crypto and d["unit"] not in ("USDT", "USD", "USDC"):
        return
    up = val > 0
    sym = (
        d["code"]
        if crypto
        else (
            "HK:"
            if d["market"] == "港股"
            else "US:"
            if d["market"] == "美股"
            else "SH:"
            if d["code"].startswith(("6", "5"))
            else "SZ:"
        )
        + d["code"]
    )
    return event(
        f"{d['name']} · {d['kind']} {val:+,.0f} {d['unit']}",
        d["ts"],
        d["market"],
        "资金",
        "OKX" if crypto else "东方财富",
        "",
        "近期主动买入成交额减主动卖出成交额。"
        if crypto
        else "供应商按订单规模估算，非可识别的机构账户流向。",
        sym,
        direction="机会" if up else "风险",
        signal="买方成交占优，关注能否延续。" if up else "卖方成交占优，留意短线压力。",
        risk="样本窗口、拆单或对冲可能扭曲方向。",
        entryPoint="对照价格和后续成交，若背离则降低信号权重。",
        priority=86,
        confidence="低",
        basis="资金阈值",
        key=f"flow:{sym}:{up}",
    )


def combine(item, quotes, flows, now):
    """Attach a time-bounded observation, never assert causation."""
    if not 0 <= now - item["ts"] < 86400:
        return item
    sym = item["sym"] or (item["related"][0] if len(item["related"]) == 1 else None)
    q = quotes.get(sym)
    if not q or not 0 <= now - q["ts"] <= FRESH or q["ts"] < item["ts"]:
        return item
    code = sym.split(":")[1]
    context = [f"{sym} 最新 {q['last']:g}，较基准 {q['pct']:+.2f}%"]
    flow = next(
        (
            d
            for d in flows
            if d["market"] == q["market"]
            and d["code"] in (sym, code)
            and item["ts"] <= d["ts"]
            and 0 <= now - d["ts"] <= FRESH
        ),
        None,
    )
    conflict = (item["direction"] == "机会" and q["pct"] < 0) or (
        item["direction"] == "风险" and q["pct"] > 0
    )
    if flow:
        context.append(f"{flow['kind']} {flow['amount']:+,.0f} {flow['unit']}")
        conflict = conflict or flow["amount"] * q["pct"] < 0
    if conflict:
        item["entryPoint"] = (
            "方向存在分歧，暂停按单一信号行动，等待成交与价格重新确认。"
        )
        item["confidence"] = "低"
    item["context"] = "；".join(context) + "。快照与事件可能同期出现，因果未证实。"
    return item
