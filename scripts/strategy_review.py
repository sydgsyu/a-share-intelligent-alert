import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

LATEST = Path("data/latest.csv")
HISTORY = Path("data/daily_signal_history.csv")
REPORT = Path("data/strategy_review.csv")

def main():
    if not LATEST.exists():
        raise SystemExit("data/latest.csv 不存在")
    now = datetime.now(timezone.utc)
    # Snapshot only after 15:10 China time (07:10 UTC); do not mistake intraday prices for closes.
    if os.getenv("FORCE_REVIEW_SNAPSHOT") != "1" and now.hour < 7 or (
        os.getenv("FORCE_REVIEW_SNAPSHOT") != "1" and now.hour == 7 and now.minute < 10
    ):
        print("尚未到北京时间15:10，跳过日终策略复盘快照")
        return
    df = pd.read_csv(LATEST).fillna("")
    required = {"代码", "名称", "最新价", "信号", "信号依据"}
    missing = required - set(df.columns)
    if missing:
        raise SystemExit("行情文件缺少复盘字段：" + ",".join(sorted(missing)))
    df["最新价"] = pd.to_numeric(df["最新价"], errors="coerce")
    df = df.dropna(subset=["最新价"])
    df = df[df["信号"].isin(["机会关注", "风险关注"])]
    day = now.strftime("%Y-%m-%d")
    if HISTORY.exists():
        hist = pd.read_csv(HISTORY).fillna("")
    else:
        hist = pd.DataFrame(columns=["日期", "代码", "名称", "信号", "信号依据", "信号日价格"])
    if not df.empty:
        snap = df[["代码", "名称", "信号", "信号依据", "最新价"]].copy()
        snap["日期"] = day
        snap = snap.rename(columns={"最新价": "信号日价格"})
        hist = hist[hist["日期"].astype(str) != day]
        hist = pd.concat([hist, snap[hist.columns]], ignore_index=True)
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        hist.to_csv(HISTORY, index=False, encoding="utf-8-sig")
        print(f"日终信号快照：{day}，{len(snap)}条")
    else:
        print(f"{day}无机会/风险信号，仍继续更新历史表现")
    # Evaluate each signal after 1/3/5 subsequent recorded trading-day snapshots.
    all_prices = pd.read_csv(LATEST).copy()
    current = pd.to_numeric(all_prices.set_index("代码")["最新价"], errors="coerce").to_dict()
    dates = sorted(hist["日期"].astype(str).unique()) if not hist.empty else []
    output = []
    for _, row in hist.iterrows():
        later = [x for x in dates if x > str(row["日期"])]
        for horizon in (1, 3, 5):
            if len(later) < horizon:
                continue
            # Future quote is sourced from the latest available market scan for that code;
            # horizon is counted only when a later daily snapshot exists, not calendar days.
            price = current.get(str(row["代码"]))
            base = pd.to_numeric(pd.Series([row["信号日价格"]]), errors="coerce").iloc[0]
            if pd.isna(price) or pd.isna(base) or base <= 0:
                continue
            ret = (float(price) / float(base) - 1) * 100
            output.append({
                "信号日期": row["日期"], "代码": row["代码"], "名称": row["名称"],
                "信号": row["信号"], "观察周期": f"{horizon}个后续交易日已出现",
                "当前累计涨跌幅%": round(ret, 3),
                "说明": "当前价相对信号日价格；仅作追踪，尚非严格第N日收益",
            })
    pd.DataFrame(output).to_csv(REPORT, index=False, encoding="utf-8-sig")
    print(f"复盘跟踪记录：{len(output)}条；样本未成熟时不计算胜率。")

if __name__ == "__main__":
    main()
