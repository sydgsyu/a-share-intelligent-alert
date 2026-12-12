import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

CN = timezone(timedelta(hours=8))
URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://vip.stock.finance.sina.com.cn/mkt/"}

def main():
    now = datetime.now(CN)
    if now.hour != 9 or not 23 <= now.minute <= 29:
        print(f"非竞价窗口 {now:%H:%M}，跳过")
        return

    rows = []
    for page in range(1, 101):
        response = requests.get(
            URL,
            params={"page": page, "num": 100, "sort": "symbol", "asc": 1,
                    "node": "hs_a", "symbol": "", "_s_r_a": "page"},
            headers=HEAD, timeout=20
        )
        response.raise_for_status()
        batch = response.json()
        if not isinstance(batch, list):
            raise RuntimeError("新浪行情返回格式异常")
        rows.extend(batch)
        if len(batch) < 100:
            break

    df = pd.DataFrame(rows)
    required = {"code", "name", "open", "settlement"}
    if df.empty or not required.issubset(df.columns):
        raise RuntimeError("缺少竞价参考价格字段，拒绝生成信号")

    df = df.rename(columns={"code": "代码", "name": "名称", "open": "竞价参考价", "settlement": "昨收"})
    df["竞价参考价"] = pd.to_numeric(df["竞价参考价"], errors="coerce")
    df["昨收"] = pd.to_numeric(df["昨收"], errors="coerce")
    df = df[df["代码"].astype(str).str.match(r"^(000|001|002|003|300|301|600|601|603|605|688|689)")].copy()
    valid = df["竞价参考价"].notna() & df["昨收"].notna() & (df["昨收"] > 0) & (df["竞价参考价"] > 0)
    df = df[valid].copy()
    if len(df) < 800:
        raise RuntimeError(f"有效参考价格覆盖不足：{len(df)}只；拒绝把缺失数据当成无异动")

    df["竞价参考涨跌幅%"] = (df["竞价参考价"] / df["昨收"] - 1) * 100
    # The current Sina endpoint has not been verified to expose call-auction
    # matched volume, unmatched buy/sell volume, or a time series of indicative
    # match prices. Therefore price gaps are context only, never opportunity/risk
    # alerts. Do not push a +3%/-3% gap as a leading signal.
    large_gap = df[df["竞价参考涨跌幅%"].abs() >= 3].copy()
    lines = [
        f"北京时间：{now:%Y-%m-%d %H:%M}",
        f"有效参考价格样本：{len(df)}只",
        f"参考价格偏离昨收达到±3%的股票：{len(large_gap)}只（仅作背景观察，不触发机会/风险推送）",
        "",
        "【本轮竞价数据完整性】",
        "当前新浪接口仅用于读取竞价参考价格与昨收；尚未核验其是否提供真实竞价匹配量、未匹配买卖量及09:15—09:25连续虚拟撮合变化。",
        "因此本轮不把高开/低开幅度当作资金信号，不发送追涨或追跌式竞价提醒。",
        "",
        "【下一步正式信号条件】",
        "机会：09:20后虚拟匹配价格保持/改善 + 匹配量相对历史同阶段明显放大 + 买方未匹配量占优 + 行业多股共振 + 开盘幅度不过度。",
        "风险：09:20后虚拟匹配价格持续走弱 + 卖方未匹配量占优 + 匹配量放大 + 跌破关键支撑倾向 + 行业同步转弱。",
        "09:15—09:20可撤单阶段只记为试探线索；09:20—09:25不可撤单阶段用于观察信号是否持续；09:25最终撮合后仍需09:30—09:35开盘量价确认。",
        "未取得真实竞价量价字段前，不生成虚假的资金异动结论。"
    ]

    Path("docs").mkdir(exist_ok=True)
    Path("docs/auction_latest.md").write_text("# A股09:25集合竞价监测\n\n" + "\n".join(lines), encoding="utf-8")
    print("竞价监测报告已生成；本轮不推送高开/低开幅度信号。")

if __name__ == "__main__":
    main()
