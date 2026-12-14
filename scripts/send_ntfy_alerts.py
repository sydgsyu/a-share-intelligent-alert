import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd
import requests

DATA = Path("data/latest.csv")
STATE = Path("data/ntfy_sent.json")
MAX_ITEMS_PER_DIGEST = 8

def is_true(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "y")


def valid_early_reason(value, kind):
    """Require a concrete leading-indicator explanation; reject score/tier text."""
    reason = str(value or "").strip()
    if not reason:
        return False
    forbidden = ("风险分", "机会分", "风险等级", "高风险", "较高风险",
                 "风险确认", "风险观察", "未触发市场级风险阈值",
                 "提前/确认风险识别", "风险评分", "机会评分")
    if any(token in reason for token in forbidden):
        return False
    if kind == "risk":
        return (
            ("价格尚未大幅下跌" in reason and "行业平均涨幅" in reason)
            or ("日线趋势为" in reason and "行业同步转弱" in reason)
            or ("个股相对大盘偏弱" in reason and "行业平均涨幅" in reason)
        )
    return (
        "趋势保持偏强" in reason
        and ("窄幅整理" in reason or "量比" in reason)
        and "行业平均涨幅" in reason
    )
def main():
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC 未配置；跳过手机推送（不会影响扫描）")
        return
    if not DATA.exists():
        raise SystemExit("扫描结果不存在，拒绝发送空预警")

    df = pd.read_csv(DATA).fillna("")
    required = {"代码", "名称", "信号", "涨跌幅%", "信号依据"}
    missing = required - set(df.columns)
    if missing:
        raise SystemExit("扫描结果缺少字段：" + ",".join(sorted(missing)))

    server = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
    if not server.startswith(("https://", "http://")):
        raise SystemExit("NTFY_SERVER 必须是完整的 http(s) 地址")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    day_key = now.strftime("%Y-%m-%d")
    sent = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    # Keep only the last 7 days to prevent the deduplication state growing forever.
    cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    # Backward compatibility: old versions stored True; retain those keys for this run.
    sent = {
        k: (day_key if v is True else str(v))
        for k, v in sent.items()
        if v is True or (isinstance(v, str) and v >= cutoff)
    }

    # Never push signals from stale Friday/holiday quotes on weekends.
    # Tencent's timestamp is YYYYMMDDHHMMSS; only today's verified quotes can alert.
    if "腾讯行情时间" not in df.columns:
        print("缺少腾讯行情时间戳：停止手机预警，防止使用陈旧行情")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    quote_stamp = df["腾讯行情时间"].astype(str).str.replace(r"\.0$", "", regex=True).str.slice(0, 14)
    quote_dt = pd.to_datetime(quote_stamp, format="%Y%m%d%H%M%S", errors="coerce")
    fresh_mask = quote_dt.dt.date == now.date()
    fresh_ratio = float(fresh_mask.mean()) if len(df) else 0.0
    if fresh_ratio < 0.75:
        latest_quote = quote_dt.max()
        print(f"行情过期或非交易日：最新行情时间={latest_quote}；当日有效覆盖率={fresh_ratio:.1%}；停止手机预警")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    df = df.loc[fresh_mask].copy()
    print(f"行情时间校验通过：当日有效股票{len(df)}只，覆盖率{fresh_ratio:.1%}")

    # Market-wide risk is sent once per regime per China trading day,
    # separately from individual stock alerts.
    regime = str(df["市场环境"].iloc[0]) if "市场环境" in df and len(df) else "数据不足"
    if regime in ("风险升温", "系统性偏弱"):
        market_key = f"{day_key}|市场风险|{regime}"
        if market_key not in sent:
            breadth = df["市场上涨家数占比%"].iloc[0] if "市场上涨家数占比%" in df else "未知"
            median = df["市场涨跌幅中位数%"].iloc[0] if "市场涨跌幅中位数%" in df else "未知"
            adv = int((pd.to_numeric(df["涨跌幅%"], errors="coerce") > 0).sum())
            dec = int((pd.to_numeric(df["涨跌幅%"], errors="coerce") < 0).sum())
            title = "⚠️ A股系统性风险预警" if regime == "系统性偏弱" else "⚠️ A股市场风险升温"
            body = (
                f"扫描时间：{now.strftime('%Y-%m-%d %H:%M（北京时间）')}\n"
                f"市场状态：{regime}\n上涨家数占比：{breadth}%\n"
                f"涨跌幅中位数：{median}%\n上涨：{adv}只；下跌：{dec}只\n"
                "这是市场广度预警，不是等个股跌到-5%或-7%才提示。"
                "请重点观察指数是否继续走弱、下跌家数是否扩散及行业是否同步转弱。"
            )
            response = requests.post(
                f"{server}/{topic}", data=body.encode("utf-8"),
                headers={"Title": title.encode("utf-8"), "Priority": "high", "Tags": "warning"},
                timeout=20,
            )
            response.raise_for_status()
            sent[market_key] = day_key
            print(f"ntfy market warning sent: {regime}, breadth={breadth}, median={median}")

    # Push only dedicated leading-signal gates; confirmed large drops remain on the dashboard.
    if not {"提前机会信号", "提前风险信号"}.issubset(df.columns):
        print("缺少提前信号字段：本轮不推送个股，避免退回旧的追跌/追涨规则")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    opportunity_rows = df[df["提前机会信号"].apply(is_true)].copy()
    risk_rows = df[df["提前风险信号"].apply(is_true)].copy()
    opportunity_rows["信号依据"] = opportunity_rows["提前机会依据"].astype(str)
    risk_rows["信号依据"] = risk_rows["提前风险依据"].astype(str)
    # Hard gate: legacy score/tier text and unsupported reasons never reach mobile.
    opportunity_rows = opportunity_rows[
        opportunity_rows["信号依据"].apply(lambda x: valid_early_reason(x, "opportunity"))
    ].copy()
    risk_rows = risk_rows[
        risk_rows["信号依据"].apply(lambda x: valid_early_reason(x, "risk"))
    ].copy()
    opportunity_rows["信号"] = "机会关注"
    risk_rows["信号"] = "风险关注"
    alerts = pd.concat([opportunity_rows, risk_rows], ignore_index=True)
    # A flag without a concrete, auditable reason is not a push-worthy signal.
    alerts = alerts[alerts["信号依据"].astype(str).str.strip().ne("")].copy()
    if alerts.empty:
        print("本轮没有达到提前预警门槛且具备明确依据的个股；普通观察和已发生的大幅涨跌仅留在看板")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    alerts["涨跌幅数值"] = pd.to_numeric(alerts["涨跌幅%"], errors="coerce")
    # One alert per stock and signal type per China trading day.
    alerts["事件键"] = alerts.apply(
        lambda r: f"{day_key}|{r['代码']}|{r['信号']}", axis=1
    )
    new_alerts = alerts[~alerts["事件键"].isin(sent)].copy()
    if new_alerts.empty:
        print("本轮没有新的信号；已按股票、信号类型和日期去重")
        return

    # Separate opportunity and risk digests; do not mix different signal classes.
    for signal, group in new_alerts.groupby("信号", sort=False):
        if signal == "风险关注":
            group = group.sort_values("涨跌幅数值", ascending=True, na_position="last")
            title = f"⚠️ A股提前风险预警｜新增{len(group)}只"
            tag = "warning"
            rows = []
            for _, row in group.head(MAX_ITEMS_PER_DIGEST).iterrows():
                level = "提前风险预警"
                rows.append(
                    f"{level}｜{row['代码']} {row['名称']}\n"
                    f"信号依据：{row['信号依据']}\n"
                    f"当前涨跌幅仅作行情背景：{row['涨跌幅数值']:.2f}%"
                )
        else:
            group = group.sort_values("涨跌幅数值", ascending=False, na_position="last")
            title = f"A股提前机会线索｜新增{len(group)}只"
            tag = "chart_with_upwards_trend"
            rows = [
                f"{row['代码']} {row['名称']}｜机会信号\n"
                f"信号依据：{row['信号依据']}\n"
                f"当前涨跌幅仅作行情背景：{row['涨跌幅数值']:.2f}%"
                for _, row in group.head(MAX_ITEMS_PER_DIGEST).iterrows()
            ]

        omitted = len(group) - min(len(group), MAX_ITEMS_PER_DIGEST)
        timestamp = now.strftime("%Y-%m-%d %H:%M（北京时间）")
        body = (
            f"扫描时间：{timestamp}\n"
            f"本类新增信号：{len(group)}只；以下按优先级展示最多{MAX_ITEMS_PER_DIGEST}只。\n\n"
            + "\n\n".join(rows)
        )
        if omitted > 0:
            body += f"\n\n另有{omitted}只，请打开看板查看完整名单。"
        body += "\n\n说明：这是规则筛选提醒，不构成买卖建议；请结合实时行情复核。"

        response = requests.post(
            f"{server}/{topic}",
            data=body.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": "high" if signal == "风险关注" else "default",
                "Tags": tag,
            },
            timeout=20,
        )
        response.raise_for_status()
        print(f"ntfy sent: {signal}, {len(group)} new, shown={min(len(group), MAX_ITEMS_PER_DIGEST)}")
        # Mark only after the server confirms acceptance.
        for key in group["事件键"]:
            sent[key] = day_key

    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
