import re
import time
from pathlib import Path

import akshare as ak
import pandas as pd
import requests

DATA = Path("data/latest.csv")
URL = "https://qt.gtimg.cn/q="
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}

def num(fields, index):
    try:
        value = float(fields[index])
        return value if pd.notna(value) else None
    except (ValueError, TypeError, IndexError):
        return None

def main():
    if not DATA.exists():
        raise SystemExit("缺少 data/latest.csv")
    listed = ak.stock_info_bj_name_code()
    if listed is None or listed.empty:
        raise RuntimeError("北交所证券名单接口返回空数据，拒绝声称已覆盖")
    listed = listed.rename(columns={"证券代码": "代码", "证券简称": "名称"})
    listed["代码"] = listed["代码"].astype(str).str.zfill(6)
    listed = listed[["代码", "名称"]].drop_duplicates("代码")
    print(f"Beijing exchange listed universe from AKShare/BSE source: {len(listed)}")

    quotes = {}
    symbols = ["bj" + code for code in listed["代码"]]
    for start in range(0, len(symbols), 40):
        batch = symbols[start:start + 40]
        response = requests.get(URL + ",".join(batch), headers=HEADERS, timeout=20)
        response.encoding = "gbk"
        response.raise_for_status()
        for line in response.text.splitlines():
            m = re.search(r'v_bj(\d{6})="([^"]*)"', line)
            if not m:
                continue
            code, payload = m.groups()
            f = payload.split("~")
            if len(f) < 50 or f[2] != code:
                continue
            price = num(f, 3)
            if not price or price <= 0:
                continue
            quotes[code] = {
                "最新价": price, "昨收": num(f, 4), "今开": num(f, 5),
                "成交量": (num(f, 36) or 0) * 100,
                "成交额": (num(f, 37) or 0) * 10000,
                "涨跌幅%": num(f, 32), "最高": num(f, 33), "最低": num(f, 34),
                "换手率%": num(f, 38), "量比": num(f, 49), "振幅%": num(f, 43),
                "腾讯行情时间": f[30],
            }
        time.sleep(0.2)

    rows = []
    for _, item in listed.iterrows():
        code = item["代码"]
        q = quotes.get(code)
        if not q:
            continue
        change = q["涨跌幅%"] or 0
        amp = q["振幅%"] or 0
        turnover = q["换手率%"] or 0
        reasons = []
        if change <= -3: reasons.append("日跌幅达到3%")
        if amp >= 8 and change <= -1.5: reasons.append("高振幅且收跌")
        if q["今开"] and q["今开"] > 0 and (q["最新价"] / q["今开"] - 1) * 100 <= -2.5 and change < 0:
            reasons.append("较开盘价明显走弱")
        if turnover >= 12 and change <= -1.5: reasons.append("高换手伴随下跌")
        risk_score = 2 * len(reasons)
        signal = "风险关注" if reasons else "普通观察"
        if risk_score >= 6: level = "高风险"
        elif risk_score >= 4: level = "较高风险"
        elif risk_score > 0: level = "风险关注"
        else: level = "无风险触发"
        rows.append({
            "代码": code, "名称": item["名称"], **q,
            "涨跌额": (q["最新价"] - q["昨收"]) if q["昨收"] else None,
            "信号": signal, "信号依据": "；".join(reasons) if reasons else "北交所普通观察",
            "风险触发项数": len(reasons), "规则强度分": risk_score, "风险等级": level,
            "趋势判断": "北交所复权日线待单独验证",
            "量能确认": f"腾讯实时量比 {q['量比']:.2f}" if q["量比"] else "缺少有效量比",
            "数据来源": "北交所证券名单(AKShare) + 腾讯行情",
            "扫描时间(北京时间)": pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y-%m-%d %H:%M:%S"),
            "市场板块": "北交所",
        })
    if not rows:
        raise RuntimeError("北交所名单已取得，但腾讯BJ行情全部未返回；不将名单冒充行情覆盖")
    new = pd.DataFrame(rows)
    old = pd.read_csv(DATA).fillna("")
    old["市场板块"] = old.get("市场板块", "沪深")
    old = old[~old["代码"].astype(str).str.zfill(6).isin(new["代码"])]
    combined = pd.concat([old, new], ignore_index=True, sort=False)
    combined.to_csv(DATA, index=False, encoding="utf-8-sig")
    print(f"BSE listed: {len(listed)}; Tencent valid quotes: {len(new)} ({len(new)/len(listed):.1%})")
    if len(new) / len(listed) < 0.80:
        raise RuntimeError("北交所实时行情覆盖率低于80%；已写入有效记录，但测试判定失败")
    print("PASS: BSE list and Tencent quote coverage passed 80% threshold.")

if __name__ == "__main__":
    main()
