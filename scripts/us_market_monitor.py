#!/usr/bin/env python3
"""US market/news monitor. Free public feeds; Yahoo chart endpoint is unofficial."""
import hashlib, json, os, re, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo
import requests
import xml.etree.ElementTree as ET
from news_freshness import filter_fresh_news, parse_published

BJ = ZoneInfo("Asia/Shanghai")
NY = ZoneInfo("America/New_York")
STATE_PATH = Path("data/us_market_state.json")
OUT = Path("docs/us_market_latest.md")
TOPIC = os.getenv("NTFY_TOPIC", "").strip().strip("\\/")
SERVER_RAW = os.getenv("NTFY_SERVER", "").strip().strip("\\")
SERVER = (SERVER_RAW if SERVER_RAW.startswith(("https://", "http://")) else "https://ntfy.sh").rstrip("/")
UA = {"User-Agent": "Mozilla/5.0 (compatible; USMarketMonitor/1.0; +https://github.com/sydgsyu/a-share-intelligent-alert)"}
SYMBOLS = {
    "^DJI": "道琼斯工业指数", "^IXIC": "纳斯达克综合指数", "^GSPC": "标普500",
    "AAPL": "苹果", "MSFT": "微软", "NVDA": "英伟达", "AMZN": "亚马逊",
    "GOOGL": "谷歌A", "META": "脸书母公司Meta", "TSLA": "特斯拉"
}
INDEX = {"^DJI", "^IXIC", "^GSPC"}
NEWS_QUERIES = [
    '"Wall Street" OR "Federal Reserve" OR Fed OR Treasury OR inflation OR tariffs',
    'Bloomberg OR Reuters OR CNBC OR "Wall Street Journal" markets stocks',
    'US economy policy White House Congress regulation markets',
    'artificial intelligence chips semiconductor technology stocks',
]
KEYWORDS = re.compile(
    r'\b(federal reserve|fed|fomc|interest rate|inflation|cpi|ppi|jobs report|'
    r'treasury|yield|tariff|sanction|white house|congress|sec |antitrust|'
    r'wall street|goldman|jpmorgan|morgan stanley|bank of america|citigroup|'
    r'blackrock|vanguard|hedge fund|institutional|earnings|guidance|layoff|'
    r'acquisition|merger|chip|semiconductor|artificial intelligence|nvidia|'
    r'apple|microsoft|amazon|alphabet|google|meta|tesla|dow|nasdaq|s&p 500)\b',
    re.I
)
IMPORTANT = re.compile(
    r'federal reserve|fed |fomc|rate decision|inflation|cpi|ppi|payroll|'
    r'tariff|sanction|executive order|antitrust|sec |investigation|lawsuit|'
    r'earnings|guidance|outlook|acquisition|merger|contract|export control|'
    r'chip|semiconductor|artificial intelligence|nvidia|apple|microsoft|'
    r'amazon|alphabet|google|meta|tesla|downgrade|upgrade|price target|'
    r'treasury yield|liquidity crisis|default|restructur|geopolit|war|oil shock',
    re.I
)

def get_state():
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        return json.loads(STATE_PATH.read_text("utf-8"))
    except Exception:
        return {"seen": {}}

def save_state(state):
    state["seen"] = dict(list(state.get("seen", {}).items())[-1800:])
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

def push(title, body, priority="high"):
    if not TOPIC:
        print("NTFY_TOPIC 未配置，未发送手机推送")
        return False
    r = requests.post(f"{SERVER}/{TOPIC}", data=body.encode("utf-8"),
        headers={"Title": title.encode("utf-8"), "Priority": priority,
                 "Tags": "chart_with_upwards_trend,us"}, timeout=25)
    r.raise_for_status()
    return True

def format_time_beijing(value):
    published = parse_published(value, default_timezone="Asia/Shanghai")
    if not published:
        return "来源时间未提供或无法解析"
    return published.astimezone(BJ).strftime("%Y-%m-%d %H:%M:%S（北京时间）")

def translate_zh(text):
    text = str(text or "").strip()
    if not text or not re.search(r"[A-Za-z]{3}", text):
        return text
    try:
        r = requests.get("https://translate.googleapis.com/translate_a/single",
            params={"client":"gtx","sl":"auto","tl":"zh-CN","dt":"t","q":text[:1800]},
            headers=UA, timeout=12)
        r.raise_for_status()
        data = r.json()
        translated = "".join(part[0] for part in data[0] if part and part[0]).strip()
        if translated and translated != text:
            return translated
        raise RuntimeError("Google翻译未返回有效译文")
    except Exception as exc:
        try:
            backup = requests.get("https://api.mymemory.translated.net/get",
                params={"q": text[:450], "langpair": "en|zh-CN"}, headers=UA, timeout=10)
            backup.raise_for_status()
            translated = str((backup.json().get("responseData") or {}).get("translatedText") or "").strip()
            if translated and translated.lower() != text[:450].lower() and "MYMEMORY WARNING" not in translated:
                print("Google翻译不可用，已切换备用中文翻译")
                return translated
        except Exception as backup_exc:
            print("备用中文翻译暂不可用：" + type(backup_exc).__name__)
        print("中文翻译服务暂不可用，保留原文：" + type(exc).__name__)
        return text

