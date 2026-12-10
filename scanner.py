import time
from datetime import datetime, timezone
from pathlib import Path
import requests
import pandas as pd

URL = "https://push2.eastmoney.com/api/qt/clist/get"
FIELDS = "f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f14,f15,f16,f17,f18,f20,f21"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}

def fetch_market():
    rows, page = [], 1
    while True:
        params = {
            "pn": page, "pz": 500, "po": 1, "np": 1,
            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
            "fltt": 2, "invt": 2, "fid": "f3",
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
            "fields": FIELDS,
        }
        payload = None
        last_error = None
        # Retry the primary host, then try Eastmoney's alternate quote host.
        for host in (URL, "https://push2his.eastmoney.com/api/qt/clist/get"):
            for attempt in range(3):
                try:
                    response = requests.get(host, params=params, headers=HEADERS, timeout=20)
                    response.raise_for_status()
                    candidate = response.json()
                    if not isinstance(candidate, dict) or "data" not in candidate:
                        raise RuntimeError("行情接口返回格式异常")
                    payload = candidate
                    break
                except Exception as exc:
                    last_error = exc
                    time.sleep(1.5 * (attempt + 1))
            if payload is not None:
                break
        if payload is None:
            raise RuntimeError(f"行情接口主备地址均失败：{last_error}")
        data = (payload.get("data") or {}).get("diff") or []
        if not data:
            break
        rows.extend(data)
        total = (payload.get("data") or {}).get("total", 0)
        if page * 500 >= total:
            break
        page += 1
        time.sleep(0.3)
    if not rows:
        raise RuntimeError("行情接口未返回数据，可能暂时限流或接口调整")
    df = pd.DataFrame(rows).rename(columns={
        "f12":"代码","f14":"名称","f2":"最新价","f3":"涨跌幅%",
        "f4":"涨跌额","f5":"成交量","f6":"成交额","f7":"振幅%",
        "f8":"换手率%","f9":"市盈率","f10":"量比","f15":"最高",
        "f16":"最低","f17":"今开","f18":"昨收","f20":"总市值","f21":"流通市值"
    })
    numeric = ["最新价","涨跌幅%","涨跌额","成交量","成交额","振幅%","换手率%","市盈率","量比","最高","最低","今开","昨收","总市值","流通市值"]
    for col in numeric:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    # Keep mainland A-share codes only; remove ST and delisting-risk names.
    df = df[df["代码"].astype(str).str.match(r"^(000|001|002|003|300|301|600|601|603|605|688|689)")]
    df = df[~df["名称"].astype(str).str.contains(r"ST|退", case=False, na=False)]
    return df.reset_index(drop=True)

def classify(df):
    df = df.copy()
    df["信号"] = "普通观察"
    opportunity = (
        (df["涨跌幅%"] >= 2.0) & (df["涨跌幅%"] <= 7.0) &
        (df["成交额"] >= 100_000_000) & (df["量比"] >= 1.2) &
        (df["换手率%"] >= 1.0)
    )
    risk = (
        (df["涨跌幅%"] <= -4.0) |
        ((df["振幅%"] >= 9.0) & (df["涨跌幅%"] <= -2.0))
    )
    df.loc[opportunity, "信号"] = "机会关注"
    df.loc[risk, "信号"] = "风险关注"
    df["扫描时间(UTC)"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return df.sort_values(["信号", "成交额"], ascending=[True, False])

def main():
    df = classify(fetch_market())
    Path("data").mkdir(exist_ok=True)
    df.to_csv("data/latest.csv", index=False, encoding="utf-8-sig")
    print(f"扫描 {len(df)} 只；机会 {sum(df['信号']=='机会关注')}；风险 {sum(df['信号']=='风险关注')}；观察 {sum(df['信号']=='普通观察')}")

if __name__ == "__main__":
    main()
