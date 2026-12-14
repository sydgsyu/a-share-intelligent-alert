import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd
import requests

CN = ZoneInfo("Asia/Shanghai")
POOL_URL = "https://82.push2.eastmoney.com/api/qt/clist/get"
TREND_URL = "https://push2.eastmoney.com/api/qt/stock/trends2/get"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://quote.eastmoney.com/",
}
BOARDS = {
    "上海主板": ("m:1 t:2", 1),
    "深圳主板": ("m:0 t:6", 0),
    "创业板": ("m:0 t:80", 0),
    "科创板": ("m:1 t:23", 1),
    "北交所": ("m:0 t:81 s:2048", 0),
}
SAMPLES = {
    "上海主板": ["600519", "601318", "603259", "605499", "600000"],
    "深圳主板": ["000001", "000858", "001979", "002594", "003816"],
    "创业板": ["300750", "300308", "301269", "301236", "300274"],
    "科创板": ["688981", "688041", "688256", "688111", "688008"],
}
HISTORY = Path("data/auction_history.csv")
REPORT = Path("docs/auction_latest.md")

def get_json(url, params, retries=2):
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=18)
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                raise RuntimeError("行情接口返回格式不是JSON对象")
            return data
        except Exception as exc:
            last = exc
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"行情请求失败：{type(last).__name__}: {last}")

def number(value):
    try:
        x = float(value)
        return x if pd.notna(x) else None
    except (TypeError, ValueError):
        return None

def wait_for_final_auction():
    now = datetime.now(CN)
    if now.weekday() >= 5:
        print("周末不执行集合竞价采集")
        return None
    target = now.replace(hour=9, minute=26, second=5, microsecond=0)
    deadline = now.replace(hour=9, minute=29, second=0, microsecond=0)
    if now < target:
        seconds = (target - now).total_seconds()
        print(f"等待东方财富09:26最终撮合记录稳定：{seconds:.1f}秒")
        time.sleep(seconds)
        now = datetime.now(CN)
    if now >= deadline:
        raise RuntimeError(f"已错过09:26:05—09:28:59采集窗口，当前北京时间{now:%H:%M:%S}；拒绝用盘后全天成交冒充竞价量")
    return now

def fetch_board_pool():
    rows = []
    seen = set()
    for board, (fs, market_id) in BOARDS.items():
        page = 1
        while page <= 40:
            payload = get_json(POOL_URL, {
                "pn": page, "pz": 200, "po": 1, "np": 1,
                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                "fltt": 2, "invt": 2, "fid": "f12", "fs": fs,
                "fields": "f5,f6,f12,f13,f14,f17,f18,f26,f100,f292",
            })
            data = payload.get("data") or {}
            batch = data.get("diff") or []
            if isinstance(batch, dict):
                batch = list(batch.values())
            for item in batch:
                code = str(item.get("f12") or "").zfill(6)
                if not code or code in seen:
                    continue
                seen.add(code)
                rows.append({
                    "代码": code, "名称": str(item.get("f14") or ""),
                    "板块": board, "市场代码": int(item.get("f13") or market_id),
                    "行业": str(item.get("f100") or ""),
                    "竞价量手": number(item.get("f5")),
                    "竞价额元": number(item.get("f6")),
                    "竞价价": number(item.get("f17")),
                    "昨收": number(item.get("f18")),
                })
            total = int(data.get("total") or 0)
            print(f"{board}：第{page}页，累计{len(rows)}只，板块总数{total}")
            if not batch or page * 200 >= total:
                break
            page += 1
    return rows

def verify_sample(stock, trade_date):
    market_id = stock["市场代码"]
    code = stock["代码"]
    payload = get_json(TREND_URL, {
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "ndays": 1, "iscr": 1, "iscca": 0,
        "secid": f"{market_id}.{code}",
    })
    data = payload.get("data") or {}
    prefix = f"{trade_date} 09:26,"
    row = next((x for x in (data.get("trends") or []) if x.startswith(prefix)), None)
    if row is None:
        return {"代码": code, "通过": False, "原因": "缺少09:26源记录"}
    cells = row.split(",")
    if len(cells) != 8:
        return {"代码": code, "通过": False, "原因": f"字段数异常{len(cells)}"}
    trend_amount = number(cells[6])
    trend_price = number(cells[2])
    snapshot_amount = stock["竞价额元"]
    snapshot_price = stock["竞价价"]
    amount_ok = trend_amount is not None and snapshot_amount is not None and round(trend_amount) == round(snapshot_amount)
    price_ok = trend_price is not None and snapshot_price is not None and abs(trend_price - snapshot_price) <= 0.011
    return {"代码": code, "通过": bool(amount_ok and price_ok),
            "竞价额一致": amount_ok, "竞价价一致": price_ok}