def parse_feed(url, source):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        rows = []
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
            pub = (item.findtext("pubDate") or "").strip()
            if title:
                rows.append({"title": title[:400], "link": link, "summary": re.sub(r"\s+", " ", desc)[:700],
                             "published": pub, "source": source})
        return rows, "成功"
    except Exception as e:
        return [], f"失败 {type(e).__name__}: {str(e)[:100]}"

def fetch_news():
    feeds = [
        ("Yahoo财经头条", "https://news.yahoo.com/rss/topstories"),
        ("美联储官方", "https://www.federalreserve.gov/feeds/press_all.xml"),
        ("美国SEC公告", "https://www.sec.gov/news/pressreleases.rss"),
    ]
    for symbol in ("^DJI", "^IXIC", "^GSPC", "AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA"):
        feeds.append(("Yahoo个股/指数新闻", f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote_plus(symbol)}&region=US&lang=en-US"))
    for q in NEWS_QUERIES:
        url = "https://news.google.com/rss/search?q=" + quote_plus(q) + "&hl=en-US&gl=US&ceid=US:en"
        feeds.append(("Google新闻聚合", url))
    all_items, statuses = [], []
    for source, url in feeds:
        rows, status = parse_feed(url, source)
        all_items.extend(rows)
        statuses.append(f"{source}:{status}")
    unique = {}
    for x in all_items:
        key = hashlib.sha256((x["title"].lower().strip()).encode()).hexdigest()
        unique.setdefault(key, x)
    return list(unique.values()), statuses

def fetch_quote(symbol):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote_plus(symbol)}"
    r = requests.get(url, params={"range":"5d","interval":"5m"}, headers=UA, timeout=20)
    r.raise_for_status()
    payload = r.json()["chart"]
    if payload.get("error") or not payload.get("result"):
        raise RuntimeError(str(payload.get("error") or "无行情数据"))
    result = payload["result"][0]
    meta = result.get("meta", {})
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    opens, closes, volumes = quote.get("open") or [], quote.get("close") or [], quote.get("volume") or []
    bars = []
    for i, ts in enumerate(timestamps):
        if i < len(closes) and closes[i] is not None:
            bars.append((int(ts), float(opens[i]) if i < len(opens) and opens[i] is not None else float(closes[i]), float(closes[i]), volumes[i] if i < len(volumes) else None))
    if not bars:
        raise RuntimeError("无有效5分钟K线")
    price = float(meta.get("regularMarketPrice") or bars[-1][1])
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if not prev:
        prev = meta.get("regularMarketPreviousClose")
    if not prev:
        raise RuntimeError("缺少昨收基准")
    prev = float(prev)
    last_ts, last_open, last_close, last_vol = bars[-1]
    latest_day = datetime.fromtimestamp(last_ts, NY).date()
    session_bars = [b for b in bars if datetime.fromtimestamp(b[0], NY).date() == latest_day]
    session_open = session_bars[0][1]
    session_close = session_bars[-1][2]
    prev_bar = bars[-2][2] if len(bars) > 1 else last_close
    return {"symbol":symbol,"name":SYMBOLS[symbol],"price":price,"prev":prev,
            "day_pct":(price/prev-1)*100,"bar_pct":(last_close/prev_bar-1)*100 if prev_bar else 0,
            "open":session_open,"close":session_close,
            "timestamp":last_ts,"volume":last_vol,"bars":len(bars)}

def market_quotes():
    results, errors = {}, []
    for s in SYMBOLS:
        try:
            results[s] = fetch_quote(s)
        except Exception as e:
            errors.append(f"{SYMBOLS[s]}({s}): {type(e).__name__} {str(e)[:100]}")
    return results, errors

def fmt_quote(q):
    return f"{q['name']}（{q['symbol']}）：开盘 {q['open']:,.2f}，最新/收盘 {q['close']:,.2f}，现价 {q['price']:,.2f}，日涨跌 {q['day_pct']:+.2f}%"

