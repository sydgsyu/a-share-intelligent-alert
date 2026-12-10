import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

URLS = (
    "https://push2.eastmoney.com/api/qt/clist/get",
    "https://push2his.eastmoney.com/api/qt/clist/get",
)
FIELDS = "f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f14,f15,f16,f17,f18,f20,f21"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
PAGE_SIZE = 200
# This is the current Eastmoney沪深A股 universe filter. It is not a claim of
# complete coverage of every exchange (notably Beijing Stock Exchange).
MARKET_FILTER = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"


def request_page(page):
    params = {
        "pn": page, "pz": PAGE_SIZE, "po": 1, "np": 1,
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": 2, "invt": 2, "fid": "f3",
        "fs": MARKET_FILTER, "fields": FIELDS,
    }
    errors = []
    for host in URLS:
        for attempt in range(4):
            try:
                response = requests.get(host, params=params, headers=HEADERS, timeout=25)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
                    raise RuntimeError("返回结构异常或 data 为空")
                data = payload.get("data") or {}
                if not isinstance(data.get("diff"), list):
                    raise RuntimeError("行情分页缺少 diff 列表")
                return payload
            except Exception as exc:
                errors.append(f"{host} 第{attempt + 1}次: {type(exc).__name__}: {exc}")
                if attempt < 3:
                    time.sleep(2 ** attempt)
    raise RuntimeError("东方财富行情主备地址均失败；" + " | ".join(errors))


def fetch_market():
    rows = []
    expected_total = None
    page = 1
    while True:
        payload = request_page(page)
        data = payload.get("data") or {}
        batch = data.get("diff") or []
        if expected_total is None:
            expected_total = int(data.get("total") or 0)
        if not batch:
            break
        rows.extend(batch)
        if expected_total and len(rows) >= expected_total:
            break
        if not expected_total and len(batch) < PAGE_SIZE:
            break
        page += 1
        if page > 60:
            raise RuntimeError("分页超过安全上限，停止扫描以避免异常循环")
        time.sleep(0.8)

    if not rows:
        raise RuntimeError("行情接口未返回股票数据")
    df = pd.DataFrame(rows).rename(columns={
        "f12": "代码", "f14": "名称", "f2": "最新价", "f3": "涨跌幅%",
        "f4": "涨跌额", "f5": "成交量", "f6": "成交额", "f7": "振幅%",
        "f8": "换手率%", "f9": "市盈率", "f10": "量比", "f15": "最高",
        "f16": "最低", "f17": "今开", "f18": "昨收", "f20": "总市值", "f21": "流通市值"
    })
    numeric = ["最新价", "涨跌幅%", "涨跌额", "成交量", "成交额", "振幅%", "换手率%",
               "市盈率", "量比", "最高", "最低", "今开", "昨收", "总市值", "流通市值"]
    for col in numeric:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # 沪深A股代码范围；排除ST及退市整理类名称。
    code_mask = df["代码"].astype(str).str.match(
        r"^(000|001|002|003|300|301|600|601|603|605|688|689)"
    )
    name_mask = ~df["名称"].astype(str).str.contains(r"ST|退", case=False, na=False)
    df = df[code_mask & name_mask].drop_duplicates(subset=["代码"]).reset_index(drop=True)
    if len(df) < 800:
        raise RuntimeError(f"有效沪深A股样本仅 {len(df)} 只，低于保护阈值；本次结果不写入，避免用不完整数据覆盖旧结果")
    df.attrs["provider"] = "东方财富公开行情（主备域名）"
    df.attrs["provider_total"] = expected_total
    return df


def classify(df):
    df = df.copy()
    change = df["涨跌幅%"].fillna(0)
    amount = df["成交额"].fillna(0)
    volume_ratio = df["量比"].fillna(0)
    turnover = df["换手率%"].fillna(0)
    amplitude = df["振幅%"].fillna(0)
    open_price = df["今开"].replace(0, pd.NA)
    latest = df["最新价"]
    intraday_vs_open = (latest / open_price - 1) * 100

    # 机会条件偏向有成交、有量能且不过度追高；不是买入信号。
    opportunity = (
        change.between(2.0, 6.5) &
        (amount >= 200_000_000) &
        (volume_ratio >= 1.3) &
        turnover.between(1.0, 15.0) &
        (amplitude <= 8.0)
    )

    # 风险信号采用多条件并集；任何一项触发即进入风险关注。
    risk_drop = change <= -3.0
    risk_volatile_fall = (amplitude >= 8.0) & (change <= -1.5)
    risk_intraday_break = (intraday_vs_open <= -2.5) & (change < 0)
    risk_high_turnover_fall = (turnover >= 12.0) & (change <= -1.5)
    risk = risk_drop | risk_volatile_fall | risk_intraday_break | risk_high_turnover_fall

    df["信号"] = "普通观察"
    df.loc[opportunity, "信号"] = "机会关注"
    df.loc[risk, "信号"] = "风险关注"  # 风险优先级高于机会

    reasons = []
    for idx in df.index:
        if bool(risk.loc[idx]):
            why = []
            if bool(risk_drop.loc[idx]): why.append("日跌幅达到3%")
            if bool(risk_volatile_fall.loc[idx]): why.append("高振幅且收跌")
            if bool(risk_intraday_break.loc[idx]): why.append("较开盘价明显走弱")
            if bool(risk_high_turnover_fall.loc[idx]): why.append("高换手伴随下跌")
            reasons.append("；".join(why))
        elif bool(opportunity.loc[idx]):
            reasons.append("涨幅、成交额、量比、换手率及振幅符合初筛条件")
        else:
            reasons.append("")
    df["信号依据"] = reasons
    df["扫描时间(UTC)"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    df["数据来源"] = "东方财富公开行情"
    return df.sort_values(["信号", "成交额"], ascending=[True, False])


def main():
    raw = fetch_market()
    result = classify(raw)
    Path("data").mkdir(exist_ok=True)
    result.to_csv("data/latest.csv", index=False, encoding="utf-8-sig")
    print(
        f"扫描 {len(result)} 只沪深A股；机会 {sum(result['信号'] == '机会关注')}；"
        f"风险 {sum(result['信号'] == '风险关注')}；观察 {sum(result['信号'] == '普通观察')}"
    )
    print(f"数据来源：{result['数据来源'].iloc[0]}；风险识别：4项条件并集，风险优先")


if __name__ == "__main__":
    main()
