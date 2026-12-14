import hashlib
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd
import requests
from news_freshness import filter_fresh_news, parse_published

CN = ZoneInfo("Asia/Shanghai")
STATE = Path("data/news_seen.json")
OUT = Path("docs/news_latest.md")

# Broad event vocabulary: classify by event type, then retain the original headline
# so that keyword matches are clues for review, never an automatic buy/sell signal.
RISK = (
    "立案调查", "监管处罚", "行政处罚", "退市", "重大亏损", "业绩预亏",
    "业绩下修", "减持", "质押爆仓", "停产", "停业", "事故", "债务违约",
    "债务逾期", "破产重整", "重大诉讼", "被执行", "监管问询", "财务造假",
    "产品召回", "安全事故", "出口限制", "制裁", "关税上调"
)
CATALYST = (
    "政策支持", "政策发布", "政策出台", "实施方案", "行动方案", "专项债",
    "重大项目", "中标", "重大合同", "战略合作", "订单", "业绩预增",
    "业绩大增", "扭亏为盈", "回购", "增持", "产品涨价", "提价", "获批",
    "注册获批", "投产", "扩产", "产能", "技术突破", "新产品", "创新药",
    "商业航天", "人工智能", "算力", "半导体", "机器人", "低空经济",
    "电网投资", "储能", "核电", "并购重组", "资产注入"
)
MAJOR = (
    "中央经济工作会议", "政治局会议", "国务院常务会议", "国务院",
    "全国金融系统工作会议", "证监会", "央行", "中国人民银行",
    "金融监管总局", "财政部", "发改委", "工信部", "商务部",
    "国家能源局", "国家数据局", "交易所", "沪深北交易所",
    "降准", "降息", "货币政策", "财政政策", "资本市场", "稳市机制",
    "房地产政策", "产业规划", "五年规划", "监管规则", "指数调整",
    "关税", "贸易限制", "战争", "地缘政治", "原油", "汇率"
)

def translate_zh(text):
    text = str(text or "").strip()
    if not text or not any(ch.isascii() and ch.isalpha() for ch in text):
        return text
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client":"gtx","sl":"auto","tl":"zh-CN","dt":"t","q":text[:1800]},
            timeout=12
        )
        response.raise_for_status()
        data = response.json()
        translated = "".join(part[0] for part in data[0] if part and part[0]).strip()
        if translated and translated != text:
            return translated
        raise RuntimeError("Google翻译未返回有效译文")
    except Exception as exc:
        try:
            backup = requests.get(
                "https://api.mymemory.translated.net/get",
                params={"q": text[:450], "langpair": "en|zh-CN"},
                timeout=10
            )
            backup.raise_for_status()
            translated = str((backup.json().get("responseData") or {}).get("translatedText") or "").strip()
            if translated and translated.lower() != text[:450].lower() and "MYMEMORY WARNING" not in translated:
                print("Google翻译不可用，已切换备用中文翻译")
                return translated
        except Exception as backup_exc:
            print(f"备用中文翻译暂不可用：{type(backup_exc).__name__}")
        print(f"中文翻译服务暂不可用，保留原文：{type(exc).__name__}")
        return text