def market_session_event(ny_now):
    """Return one scheduled snapshot window; GitHub's 5-minute heartbeat drives it."""
    if ny_now.weekday() >= 5:
        return None
    minute_of_day = ny_now.hour * 60 + ny_now.minute
    if 9 * 60 + 35 <= minute_of_day < 9 * 60 + 50:
        return "open"
    if 16 * 60 + 5 <= minute_of_day < 16 * 60 + 20:
        return "close"
    return None

def build_market_snapshot(kind, quotes, errors, now, ny_now):
    label = "美股开盘行情" if kind == "open" else "美股收盘行情"
    lines = [
        f"# {label}",
        f"推送时间：{now:%Y-%m-%d %H:%M}（北京时间）",
        "",
        "## 三大指数",
    ]
    for symbol in ("^DJI", "^IXIC", "^GSPC"):
        q = quotes.get(symbol)
        if q:
            lines.append(fmt_quote(q) + f"；行情时间 {datetime.fromtimestamp(q['timestamp'], BJ):%Y-%m-%d %H:%M 北京时间}")
        else:
            lines.append(f"{SYMBOLS[symbol]}：本次未取得有效行情")
    lines += ["", "## 七姐妹"]
    for symbol in ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA"):
        q = quotes.get(symbol)
        if q:
            lines.append(fmt_quote(q) + f"；行情时间 {datetime.fromtimestamp(q['timestamp'], BJ):%Y-%m-%d %H:%M 北京时间}")
        else:
            lines.append(f"{SYMBOLS[symbol]}：本次未取得有效行情")
    lines += [
        "",
        "## 行情说明",
        "开盘快照：观察开盘后的首批5分钟行情；收盘快照：观察常规交易时段最后行情。",
        "数据来自雅虎财经公开行情接口，可能延迟；不是交易所逐笔实时行情。",
        "行情异常：" + ("；".join(errors) if errors else "无"),
    ]
    return label, "\\n".join(lines)

def classify_news(items):
    selected = []
    for x in items:
        text = x["title"] + " " + x["summary"]
        if IMPORTANT.search(x["title"]) and KEYWORDS.search(x["title"]):
            selected.append(x)
    return selected