def send_ntfy(title, body):
    topic = os.getenv("NTFY_TOPIC", "").strip()
    server = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
    if not topic:
        print("NTFY_TOPIC未配置：竞价候选只写入看板，不发送手机提醒")
        return False
    r = requests.post(f"{server}/{topic}", data=body.encode("utf-8"),
        headers={"Title": title.encode("utf-8"), "Priority": "high", "Tags": "chart_with_upwards_trend"},
        timeout=20)
    r.raise_for_status()
    return True

def write_report(lines):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("# A股09:25集合竞价最终撮合监测\n\n" + "\n".join(lines), encoding="utf-8")

def main():
    captured_at = wait_for_final_auction()
    if captured_at is None:
        return
    trade_date = captured_at.date().isoformat()
    pool = fetch_board_pool()
    if len(pool) < 3000:
        raise RuntimeError(f"沪深京股票池异常：仅取得{len(pool)}只；拒绝生成全市场竞价结论")
    df = pd.DataFrame(pool)
    board_counts = df.groupby("板块")["代码"].nunique().to_dict()
    minimums = {"上海主板": 500, "深圳主板": 500, "创业板": 500, "科创板": 300, "北交所": 100}
    missing_boards = [f"{board}={board_counts.get(board, 0)}" for board, minimum in minimums.items()
                      if board_counts.get(board, 0) < minimum]
    if missing_boards:
        raise RuntimeError("板块覆盖不足，拒绝发布全市场竞价信号：" + "；".join(missing_boards))
    snapshot_finished = datetime.now(CN)
    if snapshot_finished.hour > 9 or (snapshot_finished.hour == 9 and snapshot_finished.minute >= 29):
        raise RuntimeError(f"批量快照完成时间已超过09:29：{snapshot_finished:%H:%M:%S}；拒绝混入连续竞价成交")
    sample_results = []
    sample_codes = {code for codes in SAMPLES.values() for code in codes}
    sample_stocks = df[df["代码"].isin(sample_codes)].to_dict("records")
    # Select five currently listed BSE securities from the latest full-market scan.
    latest_path = Path("data/latest.csv")
    latest = pd.read_csv(latest_path).fillna("") if latest_path.exists() else pd.DataFrame()
    if not latest.empty:
        if "市场板块" in latest.columns:
            bse = latest[latest["市场板块"].astype(str).str.contains("北交所", na=False)].copy()
            if "成交额" in bse.columns:
                bse["_amount"] = pd.to_numeric(bse["成交额"], errors="coerce").fillna(0)
                bse = bse.sort_values("_amount", ascending=False)
            bse_codes = bse["代码"].astype(str).str.zfill(6).head(5).tolist()
            sample_stocks.extend(df[df["代码"].isin(bse_codes)].to_dict("records"))
    if len(sample_stocks) != 25:
        raise RuntimeError(f"沪深京五板块竞价校验样本不完整：{len(sample_stocks)}/25")
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(verify_sample, row, trade_date) for row in sample_stocks]
        for future in as_completed(futures):
            sample_results.append(future.result())
    passed = sum(1 for x in sample_results if x.get("通过"))
    df["竞价价"] = pd.to_numeric(df["竞价价"], errors="coerce")
    df["昨收"] = pd.to_numeric(df["昨收"], errors="coerce")
    df["竞价量手"] = pd.to_numeric(df["竞价量手"], errors="coerce")
    df["竞价额元"] = pd.to_numeric(df["竞价额元"], errors="coerce")
    df["竞价涨跌幅%"] = (df["竞价价"] / df["昨收"] - 1) * 100
    price_valid = df["竞价价"].notna() & df["昨收"].notna() & (df["竞价价"] > 0) & (df["昨收"] > 0)
    coverage = int(price_valid.sum()) / len(df)
    if passed != 25 or coverage < 0.90:
        lines = [
            f"采集时间：{captured_at:%Y-%m-%d %H:%M:%S}（北京时间）",
            f"沪深四板股票池：{len(df)}只；有效竞价参考价：{int(price_valid.sum())}只；覆盖率：{coverage:.1%}",
            f"25只沪深京跨板块样本核验：{passed}/25，未通过生产质量门槛。",
            "本轮不保存历史基准、不生成机会/风险推送；请勿把不完整数据当作无信号。",
            "样本核验详情：" + "；".join(f"{x['代码']}：{'通过' if x.get('通过') else x.get('原因','字段不一致')}" for x in sample_results),
        ]
        write_report(lines)
        raise RuntimeError(f"竞价数据质量不合格：样本{passed}/25，覆盖率{coverage:.1%}")

    df = df[price_valid].copy()
    if not latest.empty and "代码" in latest.columns:
        latest["代码"] = latest["代码"].astype(str).str.zfill(6)
        for col in ("前复权MA20", "前复权MA60", "前复权趋势"):
            if col in latest.columns:
                lookup = latest.set_index("代码")[col].to_dict()
                df[col] = df["代码"].map(lookup)
    df["交易日"] = trade_date
    df["竞价量手"] = df["竞价量手"].fillna(0)
    df["竞价额元"] = df["竞价额元"].fillna(0)
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    old = pd.read_csv(HISTORY).fillna("") if HISTORY.exists() else pd.DataFrame()
    if not old.empty:
        old = old[old["交易日"].astype(str) != trade_date]
    combined = pd.concat([old, df[["交易日","代码","名称","板块","行业","竞价价","昨收","竞价涨跌幅%","竞价量手","竞价额元"]]], ignore_index=True)
    combined["交易日"] = combined["交易日"].astype(str)
    dates = sorted(combined["交易日"].unique())[-31:]
    combined = combined[combined["交易日"].isin(dates)].copy()
    combined.to_csv(HISTORY, index=False, encoding="utf-8-sig")

    industry_labels = df["行业"].astype(str).str.strip()
    industry_source = df[industry_labels.ne("") & ~industry_labels.str.lower().isin(["-", "nan", "none"])].copy()
    industry = industry_source.groupby("行业", dropna=False).agg(
        行业样本数=("代码","count"),
        行业竞价平均涨跌幅=("竞价涨跌幅%","mean"),
        行业上涨占比=("竞价涨跌幅%",lambda x: (x > 0).mean()),
    ).reset_index()
    industry_map = {str(r["行业"]): r for _, r in industry.iterrows()}
    history_old = combined[combined["交易日"] != trade_date].copy()
    volume_medians = history_old.groupby("代码")["竞价量手"].apply(
        lambda x: pd.to_numeric(x, errors="coerce").tail(5).median()
    ).to_dict()
    history_counts = history_old.groupby("代码")["交易日"].nunique().to_dict()
    df["过去5日竞价量中位数手"] = df["代码"].map(volume_medians)
    df["有效历史天数"] = df["代码"].map(history_counts).fillna(0).astype(int)
    df["竞价量相对5日中位数"] = df.apply(
        lambda r: r["竞价量手"] / r["过去5日竞价量中位数手"]
        if r["有效历史天数"] >= 5 and pd.notna(r["过去5日竞价量中位数手"]) and r["过去5日竞价量中位数手"] > 0 else None, axis=1)
    df["行业竞价平均涨跌幅%"] = df["行业"].map(lambda x: number(industry_map.get(str(x), {}).get("行业竞价平均涨跌幅")))
    df["行业竞价上涨占比%"] = df["行业"].map(lambda x: number(industry_map.get(str(x), {}).get("行业上涨占比")) * 100 if str(x) in industry_map else None)

    opp = df[
        df["竞价涨跌幅%"].between(0.2, 2.8)
        & (df["竞价量相对5日中位数"] >= 1.5)
        & (df["行业竞价平均涨跌幅%"] >= 0.35)
        & (df["行业竞价上涨占比%"] >= 60)
        & (df["竞价额元"] >= 5_000_000)
    ].sort_values(["竞价量相对5日中位数","行业竞价上涨占比%"], ascending=False)
    risk = df[
        df["竞价涨跌幅%"].between(-2.8, -0.2)
        & (df["竞价量相对5日中位数"] >= 1.5)
        & (df["行业竞价平均涨跌幅%"] <= -0.35)
        & (df["行业竞价上涨占比%"] <= 40)
        & (df["竞价额元"] >= 5_000_000)
    ].sort_values(["竞价量相对5日中位数","行业竞价上涨占比%"], ascending=[False,True])

    lines = [
        f"采集时间：{captured_at:%Y-%m-%d %H:%M:%S}（北京时间）",
        f"股票池：沪深主板、创业板、科创板、北交所共{len(pool)}只；有效参考价{len(df)}只；覆盖率{coverage:.1%}",
        f"数据质量：25只沪深京跨板块样本核验{passed}/25通过；竞价价格、匹配量额以东方财富09:26最终撮合记录为准。",
        f"机会候选：{len(opp)}只；风险候选：{len(risk)}只；具备至少5个历史竞价样本的股票：{int((df['有效历史天数'] >= 5).sum())}只。",
        "",
        "## 机会候选（竞价线索，仍需09:30后确认）",
    ]
    for _, r in opp.head(20).iterrows():
        lines.append(f"- **{r['代码']} {r['名称']}**：竞价涨幅{r['竞价涨跌幅%']:+.2f}%；竞价量为过去5日中位数的{r['竞价量相对5日中位数']:.2f}倍；行业平均{r['行业竞价平均涨跌幅%']:+.2f}%，行业上涨占比{r['行业竞价上涨占比%']:.0f}%；竞价额{r['竞价额元']/10000:.0f}万元。")
    if opp.empty:
        lines.append("- 本轮没有满足全部条件的机会候选。")
    lines += ["", "## 风险候选（竞价线索，仍需09:30后确认）"]
    for _, r in risk.head(20).iterrows():
        lines.append(f"- **{r['代码']} {r['名称']}**：竞价涨幅{r['竞价涨跌幅%']:+.2f}%；竞价量为过去5日中位数的{r['竞价量相对5日中位数']:.2f}倍；行业平均{r['行业竞价平均涨跌幅%']:+.2f}%，行业上涨占比{r['行业竞价上涨占比%']:.0f}%；竞价额{r['竞价额元']/10000:.0f}万元。")
    if risk.empty:
        lines.append("- 本轮没有满足全部条件的风险候选。")
    lines += [
        "",
        "## 数据边界与确认规则",
        "- 本轮使用东方财富沪深京五板块批量行情快照，并以25只沪深京跨板块个股09:26趋势源记录交叉核验；样本不一致则整轮拒绝发布信号。",
        "- 当前公开批量接口可验证竞价参考价、最终匹配量和匹配金额；没有取得可核验的买方/卖方未匹配量字段，因此不把买卖失衡写成事实。",
        "- 同阶段量能比较使用同一股票过去5个交易日09:25最终竞价量中位数；历史样本不足5天时不触发机会/风险候选。",
        "- 行业共振按本轮竞价涨跌幅计算；竞价候选不等于买卖指令，需观察09:30—09:35连续竞价是否确认。",
    ]
    write_report(lines)
    print(f"竞价快照质量通过：{passed}/20；覆盖率{coverage:.1%}；机会候选{len(opp)}只；风险候选{len(risk)}只。")

    if not opp.empty:
        body = "A股集合竞价机会候选（待09:30后确认）\n\n" + "\n".join(
            f"{r['代码']} {r['名称']}｜涨幅{r['竞价涨跌幅%']:+.2f}%｜竞价量/过去5日中位数{r['竞价量相对5日中位数']:.2f}倍｜行业平均{r['行业竞价平均涨跌幅%']:+.2f}%｜行业上涨占比{r['行业竞价上涨占比%']:.0f}%"
            for _, r in opp.head(12).iterrows())
        send_ntfy("A股竞价机会候选", body)
    if not risk.empty:
        body = "A股集合竞价风险候选（待09:30后确认）\n\n" + "\n".join(
            f"{r['代码']} {r['名称']}｜涨幅{r['竞价涨跌幅%']:+.2f}%｜竞价量/过去5日中位数{r['竞价量相对5日中位数']:.2f}倍｜行业平均{r['行业竞价平均涨跌幅%']:+.2f}%｜行业上涨占比{r['行业竞价上涨占比%']:.0f}%"
            for _, r in risk.head(12).iterrows())
        send_ntfy("A股竞价风险候选", body)

if __name__ == "__main__":
    main()