def fetch():
    """Aggregate independent free public feeds; one source failing must not erase the others."""
    import akshare as ak
    providers = [
        ("财联社电报", "stock_news_global_cls"),
        ("东方财富全球快讯", "stock_news_global_em"),
        ("同花顺全球快讯", "stock_news_global_ths"),
        ("新浪全球快讯", "stock_news_global_sina"),
    ]
    items, status = [], {}
    for source, function_name in providers:
        try:
            function = getattr(ak, function_name)
            df = function()
            if df is None or df.empty:
                status[source] = "空数据"
                continue
            count = 0
            for _, row in df.iterrows():
                d = {str(k): str(v).strip() for k, v in row.items() if pd.notna(v)}
                title = next((v for k, v in d.items() if any(w in k.lower() for w in ("标题", "title", "新闻名称"))), "")
                content = next((v for k, v in d.items() if any(w in k.lower() for w in ("内容", "content", "摘要", "新闻内容"))), "")
                stamp = next((v for k, v in d.items() if any(w in k.lower() for w in ("时间", "日期", "time", "date"))), "")
                link = next((v for k, v in d.items() if "链接" in k or "url" in k.lower()), "")
                if not title:
                    title = content[:120] if content else ""
                if not content:
                    content = title
                if title:
                    items.append({"来源": source, "时间": stamp, "标题": title[:300],
                                  "内容": content[:1200], "链接": link})
                    count += 1
            status[source] = f"成功 {count} 条" if count else "接口有数据但字段未识别"
        except Exception as exc:
            status[source] = f"失败：{type(exc).__name__}: {str(exc)[:160]}"
    if not items:
        raise RuntimeError("所有公开新闻源均未取得可解析资讯：" + "；".join(f"{k}={v}" for k, v in status.items()))
    # Deduplicate same headline/content across sources while retaining all source names.
    merged = {}
    for item in items:
        key = hashlib.sha256((item["标题"] + "|" + item["内容"][:160]).encode()).hexdigest()
        if key not in merged:
            merged[key] = item
        else:
            old = merged[key]
            old["来源"] += "、" + item["来源"]
            if not old["链接"] and item["链接"]:
                old["链接"] = item["链接"]
    return list(merged.values())[:600], status

def format_time_beijing(value):
    published = parse_published(value, default_timezone="Asia/Shanghai")
    if not published:
        return "来源时间未提供或无法解析"
    return published.astimezone(CN).strftime("%Y-%m-%d %H:%M:%S（北京时间）")

def classify(item):
    text = item["标题"] + " " + item["内容"]
    risk = [w for w in RISK if w in text]
    catalyst = [w for w in CATALYST if w in text]
    major = [w for w in MAJOR if w in text]
    if risk:
        category, hits = "风险消息", risk
    elif major:
        category, hits = "重要政策/宏观消息", major
    elif catalyst:
        category, hits = "机会催化线索", catalyst
    else:
        category, hits = "普通资讯", []
    item["类别"] = category
    item["触发词"] = "、".join(hits[:5])
    return item

def push(topic, server, title, body):
    if not topic:
        print("未配置NTFY_TOPIC：本轮只写看板和运行日志，未推送")
        return False
    last_error = None
    for attempt in range(3):
        try:
            response = requests.post(
                f"{server}/{topic}", data=body.encode(),
                headers={"Title": title.encode(), "Priority": "high", "Tags": "newspaper,chart_with_upwards_trend"},
                timeout=25
            )
            response.raise_for_status()
            return True
        except requests.RequestException as exc:
            last_error = exc
            print(f"ntfy推送失败，第{attempt + 1}/3次：{type(exc).__name__}: {exc}")
    print(f"ntfy连续3次推送失败：{last_error}")
    return False