def main():
    now = datetime.now(BJ)
    ny_now = now.astimezone(NY)
    state = get_state()
    news, feed_status = fetch_news()
    news, stale_count, unknown_time_count = filter_fresh_news(
        news, timestamp_key="published", now=now, max_age_hours=96
    )
    print(f"美国新闻时效过滤：保留{len(news)}条；过期剔除{stale_count}条；时间缺失/无法解析剔除{unknown_time_count}条；窗口=96小时")
    important = classify_news(news)
    new_news = []
    # On first run after a monitoring gap, suppress only items older than 12 hours.
    # Recent important items remain eligible for catch-up, sent in batches of eight.
    baseline_created = not state.get("bootstrapped", False)
    if baseline_created:
        baseline_cutoff = now - timedelta(hours=12)
        suppressed = 0
        for item in important:
            published = parse_published(item.get("published"))
            if published and published.astimezone(BJ) < baseline_cutoff:
                key = hashlib.sha256(item["title"].lower().strip().encode()).hexdigest()
                state["seen"][key] = now.isoformat()
                suppressed += 1
        state["bootstrapped"] = True
        print(f"首次运行/恢复运行：仅将12小时前的{suppressed}条重要资讯设为历史基线；近12小时消息进入补发队列")
    for item in important:
        key = hashlib.sha256(item["title"].lower().strip().encode()).hexdigest()
        if key not in state["seen"]:
            new_news.append((key, item))
    # Push up to 8 per polling cycle to avoid flooding; remaining items stay eligible next run.
    for key, item in new_news[:8]:
        body = (f"消息来源：{item['source']}\n发布时间：{format_time_beijing(item.get('published'))}\n"
                f"中文标题：{translate_zh(item['title'])}\n中文摘要：{translate_zh(item['summary'])}\n"
                f"原文链接：{item['link']}\n"
                "核验提示：以官方原文为准，区分已确认事实与市场传闻，并关注市场是否已提前反映。")
        pushed = push("美国重要新闻｜华尔街动态", body)
        if pushed:
            state["seen"][key] = now.isoformat()
    print(f"新闻抓取 {len(news)} 条，筛出重要线索 {len(important)} 条，新消息 {len(new_news)} 条")

    # Price polling only during the US regular session; quote endpoint is unofficial and may be delayed.
    quotes, quote_errors = {}, []
    in_session = ny_now.weekday() < 5 and (ny_now.hour > 9 or (ny_now.hour == 9 and ny_now.minute >= 30)) and ny_now.hour < 16
    if in_session:
        quotes, quote_errors = market_quotes()
        alerts = []
        for s, q in quotes.items():
            threshold = 0.55 if s in INDEX else 1.35
            if abs(q["bar_pct"]) >= threshold and (now.astimezone(timezone.utc) - datetime.fromtimestamp(q["timestamp"], timezone.utc)).total_seconds() <= 900:
                event_key = f"move:{s}:{int(q['timestamp'])}"
                if event_key not in state["seen"]:
                    direction = "快速拉升" if q["bar_pct"] > 0 else "快速下挫"
                    alerts.append((event_key, f"{q['name']}出现{direction}：最近5分钟约 {q['bar_pct']:+.2f}%；日内 {q['day_pct']:+.2f}%；价格 {q['price']:.2f}。行情时间 {datetime.fromtimestamp(q['timestamp'], BJ).strftime('%Y-%m-%d %H:%M 北京时间')}。"))
        if alerts:
            body = "美股盘中异动（5分钟K线监测，免费行情源可能延迟）\n\n" + "\n\n".join(x[1] for x in alerts)
            if push("美股盘中异动提醒", body):
                for key, _ in alerts:
                    state["seen"][key] = now.isoformat()
        print(f"盘中行情成功 {len(quotes)}/{len(SYMBOLS)}；异动 {len(alerts) if in_session else 0}")
    else:
        print(f"当前非美股常规交易时段；北京时间 {now:%Y-%m-%d %H:%M:%S}，跳过行情异动扫描")

    # US market open/close snapshots: run in the first heartbeat window after each event.
    # 09:35-09:49 ET captures the opening 5-minute bar; 16:05-16:19 ET captures the close.
    event_kind = market_session_event(ny_now)
    if event_kind:
        event_key = f"market-{event_kind}:{ny_now:%Y-%m-%d}"
        if event_key not in state["seen"]:
            event_quotes, event_errors = market_quotes()
            today_quotes = {
                symbol: q for symbol, q in event_quotes.items()
                if datetime.fromtimestamp(q["timestamp"], NY).date() == ny_now.date()
            }
            label, report = build_market_snapshot(event_kind, today_quotes, event_errors, now, ny_now)
            if today_quotes:
                if push(label, report, priority="high"):
                    state["seen"][event_key] = now.isoformat()
                    print(f"{label}推送成功：当日有效行情 {len(today_quotes)}/{len(SYMBOLS)}")
            else:
                print(f"{label}暂未推送：没有取得纽约当日行情，等待下一次5分钟轮询重试")

    # Full summaries at 08:00 and 20:00 Beijing time; every-5-minute cron invokes this gate.
    summary_kind = None
    if now.minute < 15 and now.hour == 8:
        summary_kind = "早间美股全景总结"
    elif now.minute < 15 and now.hour == 20:
        summary_kind = "晚间美股全景总结"
    if summary_kind:
        quotes, quote_errors = market_quotes()
        lines = [f"# {summary_kind}", f"生成时间：{now:%Y-%m-%d %H:%M}（北京时间）",
                 "",
                 "## 美国三大指数与七家大型科技公司行情（免费行情接口，可能延迟；以接口时间为准）"]
        if quotes:
            lines.extend(fmt_quote(q) + f"；行情时间 {datetime.fromtimestamp(q['timestamp'], BJ):%m-%d %H:%M 北京时间}" for q in quotes.values())
        else:
            lines.append("本轮未取得可用行情；不以旧数据填充。")
        lines += ["", "## 美国重要新闻与华尔街动态"]
        for x in important[:30]:
            lines.append(f"- 【{x['source']}】{format_time_beijing(x.get('published'))}｜{translate_zh(x['title'])}｜原文：{x['link']}")
        if not important:
            lines.append("- 本轮新闻源未筛出重要线索；不代表全网没有重大消息。")
        lines += ["", "## 数据来源与运行状态", "- " + "；".join(feed_status),
                  "- 行情异常：" + ("；".join(quote_errors) if quote_errors else "无"),
                  "- 说明：新闻为多源公开RSS聚合；行情来自雅虎财经公开行情接口（非官方），可能延迟或限流；不等同交易所逐笔实时行情。"]
        report = "\n".join(lines)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(report, encoding="utf-8")
        summary_key = f"summary:{summary_kind}:{now:%Y-%m-%d}"
        if summary_key not in state["seen"]:
            if push(summary_kind, report):
                state["seen"][summary_key] = now.isoformat()
        print(f"{summary_kind}生成")
    save_state(state)
    print(f"完成：北京时间={now:%Y-%m-%d %H:%M:%S}；推送主题配置={'是' if TOPIC else '否'}")

if __name__ == "__main__":
    main()
