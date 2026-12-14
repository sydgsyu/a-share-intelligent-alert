import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd
import requests

SINA_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData"
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Referer": "https://vip.stock.finance.sina.com.cn/mkt/",
}
PAGE_SIZE = 100
MAX_PAGES = 100


def request_sina_page(page):
    params = {
        "page": page, "num": PAGE_SIZE, "sort": "symbol", "asc": 1,
        "node": "hs_a", "symbol": "", "_s_r_a": "page",
    }
    errors = []
    for attempt in range(3):
        try:
            response = requests.get(SINA_URL, params=params, headers=HEADERS, timeout=(5, 12))
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                raise RuntimeError(f"新浪返回类型异常：{type(payload).__name__}")
            return payload
        except Exception as exc:
            errors.append(f"第{attempt + 1}次 {type(exc).__name__}: {exc}")
            if attempt < 2:
                time.sleep(2 ** attempt)
    raise RuntimeError("新浪全市场行情列表连续请求失败；" + " | ".join(errors))


def fetch_market_eastmoney():
    """Fallback full-market quote source when Sina is slow or unavailable."""
    url = "https://82.push2.eastmoney.com/api/qt/clist/get"
    fs = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
    rows = []
    page = 1
    while page <= 40:
        params = {
            "pn": page, "pz": 200, "po": 1, "np": 1, "fid": "f12",
            "ut": "bd1d9ddb04089700cf9c27f6f7426281", "fltt": 2, "invt": 2,
            "fs": fs,
            "fields": "f2,f3,f4,f5,f6,f7,f8,f9,f12,f14,f15,f16,f17,f18,f20,f21,f23",
        }
        last_error = None
        payload = None
        for attempt in range(3):
            try:
                response = requests.get(url, params=params, headers=HEADERS, timeout=(5, 12))
                response.raise_for_status()
                payload = response.json()
                break
            except Exception as exc:
                last_error = exc
                time.sleep(0.5 * (attempt + 1))
        if payload is None:
            raise RuntimeError(f"东方财富第{page}页请求失败：{type(last_error).__name__}: {last_error}")
        data = payload.get("data") or {}
        batch = data.get("diff") or []
        if isinstance(batch, dict):
            batch = list(batch.values())
        for item in batch:
            rows.append({
                "symbol": str(item.get("f12") or ""),
                "代码": str(item.get("f12") or ""),
                "名称": str(item.get("f14") or ""),
                "最新价": item.get("f2"),
                "涨跌幅%": item.get("f3"),
                "涨跌额": item.get("f4"),
                "成交量": item.get("f5"),
                "成交额": item.get("f6"),
                "振幅%": item.get("f7"),
                "换手率%": item.get("f8"),
                "市盈率": item.get("f9"),
                "最高": item.get("f15"),
                "最低": item.get("f16"),
                "今开": item.get("f17"),
                "昨收": item.get("f18"),
                "总市值": item.get("f20"),
                "流通市值": item.get("f21"),
                "pb": item.get("f23"),
            })
        total = int(data.get("total") or 0)
        print(f"东方财富备用行情：第{page}页，累计{len(rows)}只，接口总数{total}")
        if not batch or page * 200 >= total:
            break
        page += 1
        time.sleep(0.25)
    if len(rows) < 800:
        raise RuntimeError(f"东方财富备用行情覆盖不足：{len(rows)}只")
    df = pd.DataFrame(rows)
    for col in ("最新价","涨跌幅%","涨跌额","成交量","成交额","振幅%","换手率%",
                "市盈率","最高","最低","今开","昨收","总市值","流通市值","pb"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    code_mask = df["代码"].astype(str).str.match(r"^(000|001|002|003|300|301|600|601|603|605|688|689)")
    name_mask = ~df["名称"].astype(str).str.contains(r"ST|退", case=False, na=False)
    df = df[code_mask & name_mask].drop_duplicates(subset=["代码"]).reset_index(drop=True)
    if len(df) < 800:
        raise RuntimeError(f"东方财富有效沪深A股样本仅{len(df)}只，低于保护阈值")
    df["量比"] = float("nan")
    df.attrs["provider"] = "东方财富公开沪深A股行情列表（非交易所直连）"
    return df


def fetch_market():
    rows = []
    for page in range(1, MAX_PAGES + 1):
        batch = request_sina_page(page)
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        time.sleep(0.6)
    else:
        raise RuntimeError("新浪分页达到安全上限，停止扫描")

    if not rows:
        raise RuntimeError("新浪行情列表未返回股票数据")

    df = pd.DataFrame(rows)
    required = {"code", "name", "trade", "changepercent", "amount", "high", "low", "open", "settlement"}
    missing = required - set(df.columns)
    if missing:
        raise RuntimeError("新浪行情字段缺失：" + ",".join(sorted(missing)))

    df = df.rename(columns={
        "code": "代码", "name": "名称", "trade": "最新价",
        "changepercent": "涨跌幅%", "pricechange": "涨跌额",
        "volume": "成交量", "amount": "成交额", "high": "最高",
        "low": "最低", "open": "今开", "settlement": "昨收",
        "turnoverratio": "换手率%", "per": "市盈率",
        "mktcap": "总市值", "nmc": "流通市值",
    })
    numeric = ["最新价", "涨跌幅%", "涨跌额", "成交量", "成交额",
               "最高", "最低", "今开", "昨收", "换手率%", "市盈率",
               "总市值", "流通市值"]
    for col in numeric:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = float("nan")

    # 新浪列表未提供量比；保留为空，绝不伪造量比或据此触发机会信号。
    df["量比"] = float("nan")
    prev = df["昨收"].replace(0, pd.NA)
    df["振幅%"] = (df["最高"] - df["最低"]) / prev * 100
    df["振幅%"] = pd.to_numeric(df["振幅%"], errors="coerce")

    code_mask = df["代码"].astype(str).str.match(
        r"^(000|001|002|003|300|301|600|601|603|605|688|689)"
    )
    name_mask = ~df["名称"].astype(str).str.contains(r"ST|退", case=False, na=False)
    df = df[code_mask & name_mask].drop_duplicates(subset=["代码"]).reset_index(drop=True)
    if len(df) < 800:
        raise RuntimeError(
            f"有效沪深A股样本仅 {len(df)} 只，低于保护阈值；不写入不完整结果"
        )
    df.attrs["provider"] = "新浪财经公开沪深A股行情列表（非交易所直连）"
    return df


def classify(df):
    provider = df.attrs.get("provider", "公开行情源（非交易所直连）")
    df = df.copy()
    change = df["涨跌幅%"].fillna(0)
    amount = df["成交额"].fillna(0)
    volume_ratio = df["量比"]
    turnover = df["换手率%"].fillna(0)
    amplitude = df["振幅%"].fillna(0)
    open_price = df["今开"].replace(0, pd.NA)
    latest = df["最新价"]
    intraday_vs_open = (latest / open_price - 1) * 100

    # 当前新浪全市场列表不含量比，故机会信号暂不启用，避免把缺失数据当作确认。
    opportunity = (
        change.between(2.0, 6.5) &
        (amount >= 200_000_000) &
        volume_ratio.notna() & (volume_ratio >= 1.3) &
        turnover.between(1.0, 15.0) &
        (amplitude <= 8.0)
    )

    risk_drop = change <= -3.0
    risk_volatile_fall = (amplitude >= 8.0) & (change <= -1.5)
    risk_intraday_break = (intraday_vs_open <= -2.5) & (change < 0)
    risk_high_turnover_fall = (turnover >= 12.0) & (change <= -1.5)
    risk = risk_drop | risk_volatile_fall | risk_intraday_break | risk_high_turnover_fall

    df["信号"] = "普通观察"
    df.loc[opportunity, "信号"] = "机会关注"
    df.loc[risk, "信号"] = "风险关注"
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
            reasons.append("量比字段暂缺，机会信号不启用" if pd.isna(volume_ratio.loc[idx]) else "")
    df["信号依据"] = reasons

    # Explainable rule strength, not a statistical probability or buy/sell score.
    risk_score = (
        risk_drop.astype(int) * 2
        + risk_volatile_fall.astype(int) * 2
        + risk_intraday_break.astype(int) * 2
        + risk_high_turnover_fall.astype(int) * 2
    )
    df["风险触发项数"] = (
        risk_drop.astype(int) + risk_volatile_fall.astype(int)
        + risk_intraday_break.astype(int) + risk_high_turnover_fall.astype(int)
    )
    df["规则强度分"] = risk_score
    df["风险等级"] = "无风险触发"
    df.loc[risk & (risk_score >= 6), "风险等级"] = "高风险"
    df.loc[risk & risk_score.between(4, 5), "风险等级"] = "较高风险"
    df.loc[risk & (risk_score <= 3), "风险等级"] = "风险关注"
    df["趋势判断"] = "待接入复权日线后验证"
    df["行业强弱"] = "待接入可靠行业分类及板块行情"
    df["量能确认"] = "未验证：当前扫描源无量比"
    df["统计置信度"] = "未建立样本外统计，不提供概率"

    df["扫描时间(北京时间)"] = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
    df["数据来源"] = provider
    return df.sort_values(["信号", "成交额"], ascending=[True, False])


def main():
    try:
        raw = fetch_market()
    except Exception as sina_error:
        print(f"新浪行情源不可用，切换东方财富备用接口：{type(sina_error).__name__}: {sina_error}")
        raw = fetch_market_eastmoney()
    result = classify(raw)
    Path("data").mkdir(exist_ok=True)
    result.to_csv("data/latest.csv", index=False, encoding="utf-8-sig")
    print(
        f"扫描 {len(result)} 只沪深A股；机会 {sum(result['信号'] == '机会关注')}；"
        f"风险 {sum(result['信号'] == '风险关注')}；观察 {sum(result['信号'] == '普通观察')}"
    )
    print("数据来源：新浪财经；量比暂缺，机会信号保持关闭，避免误报。")


if __name__ == "__main__":
    main()
