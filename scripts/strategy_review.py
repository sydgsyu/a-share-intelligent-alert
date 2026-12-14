import os
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd

LATEST = Path("data/latest.csv")
SIGNALS = Path("data/daily_signal_history.csv")
PRICES = Path("data/daily_market_prices.csv")
REPORT = Path("data/strategy_review.csv")

def main():
    if not LATEST.exists():
        raise SystemExit("data/latest.csv 不存在")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    force = os.getenv("FORCE_REVIEW_SNAPSHOT") == "1"
    # All review dates and windows use Beijing time; GitHub cron is converted from UTC.
    if not force and not (now.hour == 15 and 10 <= now.minute < 20):
        print("当前不在北京时间15:10-15:19日终快照窗口，跳过")
        return
    today = now.strftime("%Y-%m-%d")
    if not force and PRICES.exists():
        existing = pd.read_csv(PRICES, usecols=["日期"])
        if today in existing["日期"].astype(str).unique():
            print(f"{today}日终快照已存在，避免盘中重复覆盖")
            return

    market = pd.read_csv(LATEST).fillna("")
    required = {"代码", "名称", "最新价", "信号", "信号依据"}
    missing = required - set(market.columns)
    if missing:
        raise SystemExit("行情文件缺少复盘字段：" + ",".join(sorted(missing)))
    market["最新价"] = pd.to_numeric(market["最新价"], errors="coerce")
    market = market.dropna(subset=["最新价"])
    day = now.strftime("%Y-%m-%d")

    # Persist one market-wide price snapshot per trading date.
    prices = pd.read_csv(PRICES).fillna("") if PRICES.exists() else pd.DataFrame(
        columns=["日期", "代码", "名称", "收盘参考价"]
    )
    prices = prices[prices["日期"].astype(str) != day]
    daily_prices = market[["代码", "名称", "最新价"]].copy()
    daily_prices["日期"] = day
    daily_prices = daily_prices.rename(columns={"最新价": "收盘参考价"})
    prices = pd.concat([prices, daily_prices[["日期", "代码", "名称", "收盘参考价"]]], ignore_index=True)
    PRICES.parent.mkdir(parents=True, exist_ok=True)
    prices.to_csv(PRICES, index=False, encoding="utf-8-sig")

    # Store opportunity/risk signals from the same end-of-day snapshot.
    signals = pd.read_csv(SIGNALS).fillna("") if SIGNALS.exists() else pd.DataFrame(
        columns=["日期", "代码", "名称", "信号", "信号依据", "信号日价格"]
    )
    signals = signals[signals["日期"].astype(str) != day]
    selected = market[market["信号"].isin(["机会关注", "风险关注"])][
        ["代码", "名称", "信号", "信号依据", "最新价"]
    ].copy()
    selected["日期"] = day
    selected = selected.rename(columns={"最新价": "信号日价格"})
    signals = pd.concat([signals, selected[signals.columns]], ignore_index=True)
    signals.to_csv(SIGNALS, index=False, encoding="utf-8-sig")

    # Calculate true 1/3/5 subsequent trading-snapshot returns, not calendar-day estimates.
    prices["日期"] = prices["日期"].astype(str)
    dates = sorted(prices["日期"].unique())
    lookup = prices.set_index(["日期", "代码"])["收盘参考价"].to_dict()
    output = []
    for _, signal in signals.iterrows():
        signal_day = str(signal["日期"])
        later_days = [d for d in dates if d > signal_day]
        base = pd.to_numeric(pd.Series([signal["信号日价格"]]), errors="coerce").iloc[0]
        if pd.isna(base) or base <= 0:
            continue
        for horizon in (1, 3, 5):
            if len(later_days) < horizon:
                continue
            target_day = later_days[horizon - 1]
            future = pd.to_numeric(
                pd.Series([lookup.get((target_day, str(signal["代码"])))]),
                errors="coerce"
            ).iloc[0]
            if pd.isna(future):
                continue
            ret = (float(future) / float(base) - 1) * 100
            output.append({
                "信号日期": signal_day,
                "代码": signal["代码"],
                "名称": signal["名称"],
                "信号": signal["信号"],
                "观察周期": f"{horizon}个交易日",
                "目标日期": target_day,
                "信号日价格": round(float(base), 4),
                "目标日价格": round(float(future), 4),
                "区间涨跌幅%": round(ret, 3),
                "说明": "基于日终快照；不含交易成本、滑点及停牌处理优化",
            })
    report = pd.DataFrame(output)
    if not report.empty:
        report = report.drop_duplicates(
            subset=["信号日期", "代码", "信号", "观察周期"], keep="last"
        )
    report.to_csv(REPORT, index=False, encoding="utf-8-sig")
    print(
        f"日终价格快照：{len(daily_prices)}只；当日信号：{len(selected)}条；"
        f"有效复盘样本：{len(report)}条。样本不足时不计算胜率。"
    )

if __name__ == "__main__":
    main()