def main():
    now = datetime.now(CN)
    items_raw, source_status = fetch()
    items_raw, stale_count, unknown_time_count = filter_fresh_news(
        items_raw, timestamp_key="时间", now=now, max_age_hours=96
    )
    print(f"新闻时效过滤：保留{len(items_raw)}条；过期剔除{stale_count}条；时间缺失/无法解析剔除{unknown_time_count}条；窗口=96小时")
    items = [classify(x) for x in items_raw]
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    cutoff = (now - timedelta(days=4)).strftime("%Y-%m-%d")
    state = {k: v for k, v in state.items() if k == "bootstrapped" or v == "sent" or str(v) >= cutoff}
    topic = os.getenv("NTFY_TOPIC", "").strip()
    server = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")

    is_weekend = now.weekday() >= 5
    prekey = "premarket:" + now.strftime("%Y-%m-%d")
    premarket = (not is_weekend and ((now.hour == 8 and now.minute >= 55) or (now.hour == 9 and now.minute <= 7))
                 and state.get(prekey) != "sent")

    important = [x for x in items if x["类别"] != "普通资讯"]
    risks = [x for x in items if x["类别"] == "风险消息"]
    catalysts = [x for x in items if x["类别"] == "机会催化线索"]
    policy = [x for x in items if x["类别"] == "重要政策/宏观消息"]

    if premarket:
        heading = "A股盘前消息与市场观察"
        lines = [
            f"# {heading}｜{now:%Y-%m-%d %H:%M}（北京时间）",
            f"- 本轮去重后资讯：{len(items)} 条；重要消息线索 {len(important)} 条。",
            "- 数据源状态：" + "；".join(f"{k}：{v}" for k, v in source_status.items()),
            f"- 分类：风险 {len(risks)} 条、机会催化 {len(catalysts)} 条、政策/宏观 {len(policy)} 条。",
            "- 说明：关键词仅用于筛选线索；每条消息仍需核实来源、发布时间、影响范围及是否已被市场消化。",
            "", "## 重点消息"
        ]
        for x in important[:35]:
            lines.append(f"- **{x['类别']}**｜{format_time_beijing(x['时间'])}｜{translate_zh(x['标题'])}｜触发依据：{x['触发词']}｜原文：{x['链接']}")
        if not important:
            lines.append("- 本轮接口正常，抓取到资讯，但没有筛出符合当前重要性规则的消息；这不等于全网没有重要消息。")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text("\n".join(lines), encoding="utf-8")
        title = f"A股{heading}｜{now:%m-%d}"
        pushed = push(topic, server, title, "\n".join(lines))
        if premarket and pushed:
            state[prekey] = "sent"
        print(f"{heading}生成；推送成功={pushed}；重要线索={len(important)}")

    # 每天08:00和19:00推送中国市场全景汇总；周末照常推送重要消息。
    summary_kind = None
    if now.hour == 8 and now.minute < 15:
        summary_kind = "A股早间全景汇总"
    elif now.hour == 19 and now.minute < 15:
        summary_kind = "A股晚间全景汇总"
    if summary_kind:
        summary_key = "summary:" + now.strftime("%Y-%m-%d:") + summary_kind
        if state.get(summary_key) != "sent":
            lines = [
                f"# {summary_kind}｜{now:%Y-%m-%d %H:%M}（北京时间）",
                f"- 本轮多源去重资讯：{len(items)}条；重要消息线索：{len(important)}条。",
                f"- 风险消息：{len(risks)}条；机会催化：{len(catalysts)}条；政策/宏观：{len(policy)}条。",
                "- 数据源状态：" + "；".join(f"{k}：{v}" for k, v in source_status.items()),
                "", "## 重要消息与市场影响线索"
            ]
            for x in important[:40]:
                lines.append(f"- 【{x['类别']}】{x['时间']}｜{translate_zh(x['标题'])}｜触发依据：{x['触发词']}｜原文：{x['链接']}")
            if not important:
                lines.append("- 本轮未筛出符合规则的重要消息；不代表市场没有变化。")
            # Include last available full-market scan snapshot, explicitly labelled with its own timestamp.
            latest = Path("data/latest.csv")
            if latest.exists():
                try:
                    market = pd.read_csv(latest).fillna("")
                    lines += ["", "## 最近一次A股全市场扫描"]
                    if "市场环境" in market and len(market):
                        lines.append(f"- 市场环境：{market['市场环境'].iloc[0]}")
                    if "市场上涨家数占比%" in market and len(market):
                        lines.append(f"- 上涨家数占比：{market['市场上涨家数占比%'].iloc[0]}%")
                    if "市场涨跌幅中位数%" in market and len(market):
                        lines.append(f"- 全市场涨跌幅中位数：{market['市场涨跌幅中位数%'].iloc[0]}%")
                    if "信号" in market:
                        opp = market[market["信号"] == "机会关注"]
                        risk_rows = market[market["信号"] == "风险关注"]
                        lines.append(f"- 当前扫描机会信号：{len(opp)}只；风险信号：{len(risk_rows)}只")
                        for _, row in pd.concat([opp.head(8), risk_rows.head(8)]).iterrows():
                            lines.append(f"  - {row.get('名称','')}（{row.get('代码','')}）：{row.get('信号','')}；依据：{row.get('信号依据','')}")
                    lines.append("- 注：行情部分来自最近一次全市场扫描，不冒充当前实时行情。")
                except Exception as exc:
                    lines.append(f"- 最近一次行情看板读取失败：{type(exc).__name__}")
            review_path = Path("data/strategy_review.csv")
            if review_path.exists():
                try:
                    review = pd.read_csv(review_path).fillna("")
                    if {"观察周期", "区间涨跌幅%"}.issubset(review.columns):
                        lines += ["", "## 近期策略复盘（按后续交易日快照）"]
                        review["区间涨跌幅%"] = pd.to_numeric(review["区间涨跌幅%"], errors="coerce")
                        for horizon in ("1个交易日", "3个交易日", "5个交易日"):
                            sample = review[(review["观察周期"] == horizon) & review["区间涨跌幅%"].notna()]
                            if len(sample) >= 5:
                                win_rate = (sample["区间涨跌幅%"] > 0).mean() * 100
                                average_return = sample["区间涨跌幅%"].mean()
                                lines.append(f"- {horizon}：有效样本{len(sample)}条；正收益占比{win_rate:.1f}%；平均区间涨跌幅{average_return:+.2f}%。")
                            else:
                                lines.append(f"- {horizon}：有效样本{len(sample)}条，样本不足5条，暂不计算胜率。")
                        lines.append("- 注：复盘按真实后续交易日快照计算，不等同于实盘收益，未扣交易成本与滑点。")
                except Exception as exc:
                    lines.append(f"- 策略复盘读取失败：{type(exc).__name__}")
            report = "\n".join(lines)
            OUT.parent.mkdir(parents=True, exist_ok=True)
            OUT.write_text(report, encoding="utf-8")
            pushed = push(topic, server, summary_kind, report)
            if pushed:
                state[summary_key] = "sent"
            print(f"{summary_kind}生成；推送成功={pushed}")

    # On first run after a monitoring gap, suppress only items older than 12 hours.
    # Recent important items remain eligible for catch-up and are drained in batches.
    if not state.get("bootstrapped"):
        baseline_cutoff = now - timedelta(hours=12)
        suppressed = 0
        for x in important:
            published = parse_published(x.get("时间"))
            if published and published.astimezone(CN) < baseline_cutoff:
                key = hashlib.sha256((x["时间"] + "|" + x["标题"] + "|" + x["内容"][:150]).encode()).hexdigest()
                state[key] = now.strftime("%Y-%m-%d")
                suppressed += 1
        state["bootstrapped"] = True
        print(f"首次运行/恢复运行：仅将12小时前的{suppressed}条重要资讯设为历史基线；近12小时消息进入补发队列")
    pushable_important = important

    alerts = []
    for x in pushable_important:
        key = hashlib.sha256((x["时间"] + "|" + x["标题"] + "|" + x["内容"][:150]).encode()).hexdigest()
        if key not in state:
            alerts.append(x)

    # 每条重要消息单独发送一条ntfy通知；逐条成功后才写入去重状态。
    # 若中途失败，后续未发送消息留在队列，下一轮继续补发，避免整批丢失。
    alerts = alerts[:12]
    if alerts:
        sent_count = 0
        failed = False
        for x in alerts:
            key = hashlib.sha256((x["时间"] + "|" + x["标题"] + "|" + x["内容"][:150]).encode()).hexdigest()
            title_text = translate_zh(x["标题"])
            content_text = translate_zh(x["内容"][:450])
            message_title = f"A股重要消息｜{x['类别']}"
            body = (
                f"类别：{x['类别']}\\n"
                f"发布时间：{format_time_beijing(x['时间'])}\\n"
                f"中文标题：{title_text}\\n"
                f"中文内容：{content_text}\\n"
                f"触发依据：{x['触发词']}\\n"
                f"信息来源：{x['来源']}\\n"
                f"原文链接：{x['链接']}\\n\\n"
                "提示：单条消息线索仍需核验公告原文、影响范围及市场是否已提前反映。"
            )
            if not push(topic, server, message_title, body):
                failed = True
                print("本条推送失败，停止本轮队列；未发送消息将在下一轮继续补发。")
                break
            state[key] = "sent"
            sent_count += 1
            print(f"单条重要消息推送成功：{title_text[:80]}")
        print(f"新增重要消息队列={len(alerts)}条；逐条成功={sent_count}条；待补发={len(alerts)-sent_count}条；本轮推送失败={failed}")
    else:
        print("本轮无新增重要消息；接口抓取成功，不等于全网无消息")

    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"新闻扫描完成：多源去重={len(items)}条；数据源=" + "；".join(f"{k}:{v}" for k, v in source_status.items()) + f"；周末={is_weekend}，盘前={premarket}，实时监控模式={True}")

if __name__ == "__main__":
    main()
