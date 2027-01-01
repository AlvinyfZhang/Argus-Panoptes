"use strict";
const $ = (id) => document.getElementById(id),
  esc = (s) =>
    String(s ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
const pages = [
  "总览",
  "快讯研报",
  "资金动向",
  "深度盘口",
  "自选监控",
  "数据源",
];
const markets = ["A股", "港股", "美股", "期货", "加密"];
const channels = {
  manual: "手动",
  ths: "同花顺",
  chief: "致富证券",
  fosun: "星财富",
};
const pushes = { feishu: "飞书", wechat: "微信 · PushPlus", wecom: "企业微信" };
let data,
  page = 0,
  market = "全部",
  cat = "全部",
  flowM = "A股",
  bookSym = "SPOT:BTC-USDT",
  limit = 40,
  query = "",
  timer,
  only = false;
const format = (n, d = 2) =>
  Number(n).toLocaleString("en-US", {
    maximumFractionDigits: d,
    minimumFractionDigits: Math.min(d, 2),
  });
const price = (n) => format(n, n < 1 ? 8 : n < 100 ? 4 : 2);
const pct = (n) => (n > 0 ? "+" : "") + n.toFixed(2) + "%";
const color = (n) => (n > 0 ? "up" : n < 0 ? "down" : "");
const badge = (n) => (n > 0 ? "positive" : n < 0 ? "negative" : "tag neutral");
const old = (t) => data.now - t > 180 || data.now < t;
function time(t, sec = false) {
  return new Date(t * 1000 + 28800000)
    .toISOString()
    .slice(5, sec ? 19 : 16)
    .replace("T", " ")
    .replace("-", "/");
}
function amount(n) {
  let a = Math.abs(n);
  return (
    (n > 0 ? "+" : "") +
    (a >= 1e8
      ? format(n / 1e8) + "亿"
      : a >= 1e4
        ? format(n / 1e4) + "万"
        : format(n, 0))
  );
}
const empty = (t) => `<div class="empty">${esc(t)}</div>`;
function btn(label, act, id = "", cl = "") {
  return `<button type="button" class="${cl}" data-act="${act}" data-id="${esc(id)}">${esc(label)}</button>`;
}
function heading(name, link = "") {
  return `<div class="row"><h2>${esc(name)}</h2>${link}</div>`;
}
function buttons(arr, act, val) {
  return arr.map((k) => btn(k, act, k, val === k ? "active" : "")).join("");
}
function nav(n) {
  page = n;
  limit = 40;
  market = "全部";
  cat = "全部";
  query = "";
  only = false;
  render(true);
  window.scrollTo(0, 0);
}
function message(t) {
  const box = $("modal").open ? $("feedback") : $("toast");
  box.textContent = t;
  box.style.display = "block";
  clearTimeout(timer);
  timer = setTimeout(() => (box.style.display = "none"), 4500);
}
function modal(title, html) {
  $("dialogtitle").textContent = title;
  $("dialogbody").innerHTML =
    html + '<p id="feedback" class="error" role="status"></p>';
  if (!$("modal").open) $("modal").showModal();
  $("modal").scrollTop = 0;
}
async function post(path, body = {}) {
  const resp = await fetch("/api/" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Argus": "local" },
    body: JSON.stringify(body),
  });
  const r = await resp.json();
  if (!resp.ok) throw Error(r.error || "请求未完成");
  await load();
  return r.message;
}
function chart(q, i) {
  const pts = q.series;
  if (pts.length < 2) return '<div class="linegap">等待更多价格采样</div>';
  const lo = Math.min(...pts),
    hi = Math.max(...pts);
  const path = pts
    .map(
      (v, j) =>
        `${j ? "L" : "M"}${((j / (pts.length - 1)) * 220).toFixed(1)},${(hi === lo ? 19 : 36 - ((v - lo) / (hi - lo)) * 33).toFixed(1)}`,
    )
    .join(" ");
  const c = q.pct >= 0 ? "#d94455" : "#00977e";
  return `<svg viewBox="0 0 220 42" preserveAspectRatio="none" role="img" aria-label="近期成交价轨迹"><defs><linearGradient id="l${i}" x2="0" y2="1"><stop stop-color="${c}" stop-opacity=".2"/><stop offset="1" stop-color="${c}" stop-opacity=".01"/></linearGradient></defs><path d="${path} L220,42 L0,42Z" fill="url(#l${i})"/><path d="${path}" stroke="${c}" stroke-width="1.8" fill="none" vector-effect="non-scaling-stroke"/></svg>`;
}
function tile(s, i) {
  const q = data.quotes.find((q) => q.sym === s);
  if (!q) return `<div class="tile">${esc(s)}${empty("等待行情")}</div>`;
  const label = q.period || "盘中 5 分";
  return `<button class="tile" data-act="quote" data-id="${esc(s)}"><div class="row"><b>${esc(q.name)}</b><small>${q.market === "加密" ? "24h" : q.market}</small></div>
 <div class="row"><strong>${price(q.last)}</strong><span class="${badge(q.pct)}">${pct(q.pct)}</span></div>${chart(q, i)}
 <div class="row"><small class="${old(q.ts) ? "warn" : ""}">${old(q.ts) ? "旧快照 " : ""}${time(q.ts)}</small><small>${esc(label)}</small></div></button>`;
}
function tag(e) {
  return `<span class="tag ${e.direction === "风险" ? "negative" : e.direction === "机会" ? "positive" : e.direction === "跟踪" ? "neutral" : ""}">${esc(e.direction)}</span>`;
}
function item(e) {
  const stamp = time(e.ts).split(" ");
  return `<button type="button" class="item" data-act="event" data-id="${e.id}"><span class="time">${stamp[1]}<small>${stamp[0]}</small></span><div>
 <div class="sub"><span class="tag neutral">${esc(e.market)}</span>${esc(e.category)} · ${esc(e.source)} ${e.direction === "跟踪" ? "" : tag(e)}${e.related.length ? "<b>自选相关</b>" : ""}</div>
 <h3>${esc(e.title)}</h3><p>${esc(e.summary || e.signal)}</p></div></button>`;
}
function detail(e) {
  modal(
    "情报详情",
    `<div class="sub">${tag(e)} ${esc(e.market)} · ${esc(e.category)} · ${time(e.ts)} · ${esc(e.source)}</div>
 <h2>${esc(e.title)}</h2><p>${esc(e.summary || "此来源仅提供标题，详情请查看原文。")}</p>
 <div class="sub">优先分 ${e.priority}/100　研判置信度 ${e.confidence}　依据 ${esc(e.basis)}</div>
 <div class="box"><strong>信号</strong><p>${esc(e.signal)}</p><strong>风险</strong><p>${esc(e.risk)}</p><strong>跟进建议</strong><p>${esc(e.entryPoint)}</p></div>
 <p class="note">${esc(e.context || "")}</p><div class="sub">采集于 ${time(e.collectedAt, true)} ${esc(e.related.join(" · "))}</div>
 <p class="note">规则分析可能误判否定、语境或同名主体。优先分用于信息排序，与收益概率无关。</p>
 ${e.url ? `<a class="primary" rel="noreferrer" target="_blank" href="${esc(e.url)}">查看原文 ↗</a>` : ""} ${e.sym && !data.watch.includes(e.sym) ? btn("加入自选", "add", e.sym, "outline") : ""}`,
  );
}
function filterEvents() {
  return data.events.filter(
    (e) =>
      (market === "全部" || e.market === market) &&
      (cat === "全部" ||
        e.category === cat ||
        e.direction === cat ||
        (cat === "自选" && e.related.length)) &&
      (!query ||
        [e.title, e.summary, e.sym, e.source, e.related.join(" ")]
          .join(" ")
          .toLowerCase()
          .includes(query.toLowerCase())),
  );
}
function list() {
  const a = filterEvents();
  return (
    a
      .slice(0, page === 0 ? 8 : limit)
      .map(item)
      .join("") || empty("暂无匹配事件，可查看其他分类或数据源状态。")
  );
}
function signals() {
  return (
    data.events
      .filter(
        (e) => e.priority >= 55 && data.now - e.ts <= 86400 && data.now >= e.ts,
      )
      .sort((a, b) => b.priority - a.priority || b.ts - a.ts)
      .slice(0, 3)
      .map(
        (e) =>
          `<button class="story" data-act="event" data-id="${e.id}"><div class="sub">${tag(e)} ${esc(e.market)} · ${time(e.ts)} · ${esc(e.source)}</div><h3>${esc(e.title)}</h3><p>${esc(e.entryPoint)}</p></button>`,
      )
      .join("") || empty("近 24 小时暂无重点提示")
  );
}
function flows(m, mini = false) {
  let rows = data.flows
    .filter((r) => r.market === m)
    .sort((a, b) => b.amount - a.amount);
  const stock = markets.indexOf(m) < 3;
  if (!rows.length) return empty("暂未取得该市场数据");
  if (mini)
    rows = stock
      ? [
          ...rows.filter((d) => d.amount > 0).slice(0, 3),
          ...rows.filter((d) => d.amount < 0).slice(-3),
        ]
      : rows.slice(0, 6);
  const max = Math.max(1, ...rows.map((d) => Math.abs(d.amount)));
  const label = stock
    ? "东方财富 · 日内主力净额估算"
    : m === "期货"
      ? "CFTC · 非商业净持仓周变动"
      : "OKX · 近期主动买卖差";
  return (
    `<div class="sub">${label}　${esc(rows[0].unit)}　${time(Math.max(...rows.map((d) => d.ts)))}</div>` +
    rows
      .map(
        (r) =>
          `<div class="flow"><span title="${esc(r.name)}">${esc(r.name)}${mini ? "" : `<small><br>${esc(r.code)} · ${time(r.ts)}</small>`}</span><div class="track"><i class="${color(r.amount)}" style="width:${(Math.abs(r.amount) / max) * 100}%"></i></div><b class="${color(r.amount)}">${amount(r.amount)}${stock ? "" : esc(r.unit)}</b></div>`,
      )
      .join("") +
    `<p class="note">${stock ? "流入与流出各取前十样本，不代表真实机构账户。" : m === "期货" ? "按报告日标记，比较最近两期合约净持仓，非现金流。" : "最近最多 100 笔成交，主动买入额减主动卖出额。"}${old(rows[0].ts) && stock ? " 含旧快照。" : ""}</p>`
  );
}
function overview() {
  return `<div class="grid"><section>${heading("市场快讯", btn("查看全部 →", "nav", 1, "link"))}<div class="tabs">${buttons(["全部", "自选", "快讯", "公告", "研报", "专题", "异动"], "cat", cat)}</div>${list()}</section>
 <div class="stack"><section>${heading("机会与风险", "<small>近 24 小时 · 规则分析</small>")}${signals()}</section>
 <section>${heading("资金动向", btn("详情 →", "nav", 2, "link"))}<div class="tabs">${buttons(markets, "flow", flowM)}</div>${flows(flowM, true)}</section></div></div>`;
}
function bookView() {
  const b = data.books[bookSym];
  if (!b)
    return empty(
      "等待该标的的有效盘口。港美股可在接入设置中配置致富网关，A 股十档需要授权深度源。",
    );
  const volume = (arr) => arr.reduce((sum, p) => sum + p[1], 0);
  const bid = volume(b.bids),
    ask = volume(b.asks);
  const max = Math.max(1, ...[...b.bids, ...b.asks].map((v) => v[1]));
  const side = (arr, buy) =>
    `<div><h3 class="${buy ? "up" : "down"}">${buy ? "买盘" : "卖盘"} · ${arr.length} 档</h3>${arr.map(([p, q], i) => `<div class="row"><small>${i + 1}</small><b>${price(p)}</b><span>${format(q, 6)}</span></div><div class="track"><i class="${buy ? "up" : "down"}" style="width:${(q / max) * 100}%"></i></div>`).join("")}</div>`;
  const largest = Math.max(...b.trades.map((t) => t.px * t.sz));
  return `<div class="grid half"><section>${heading(b.sym, `<small>${esc(b.source)} · ${time(b.ts, true)} ${old(b.ts) ? "旧快照" : ""}</small>`)}
 <div class="box">挂单量委比　<b>${pct(((bid - ask) / (bid + ask)) * 100)}</b>　<small>展示档合计 · 单位 ${esc(b.unit)}</small></div>
 <div class="book">${side(b.bids, true)}${side(b.asks, false)}</div><p class="note">委比基于当前展示档，不含撤单历史，不能推断未来走势。</p></section>
 <section>${heading("逐笔成交", `<small>采样 ${b.trades.length} 笔</small>`)}
 ${
   b.trades.length
     ? `<div class="box">样本最大单笔金额　<b>${price(largest)}</b> <small>报价单位</small></div><div class="scroll"><table><tr><th>北京时间</th><th>主动方向</th><th>价格</th><th>数量</th></tr>${b.trades
         .slice(0, 12)
         .map(
           (t) =>
             `<tr><td>${time(t.ts, true).slice(6)}</td><td class="${t.side === "buy" ? "up" : "down"}">${t.side === "buy" ? "买" : "卖"}</td><td>${price(t.px)}</td><td>${format(t.sz, 7)}</td></tr>`,
         )
         .join("")}</table></div>`
     : empty("该来源仅提供盘口快照，暂无逐笔成交。")
 }</section></div>`;
}

