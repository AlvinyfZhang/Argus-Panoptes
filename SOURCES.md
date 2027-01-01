# 数据源与刷新说明

频率是默认目标间隔，按每次任务结束后计时，另有网络、队列和上游发布延迟。界面每 5 秒读取一次本地状态。北京时间显示，超 3 分钟按旧报价处理，休市也可能出现此标记。没有交易所全市场低延时保证。

## 本机已实际读取过的数据

| 提供方 | 接口或栏目 | 采集内容 | 默认间隔 |
|---|---|---|---|
| [腾讯行情](https://stock.qq.com/) | `qt.gtimg.cn/q=` | A 股、港股、美股样本和自选；A 股可用时附五档 | 12 秒，每批 50 只 |
| [新浪期货](https://finance.sina.com.cn/futuremarket/) | `hq.sinajs.cn/list=nf_…` | 境内期货价格、昨结、成交量、持仓量，默认黄金连续 | 20 秒 |
| [Yahoo Finance](https://finance.yahoo.com/) | `query1.finance.yahoo.com/v8/finance/chart/` | 上证、恒生、标普 500、国际黄金和原油等，含可用历史线 | 基准 45 秒，其他国际期货 60 秒，黄金备用日线 300 秒 |
| [OKX](https://www.okx.com/docs-v5/en/) | `/api/v5/market/ticker`、`books`、`trades`、`candles` | 现货报价、十档、最近 100 笔成交、BTC 走势 | 8 秒、10 秒、10 秒、300 秒 |
| [东方财富资金流](https://data.eastmoney.com/zjlx/detail.html) | `push2.eastmoney.com/api/qt/clist/get` | 沪深 A 股、港股及美股三个样本范围，按 f62 分别取正负前十 | 90 秒 |
| [CFTC Legacy Futures Only](https://publicreporting.cftc.gov/stories/s/Legacy-Futures/yjak-hhbj/) | `publicreporting.cftc.gov/resource/6dca-aqww.json` | 黄金、白银、WTI、欧元、E-mini 标普、比特币期货的非商业净持仓周变化 | 6 小时检查，源数据为周报 |
| [东方财富快讯](https://kuaixun.eastmoney.com/) | `np-listapi.eastmoney.com/comm/web/getFastNewsList` | 财经要闻、宏观及跨市场消息，最近 50 条 | 45 秒 |
| [东方财富公告](https://data.eastmoney.com/notices/) | `np-anotice-stock.eastmoney.com/api/security/ann` | A/H/U 三组公司公告及自选代码查询，取最近一页，展示时间优先 | 各 120 秒，另每 35 秒轮询一只自选 |
| [东方财富研报中心](https://data.eastmoney.com/report/) | `reportapi.eastmoney.com/report/list` | 个股研报、行业与宏观专题、机构及可用评级、原文链接 | 30 分钟，每类 35 条。另每 90 秒轮询一只自选 A 股 |
| [Yahoo Finance 个股资讯](https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL&region=US&lang=en-US) | 个股 RSS | 自选相关新闻。部分市场、代码可能没有内容 | 每 40 秒轮询一只 |
| [CNBC](https://www.cnbc.com/id/100003114/device/rss/rss.html) | RSS | 美股与商业新闻 | 180 秒 |
| [南华早报 SCMP](https://www.scmp.com/rss/92/feed) | RSS | 香港及亚洲商业新闻 | 180 秒 |
| [Investing.com](https://www.investing.com/rss/news_11.rss) | RSS | 商品与期货新闻，未标时区时暂按 UTC 处理 | 180 秒 |
| [Cointelegraph](https://cointelegraph.com/rss) | RSS | 加密市场新闻 | 180 秒 |
| [美联储公告](https://www.federalreserve.gov/feeds/press_all.xml) | RSS | 政策及官方发布 | 15 分钟 |
| [美联储 FEDS](https://www.federalreserve.gov/feeds/feds.xml) | RSS | 经济与金融工作论文 | 15 分钟 |
| [美国 SEC](https://www.sec.gov/news/pressreleases.rss) | RSS | 监管新闻稿，非全部 EDGAR 文件 | 15 分钟 |

“已读取”指开发阶段分别收到过样本，不能保证当前均可用。行情网站接口可能变化、受地区限制或限流。测试中东财港美股资金榜出现过间歇性超时，连接异常会等待 3 秒再试一次。请看各条时间戳，切勿把缓存误作新行情。

## 读数口径

1. 股票资金为东财按订单大小分类的估计值。参考[东方财富资金流说明](https://emdesk.eastmoney.com/pc_activity/Pages/VIPTrade/pages/link/zjl.html)。页面按对应市场惯例标注元、港元、美元，未另行换汇，港美股币种和分类细节应向数据商复核。榜单可能包含 ETF。入榜不代表获得机构真实账户流向。
2. 期货比较相同合约市场最近两期的非商业多头减空头持仓，单位为张，时间是报告日期。连续合约换月可能引起跳变。这里没有境内期货逐笔资金流。
3. 加密资产按最近最多 100 笔中主动买入额减主动卖出额计算，时间窗口随成交速度变化。未接链上钱包、全网清算或交易所充值提现流。
4. 盘口委比为当前展示档的（买量合计 − 卖量合计）/（买量合计 + 卖量合计）。快照间会遗漏成交与撤单。大陆股票默认五档和 OKX 十档均不代表取得同花顺 Level-2。参考[上证 Level-2 产品范围](https://www.sseinfo.com/services/assortment/level2/)。
5. 多源标题规则、分类和相对时间均可能有误。快讯仅拉取最近一页，停机、密集发布或限流期间可能漏报。报告为来源索引及条件化研判，未下载付费全文。

## 可选且未用真实账户验证

- [Chief Open Link](https://documents.chiefgroup.com.hk/open-link/api/) 第 1.9 节，港美股授权深度，开启后每 10 秒查询。
- 用户配置的十档及成交只读桥，每 5 秒读取一次。三家券商自选只读桥由用户点击同步。
- 本地导入的 CSV、TSV、TXT 与 JSON。详情见[接入指南](CONNECT.md)。
