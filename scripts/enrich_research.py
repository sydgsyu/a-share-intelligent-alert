import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import baostock as bs
import pandas as pd
import requests

from balanced_scoring import apply_balanced_scores

DATA = Path("data/latest.csv")
OUT = Path("data/research_enriched.csv")
TENCENT_URL = "https://qt.gtimg.cn/q="
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}

def tencent_symbol(code):
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return "sh" + code
    if code.startswith(("4", "8", "92")):
        return "bj" + code
    return "sz" + code

def fetch_tencent(codes):
    """Fetch bounded concurrent batches; isolate a slow/failed batch from the full scan."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    symbols = [tencent_symbol(c) for c in codes]
    batches = [symbols[i:i + 50] for i in range(0, len(symbols), 50)]

    def fetch_batch(batch):
        response = requests.get(
            TENCENT_URL + ",".join(batch),
            headers=HEADERS,
            timeout=(5, 12),
        )
        response.encoding = "gbk"
        response.raise_for_status()
        parsed = {}
        for line in response.text.splitlines():
            m = re.search(r'v_(?:sh|sz|bj)(\d{6})="([^"]*)"', line)
            if not m:
                continue
            code, payload = m.groups()
            fields = payload.split("~")
            if len(fields) < 50 or fields[2] != code:
                continue

            def num(i):
                try:
                    value = float(fields[i])
                    return value if value > 0 else None
                except (ValueError, TypeError, IndexError):
                    return None

            parsed[code] = {
                "腾讯现价": num(3),
                "腾讯成交量手": num(6),
                "腾讯成交额万元": num(37),
                "量比": num(49),
                "腾讯行情时间": fields[30] if len(fields) > 30 else "",
            }
        return parsed

    quotes, failures = {}, []
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(fetch_batch, batch): i for i, batch in enumerate(batches, 1)}
        for future in as_completed(futures):
            batch_no = futures[future]
            try:
                quotes.update(future.result())
            except Exception as exc:
                failures.append(f"{batch_no}批:{type(exc).__name__}")
    print(f"腾讯量比批次：成功{len(batches)-len(failures)}/{len(batches)}批；有效股票{len(quotes)}/{len(symbols)}只")
    if failures:
        print("腾讯量比失败批次（已隔离，不阻断扫描）：" + "、".join(failures[:12]))
    return quotes

def bs_rows(rs):
    if rs.error_code != "0":
        raise RuntimeError(f"BaoStock query failed: {rs.error_code} {rs.error_msg}")
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    return pd.DataFrame(rows, columns=rs.fields)

def bao_code(code):
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return "sh." + code
    if code.startswith(("4", "8", "92")):
        return "bj." + code
    return "sz." + code

def technical_features(bs_code):
    fields = "date,code,open,high,low,close,volume,amount,adjustflag,turn,tradestatus,pctChg,isST"
    end = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    start = end - timedelta(days=150)
    rs = bs.query_history_k_data_plus(
        bs_code, fields, start_date=start.isoformat(), end_date=end.isoformat(),
        frequency="d", adjustflag="2"
    )
    hist = bs_rows(rs)
    if hist.empty:
        return None
    for col in ("close", "volume", "tradestatus"):
        hist[col] = pd.to_numeric(hist[col], errors="coerce")
    hist = hist[(hist["tradestatus"] == 1) & hist["close"].notna()].sort_values("date")
    if len(hist) < 60:
        return None
    close = hist["close"]
    vol = hist["volume"]
    last = close.iloc[-1]
    ma = {n: close.tail(n).mean() for n in (5, 10, 20, 60)}
    vol5 = vol.tail(5).mean()
    vol20 = vol.tail(20).mean()
    vol_ratio_daily = (vol.iloc[-1] / vol5) if vol5 and vol5 > 0 else None
    if last > ma[5] > ma[10] > ma[20] > ma[60]:
        trend = "多头排列"
    elif last < ma[5] < ma[10] < ma[20] < ma[60]:
        trend = "空头排列"
    elif last > ma[20] and ma[5] > ma[20]:
        trend = "偏强震荡"
    elif last < ma[20] and ma[5] < ma[20]:
        trend = "偏弱震荡"
    else:
        trend = "均线交织"
    return {
        "前复权MA5": round(ma[5], 4), "前复权MA10": round(ma[10], 4),
        "前复权MA20": round(ma[20], 4), "前复权MA60": round(ma[60], 4),
        "前复权趋势": trend,
        "日成交量/近5日均量": round(vol_ratio_daily, 3) if vol_ratio_daily is not None else "",
        "近5日均量": round(vol5, 2), "近20日均量": round(vol20, 2),
        "日线样本数": len(hist), "日线最新日期": hist["date"].iloc[-1],
        "日线来源": "BaoStock前复权日线",
    }

def industry_feature(bs_code, day):
    try:
        rs = bs.query_stock_industry(code=bs_code, date=day)
        data = bs_rows(rs)
        if data.empty:
            return ""
        for key in ("industry", "industryName"):
            if key in data.columns:
                return str(data.iloc[0][key])
        return ""
    except Exception:
        return ""

def main():
    if not DATA.exists():
        raise SystemExit("缺少 data/latest.csv")
    df = pd.read_csv(DATA).fillna("")
    if df.empty or "代码" not in df:
        raise SystemExit("行情清单为空或缺少代码列")

    codes = df["代码"].astype(str).str.zfill(6).tolist()
    cache_only = os.getenv("CACHE_ONLY", "0") == "1"
    tq = {} if cache_only else fetch_tencent(codes)
    for col in ("量比", "腾讯现价", "腾讯成交量手", "腾讯成交额万元", "腾讯行情时间"):
        df[col] = df["代码"].astype(str).str.zfill(6).map(
            {k: v.get(col) for k, v in tq.items()}
        )
    df["量比"] = pd.to_numeric(df["量比"], errors="coerce")
    quote_coverage = int(df["量比"].notna().sum())

    # BaoStock history/industry is a daily batch, not a five-minute task.
    # Reuse the persisted cache for all later intraday scans on the same China date.
    cache_path = Path("data/research_cache.csv")
    china_day = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    old_cache = pd.read_csv(cache_path).fillna("") if cache_path.exists() else pd.DataFrame()
    cache_is_current = (
        not old_cache.empty
        and "研究批次日期" in old_cache.columns
        and old_cache["研究批次日期"].astype(str).max() == china_day
    )
    skip_baostock = os.getenv("SKIP_BAOSTOCK", "0") == "1"
    if skip_baostock:
        cache_df = old_cache
        print(f"盘中快速扫描：复用已保存的BaoStock深度研究缓存 {len(cache_df)} 只；不在5分钟扫描中重复请求历史日线。")
    elif cache_is_current:
        cache_df = old_cache
        print(f"BaoStock daily cache hit: {len(cache_df)} symbols; no repeated history calls.")
    else:
        # Research-depth refresh is limited to the existing risk names and the 200 most
        # liquid names; the cache accumulates coverage over time but does not claim full-market history.
        df["_成交额排序"] = pd.to_numeric(df.get("成交额", 0), errors="coerce").fillna(0)
        # Bound the daily BaoStock workload: all-market screening still covers every symbol,
        # while deep history/industry enrichment prioritizes the 200 most liquid names plus
        # up to 100 highest-liquidity opportunity/risk candidates.
        signal_focus = df[df["信号"].isin(["机会关注", "风险关注"])].nlargest(100, "_成交额排序")["代码"].astype(str).str.zfill(6)
        liquid = df.nlargest(200, "_成交额排序")["代码"].astype(str).str.zfill(6)
        focus = set(signal_focus.tolist()) | set(liquid.tolist())
        day = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        technical, industries = {}, {}
        login = bs.login()
        if login.error_code != "0":
            raise SystemExit(f"BaoStock登录失败：{login.error_code} {login.error_msg}")
        try:
            for i, code in enumerate(sorted(focus), 1):
                bcode = bao_code(code)
                if bcode.startswith("bj."):
                    continue  # BaoStock does not reliably cover Beijing; do not fabricate.
                try:
                    feat = technical_features(bcode)
                    if feat:
                        technical[code] = feat
                    industries[code] = industry_feature(bcode, day)
                except Exception as exc:
                    print(f"enrichment warning {code}: {type(exc).__name__}: {exc}")
                if i % 25 == 0:
                    print(f"BaoStock enrichment progress: {i}/{len(focus)}")
                    time.sleep(0.4)
        finally:
            bs.logout()

        rows = []
        feature_cols = ["前复权MA5","前复权MA10","前复权MA20","前复权MA60","前复权趋势",
                        "日成交量/近5日均量","近5日均量","近20日均量","日线样本数","日线最新日期","日线来源"]
        previous = {}
        if not old_cache.empty and "代码" in old_cache:
            previous = {str(row["代码"]).zfill(6): row.to_dict() for _, row in old_cache.iterrows()}
        for code in sorted(focus):
            record = previous.get(code, {"代码": code})
            record.update({k: v for k, v in technical.get(code, {}).items()})
            record["所属行业"] = industries.get(code, record.get("所属行业", ""))
            record["研究批次日期"] = china_day
            rows.append(record)
        # Keep historical cache rows outside today's refresh set.
        refreshed = {str(row["代码"]).zfill(6) for row in rows}
        rows.extend(v for k, v in previous.items() if k not in refreshed)
        cache_df = pd.DataFrame(rows)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_df.to_csv(cache_path, index=False, encoding="utf-8-sig")
        print(f"BaoStock daily refresh complete: refreshed {len(focus)} focus symbols; cached {len(cache_df)} symbols.")

    if cache_only:
        print(f"深度研究缓存刷新完成：{len(cache_df)}只；本任务只保存研究缓存，不覆盖盘中行情文件。")
        return

    technical_cols = ["前复权MA5","前复权MA10","前复权MA20","前复权MA60","前复权趋势",
                      "日成交量/近5日均量","近5日均量","近20日均量","日线样本数","日线最新日期","日线来源"]
    technical = {}
    industries = {}
    if not cache_df.empty:
        for _, cached in cache_df.iterrows():
            code = str(cached.get("代码", "")).zfill(6)
            technical[code] = {col: cached.get(col, "") for col in technical_cols}
            industries[code] = cached.get("所属行业", "")

    for col in ("前复权MA5","前复权MA10","前复权MA20","前复权MA60","前复权趋势",
                "日成交量/近5日均量","近5日均量","近20日均量","日线样本数","日线最新日期","日线来源"):
        df[col] = df["代码"].astype(str).str.zfill(6).map({k: v.get(col, "") for k,v in technical.items()})
    df["所属行业"] = df["代码"].astype(str).str.zfill(6).map(industries).fillna("")
    # Re-evaluate opportunity rules only where the provider supplied a real volume-ratio value.
    change = pd.to_numeric(df.get("涨跌幅%", pd.Series(index=df.index, dtype=float)), errors="coerce")
    amount = pd.to_numeric(df.get("成交额", pd.Series(index=df.index, dtype=float)), errors="coerce")
    turnover = pd.to_numeric(df.get("换手率%", pd.Series(index=df.index, dtype=float)), errors="coerce")
    amplitude = pd.to_numeric(df.get("振幅%", pd.Series(index=df.index, dtype=float)), errors="coerce")
    ratio = pd.to_numeric(df["量比"], errors="coerce")
    opportunity = (
        change.between(2.0, 6.5) & (amount >= 200_000_000) &
        ratio.notna() & (ratio >= 1.3) & turnover.between(1.0, 15.0) &
        (amplitude <= 8.0)
    )
    is_risk = df["信号"].eq("风险关注")
    df.loc[opportunity & ~is_risk, "信号"] = "机会关注"
    df.loc[opportunity & ~is_risk, "信号依据"] = "涨幅、成交额、腾讯量比、换手率及振幅符合初筛条件"
    df.loc[~opportunity & df["信号"].eq("机会关注"), "信号"] = "普通观察"
    df["量能确认"] = df["量比"].apply(
        lambda x: f"腾讯实时量比 {float(x):.2f}" if pd.notna(x) and str(x) not in ("", "0")
        else "缺少有效量比，机会信号关闭"
    )
    df["趋势判断"] = df["前复权趋势"].replace("", "日线数据未取得")
    df["行业数据状态"] = df["所属行业"].apply(lambda x: "已取得" if str(x).strip() else "未取得")
    # Blank/unknown industry must remain unknown; never aggregate all missing names as one sector.
    valid_industry = df["所属行业"].astype(str).str.strip().ne("")
    df["行业样本数"] = pd.NA
    df["行业样本平均涨跌幅%"] = pd.NA
    df["行业上涨占比%"] = pd.NA
    if valid_industry.any():
        grouped = df.loc[valid_industry].groupby("所属行业")
        df.loc[valid_industry, "行业样本数"] = grouped["代码"].transform("count").to_numpy()
        sector_change = pd.to_numeric(df.loc[valid_industry, "涨跌幅%"], errors="coerce")
        sector_groups = sector_change.groupby(df.loc[valid_industry, "所属行业"])
        df.loc[valid_industry, "行业样本平均涨跌幅%"] = sector_groups.transform("mean").round(3).to_numpy()
        df.loc[valid_industry, "行业上涨占比%"] = sector_groups.transform(
            lambda values: (values > 0).mean() * 100
        ).round(1).to_numpy()
    df = df.drop(columns=["_成交额排序"], errors="ignore")
    # Replace the legacy labels with the balanced model, retaining old labels for audit.
    df = apply_balanced_scores(df)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(DATA, index=False, encoding="utf-8-sig")
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"Tencent valid volume-ratio coverage: {quote_coverage}/{len(df)} ({quote_coverage/len(df):.1%})")
    technical_valid = sum(bool(v.get("日线最新日期")) for v in technical.values())
    industry_valid = sum(bool(v) for v in industries.values())
    print(f"BaoStock technical history cache: {technical_valid}/{len(technical)} symbols")
    print(f"Industry classification cache: {industry_valid}/{len(industries)} symbols")
    print("NOTE: Tencent volRatio is the provider's field; missing values stay missing. BaoStock daily volume ratio is separately labelled and is not intraday volume ratio.")

if __name__ == "__main__":
    main()