function watchView() {
  const rows = data.quotes.filter((q) => !only || data.watch.includes(q.sym));
  return `<div class="stack"><section>${heading("自选与基准", btn("＋ 添加与同步", "import", "", "primary"))}<div class="filters">${buttons(["全部标的", "仅自选"], "only", only ? "仅自选" : "全部标的")} <small>已同步或添加 ${data.watch.length} 个 · 基准及默认样本独立保留</small></div>
 <div class="scroll"><table><tr><th>标的</th><th>市场</th><th>最新价</th><th>变动</th><th>快照时间</th><th>来源</th><th>操作</th></tr>
 ${rows.map((q) => `<tr><td>${esc(q.name)}<small>${esc(q.sym)}</small></td><td>${q.market}</td><td>${price(q.last)}</td><td class="${color(q.pct)}">${pct(q.pct)}</td><td>${time(q.ts, true)} ${old(q.ts) ? "旧" : ""}</td><td>${esc(q.source)}</td><td>${btn("详情", "quote", q.sym)} ${data.watch.includes(q.sym) ? btn("管理", "import") : btn("＋ 自选", "add", q.sym)}</td></tr>`).join("")}</table></div>
 ${data.missing.length ? `<p class="note">暂无报价　${esc(data.missing.join("、"))}。请检查代码或上游状态。</p>` : ""}</section>
 <section>${heading("自选相关事件")}${
   data.events
     .filter((e) => e.related.length)
     .slice(0, 12)
     .map(item)
     .join("") || empty("尚无相关事件。添加自选后按代码和名称匹配。")
 }</section></div>`;
}
function statusView() {
  return `<section>${heading("采集健康度", "<small>时间均为北京时间 · 成功表示本次可读，不代表行情实时</small>")}
 <div class="scroll"><table><tr><th>任务</th><th>结果</th><th>条数</th><th>最近完成</th><th>最新数据</th><th>轮询间隔</th></tr>${Object.entries(
   data.status,
 )
   .sort((a, b) => Number(a[1].ok) - Number(b[1].ok))
   .map(
     ([k, d]) =>
       `<tr><td>${esc(k)}</td><td class="${d.ok ? "down" : "warn"}">${d.ok ? "成功" : esc(d.error)}</td><td>${d.count ?? "—"}</td><td>${time(d.at, true)}</td><td>${d.latest ? time(d.latest, true) : "—"}</td><td>${d.interval} 秒</td></tr>`,
   )
   .join(
     "",
   )}</table></div><p class="note">进行中　${esc(data.running.join(" · ") || "无")}。失败时保留最后成功快照。走势任务显示采样时间。</p></section>`;
}
function display() {
  $("content").innerHTML = [
    overview,
    () =>
      `<section>${heading("事件库", btn("导出 JSON", "json", "", "link"))}<div class="tabs">${buttons(["全部", "自选", "快讯", "公告", "异动", "资金", "研报", "专题", "机会", "风险"], "cat", cat)}</div>${list()}${filterEvents().length > limit ? btn("继续加载", "more", "", "more") : ""}</section>`,
    () =>
      `<div class="grid"><section>${heading("资金与持仓")}<div class="tabs">${buttons(markets, "flow", flowM)}</div>${flows(flowM)}</section><section>${heading("资金异动")}${
        data.events
          .filter((e) => e.category === "资金" && e.market === flowM)
          .slice(0, 8)
          .map(item)
          .join("") ||
        empty("暂无符合阈值的新鲜数据。可在接入设置调整触发条件。")
      }</section></div>`,
    bookView,
    watchView,
    statusView,
  ][page]();
}
function render(full = false) {
  if (!data) return;
  if (full) {
    $("tabs").innerHTML = pages
      .map((p, i) => btn(p, "nav", i, page === i ? "active" : ""))
      .join("");
    $("title").textContent = page ? pages[page] : "市场总览";
  }
  const states = Object.values(data.status),
    bad = states.filter((d) => !d.ok).length;
  $("health").innerHTML =
    `<i class="dot ${bad ? "warn" : ""}"></i>${states.length - bad} / ${states.length} 采集正常　›`;
  $("clock").textContent = `北京时间 ${time(data.now, true)} · 5 秒刷新`;
  $("ticker").innerHTML = page === 0 ? data.indices.map(tile).join("") : "";
  $("ticker").style.display = page === 0 ? "" : "none";
  if (page === 1 && full)
    $("controls").innerHTML =
      `<div class="filters">${buttons(["全部", ...markets, "宏观"], "market", market)}<input id="query" value="${esc(query)}" placeholder="搜索标题、代码、机构" aria-label="搜索情报"></div>`;
  if (page === 3) {
    const symbols = [
      ...new Set([...Object.keys(data.books), ...data.watch, bookSym]),
    ].sort();
    if (document.activeElement !== $("bookSelect"))
      $("controls").innerHTML =
        `<div class="filters"><select id="bookSelect" aria-label="盘口标的">${symbols.map((s) => `<option ${s === bookSym ? "selected" : ""}>${esc(s)}</option>`).join("")}</select> <small>股票与加密资产的盘口权限独立，采样不包含所有订单</small></div>`;
  }
  if (![1, 3].includes(page)) $("controls").innerHTML = "";
  display();
}
function quoteDetail(s) {
  const q = data.quotes.find((x) => x.sym === s);
  if (!q) return;
  const ev = data.events
    .filter(
      (e) => e.related.includes(s) || e.sym === s || e.title.includes(q.name),
    )
    .slice(0, 5);
  modal(
    q.name,
    `<div class="sub">${esc(q.sym)} / ${esc(q.source)} / ${time(q.ts, true)} ${old(q.ts) ? "旧快照" : ""}</div>
 <h2>${price(q.last)}　<span class="${color(q.pct)}">${pct(q.pct)}</span></h2>
 <p>${q.market === "加密" ? "过去 24 小时" : q.market === "期货" ? "较数据源前收或昨结" : "较前收"} · ${esc(q.period || "最近采样")}</p>
 ${data.books[s] ? btn("查看盘口", "book", s, "outline") : ""} ${!data.watch.includes(s) ? btn("＋ 自选", "add", s, "primary") : ""}
 <p>关联事件</p>${ev.map(item).join("") || empty("暂无直接关联事件")}`,
  );
}
function importForm() {
  modal(
    "自选列表 · 合并与同步",
    `<div class="row"><select id="origin" aria-label="导入来源">${Object.entries(
      channels,
    )
      .map(([k, v]) => `<option value="${k}">${v}</option>`)
      .join(
        "",
      )}</select><input type="file" id="file" accept=".csv,.txt,.json,.tsv"></div>
 <label>粘贴代码或导出表格内容<textarea id="symbols" rows="4" placeholder="600519, 000001.SZ, 00700.HK, AAPL, GC=F, CNF:AU0, BTC-USDT"></textarea></label>
 ${btn("合并到自选", "merge", "", "primary")} ${btn("配置只读桥", "settings", "", "outline")}
 <p class="note">导入支持 CSV、TSV、TXT、JSON，最多 200 个不同标的。同步仅替换对应券商列表，需提前设置获授权的只读自选桥。切勿填写交易密码。</p>
 ${Object.entries(data.lists)
   .map(
     ([key, items]) =>
       `<div class="box"><div class="row"><b>${channels[key]} · ${items.length}</b>${key === "manual" ? "" : btn(data.connected.includes(key + "_url") ? "同步该列表" : "待接入", "sync", key, "outline")}</div><div class="chips">${items.map((s) => btn(s + " ×", "remove", key + "|" + s)).join("")}</div></div>`,
   )
   .join("")}`,
  );
}
function settings() {
  const field = (k, l, info = "") =>
    `<label>${l}<input autocomplete="off" name="${k}" type="password" placeholder="${data.connected.includes(k) ? "已配置，输入 - 可清除" : info || "未配置"}"></label>`;
  const numbers = {
    rapid_pct: "约 5 分钟涨跌幅 %",
    day_pct: "相对基准涨跌幅 %",
    stock_flow: "主力净额绝对值 · 各市场原币",
    crypto_flow: "主动成交差 · 稳定币或美元",
    priority: "即时推送最低分（1–100）",
    interval: "常规简报间隔（5–1440 分钟）",
  };
  modal(
    "接入与预警设置",
    `<form id="settingsForm">
 <p class="note">仅保存在本机 data 目录，凭据以明文存储。留空保留原配置，单独填 - 清除。请勿填写登录密码、交易密码或 Cookie。</p>
 <details open><summary>简报推送</summary>
 ${field("feishu", "飞书群自定义机器人 Webhook", "https://open.feishu.cn/open-apis/bot/v2/hook/…")}${field("secret", "飞书签名密钥（可选）")}
 ${field("wechat", "个人微信 · PushPlus token")}${field("wecom", "企业微信群机器人 Webhook")}
 <label class="check"><input type="checkbox" id="auto" ${data.config.auto ? "checked" : ""}>开启定时简报和高分预警</label>
 <p class="note">开启后，所选平台将收到市场摘要及相关事件。个人微信经第三方 PushPlus 转发。请确认群成员和数据授权。</p>
 <p class="note">${Object.entries(data.last_send)
   .map(
     ([k, d]) =>
       esc(pushes[k]) + " " + time(d.ts) + " " + (d.ok ? "已提交" : "失败"),
   )
   .join(" · ")}</p>
 </details>
 <details><summary>异动阈值与推送频率</summary><div class="grid half">${Object.entries(
   numbers,
 )
   .map(
     ([k, n]) =>
       `<label>${n}<input name="${k}" type="number" step="any" min="0.001" required value="${data.config[k]}"></label>`,
   )
   .join("")}</div></details>
 <details><summary>自选列表 · 已授权只读桥</summary><p class="note">需要返回 JSON 自选列表的 HTTPS 地址或本机服务。保存后在自选页同步，不调用交易接口。</p>
 ${["ths", "chief", "fosun"].map((k) => field(k + "_url", channels[k] + " 自选 URL") + field(k + "_token", "只读 Bearer 令牌（可选）")).join("")}</details>
 <details><summary>授权深度行情</summary>${field("chief_port", "致富 Chief Open Link 本机 HTTP 端口") + field("depth_url", "十档和逐笔数据桥 URL") + field("depth_token", "只读 Bearer 令牌（可选）")}</details>
 <div class="row"><button type="submit" class="primary">保存配置</button>${btn("用已保存配置推送一次", "send", "", "outline")}</div></form>`,
  );
}
let loading = false;
async function load() {
  if (loading) return;
  loading = true;
  try {
    const r = await fetch("/api/state");
    if (!r.ok) throw Error();
    const initial = !data;
    data = await r.json();
    render(initial);
  } catch (e) {
    $("clock").textContent = "本机服务断开 · 界面数据已冻结";
    $("health").textContent = "连接异常";
    console.error(e);
  } finally {
    loading = false;
  }
}
$("config").onclick = () => data && settings();
$("close").onclick = () => $("modal").close();
$("health").onclick = () => data && nav(5);
document.addEventListener("input", (e) => {
  if (e.target.id === "query") {
    query = e.target.value;
    limit = 40;
    display();
  }
});
document.addEventListener("change", async (e) => {
  if (e.target.id === "bookSelect") {
    bookSym = e.target.value;
    display();
  }
  if (e.target.id === "file" && e.target.files[0]) {
    const file = e.target.files[0];
    if (file.size > 420000) return message("文件过大");
    const buf = await file.arrayBuffer();
    let text = new TextDecoder().decode(buf);
    if (text.includes("�"))
      text = new TextDecoder(
        $("origin").value === "ths" ? "gb18030" : "big5",
      ).decode(buf);
    $("symbols").value = text;
  }
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const body = Object.fromEntries(new FormData(e.target));
    body.auto = $("auto").checked;
    const m = await post("save", body);
    settings();
    message(m);
  } catch (err) {
    message(err.message);
  }
});
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-act]");
  if (!b || !data) return;
  const { act, id } = b.dataset;
  try {
    if (act === "nav") return nav(+id);
    if (act === "cat") {
      cat = id;
      limit = 40;
      return display();
    }
    if (act === "more") {
      limit += 40;
      return display();
    }
    if (act === "market") {
      market = id;
      limit = 40;
      return render(true);
    }
    if (act === "flow") {
      flowM = id;
      return display();
    }
    if (act === "only") {
      only = id === "仅自选";
      return display();
    }
    if (act === "event") {
      const e = data.events.find((v) => v.id === id);
      if (e) detail(e);
      return;
    }
    if (act === "quote") return quoteDetail(id);
    if (act === "book") {
      bookSym = id;
      $("modal").close();
      return nav(3);
    }
    if (act === "json") {
      location.href = "/events.json";
      return;
    }
    if (act === "import") return importForm();
    if (act === "settings") return settings();
    b.disabled = true;
    let m;
    if (act === "add") m = await post("watch", { items: [id] });
    if (act === "merge")
      m = await post("watch", {
        origin: $("origin").value,
        items: $("symbols").value,
      });
    if (act === "remove") {
      const [origin, symbol] = id.split("|");
      m = await post("remove", { origin, symbol });
    }
    if (act === "sync") {
      if (!data.connected.includes(id + "_url")) return settings();
      m = await post("sync", { origin: id });
    }
    if (act === "send") {
      if (!confirm("现在向所有已保存的渠道提交一份市场简报？")) return;
      m = await post("send");
      settings();
    }
    if (["merge", "remove", "sync", "add"].includes(act)) importForm();
    if (m) message(m);
  } catch (e) {
    message(e.message);
  } finally {
    b.disabled = false;
  }
});
load();
setInterval(load, 5000);
