"""Balanced A-share scoring engine.

Scores are rule-based research ranks, not probabilities or return forecasts.
Missing inputs remain missing and reduce coverage; they are never imputed as positive.
"""
import math
import pandas as pd


def _num(value):
    try:
        if value is None or str(value).strip() == "":
            return None
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _text(value):
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def apply_balanced_scores(frame):
    df = frame.copy()
    if df.empty:
        return df

    if "信号" in df and "旧规则信号" not in df:
        df["旧规则信号"] = df["信号"].fillna("").astype(str)

    changes = pd.to_numeric(df.get("涨跌幅%", pd.Series(index=df.index, dtype=float)), errors="coerce")
    amounts = pd.to_numeric(df.get("成交额", pd.Series(index=df.index, dtype=float)), errors="coerce")
    breadth = float((changes > 0).mean()) if changes.notna().any() else None
    median_change = float(changes.median()) if changes.notna().any() else None

    if breadth is None:
        regime, market_score = "数据不足", 0
    elif breadth < 0.30 or (median_change is not None and median_change <= -2.0):
        regime, market_score = "系统性偏弱", 0
    elif breadth < 0.42 or (median_change is not None and median_change <= -0.8):
        regime, market_score = "风险升温", 4
    elif breadth >= 0.60 and median_change is not None and median_change > 0.5:
        regime, market_score = "偏强", 15
    else:
        regime, market_score = "震荡", 8

    opportunity_scores, opportunity_coverage, risk_scores, risk_coverage = [], [], [], []
    opportunity_tiers, risk_tiers, explanations = [], [], []
    relative_strengths, market_risk_notes = [], []
    early_opportunity_flags, early_risk_flags = [], []
    early_opportunity_reasons, early_risk_reasons = [], []

    for idx, row in df.iterrows():
        change = _num(row.get("涨跌幅%"))
        amount = _num(row.get("成交额"))
        ratio = _num(row.get("量比"))
        turnover = _num(row.get("换手率%"))
        amplitude = _num(row.get("振幅%"))
        trend = _text(row.get("前复权趋势") or row.get("趋势判断"))
        industry = _text(row.get("所属行业"))
        sector_move = _num(row.get("行业样本平均涨跌幅%"))
        sector_n = _num(row.get("行业样本数"))
        latest, opening = _num(row.get("最新价")), _num(row.get("今开"))
        relative_strength = (change - median_change) if change is not None and median_change is not None else None
        relative_strengths.append(round(relative_strength, 2) if relative_strength is not None else "")

        # Opportunity score: 15 + 15 + 20 + 15 + 15 + 10 + 10 = 100.
        op_score, op_available, reasons = market_score, (15 if breadth is not None else 0), []
        if industry and sector_move is not None:
            op_available += 15
            if sector_n is not None and sector_n >= 3:
                op_score += 15 if sector_move >= 0.8 else 11 if sector_move > 0 else 5 if sector_move >= -0.8 else 0
            else:
                op_score += 8 if sector_move > 0 else 3
        if trend and trend not in ("日线数据未取得", "待接入复权日线后验证", "北交所复权日线待单独验证"):
            op_available += 20
            op_score += {"多头排列": 20, "偏强震荡": 14, "均线交织": 8, "偏弱震荡": 3, "空头排列": 0}.get(trend, 5)
        if amount is not None and ratio is not None:
            op_available += 15
            liquidity_points = 15 if amount >= 200_000_000 else 11 if amount >= 100_000_000 else 7 if amount >= 30_000_000 else 0
            ratio_points = 15 if 1.2 <= ratio <= 2.5 else 9 if 1.0 <= ratio < 1.2 or 2.5 < ratio <= 3.5 else 3
            op_score += min(liquidity_points, ratio_points)
            if turnover is not None and turnover > 18:
                op_score -= 3
        if change is not None and amplitude is not None:
            op_available += 15
            op_score += 15 if 1 <= change <= 5.5 and amplitude <= 7 else 10 if 0 < change <= 6.5 and amplitude <= 9 else 3 if change > 0 else 0
            if latest is not None and opening is not None and opening > 0:
                if latest >= opening:
                    op_score += 0
                elif change > 0:
                    op_score -= 2
        # Fundamental/event quality and risk/reward remain explicitly unavailable
        # until point-in-time fundamental data and a validated stop/target model exist.
        op_score = max(0, min(100, round(op_score)))
        op_cov = round(op_available, 1)
        # Conservative tiers: A requires >=90% data coverage; B >=80%.
        countertrend = (
            regime in ("风险升温", "系统性偏弱")
            and change is not None and change >= 1.0
            and relative_strength is not None and relative_strength >= 2.0
            and amount is not None and amount >= 200_000_000
            and ratio is not None and ratio >= 1.5
            and trend not in ("空头排列", "偏弱震荡")
            and op_cov >= 45
        )
        if countertrend:
            op_tier = "逆势强势观察" if trend in ("多头排列", "偏强震荡") else "逆势强势候选"
            reasons.append("逆势强于大盘至少2个百分点，且量能、流动性满足初筛；日线趋势已验证" if trend in ("多头排列", "偏强震荡") else "逆势强于大盘至少2个百分点，量能与流动性达标；日线趋势待核验")
        elif op_cov >= 90 and op_score >= 80 and regime not in ("系统性偏弱", "风险升温"):
            op_tier = "A重点机会"
        elif op_cov >= 80 and op_score >= 70 and regime not in ("系统性偏弱", "风险升温"):
            op_tier = "B机会观察"
        elif op_score >= 60:
            op_tier = "观察待核验"
        else:
            op_tier = "不入选"
        if trend in ("多头排列", "偏强震荡"):
            reasons.append("趋势结构偏强")
        if industry and sector_move is not None and sector_move > 0:
            reasons.append("行业样本表现为正")
        if amount is not None and amount >= 30_000_000:
            reasons.append("成交额达到基础流动性门槛")
        if op_cov < 80:
            reasons.append("关键数据覆盖不足，禁止升级为正式机会")
        if regime == "系统性偏弱":
            reasons.append("市场广度/中位数触发系统性偏弱")
        elif regime == "风险升温":
            reasons.append("市场广度/中位数出现风险升温")
        opportunity_scores.append(op_score)
        opportunity_coverage.append(op_cov)
        opportunity_tiers.append(op_tier)

        # Risk score: trend 25, price/volume 20, volatility/liquidity 15,
        # fundamental/event 25, market/industry spillover 15.
        risk = 0
        risk_available = 0
        if trend and trend not in ("日线数据未取得", "待接入复权日线后验证", "北交所复权日线待单独验证"):
            risk_available += 25
            risk += 25 if trend == "空头排列" else 15 if trend == "偏弱震荡" else 0
        if change is not None:
            risk_available += 20
            risk += 20 if change <= -5 else 14 if change <= -3 else 8 if change <= -2 else 0
            if latest is not None and opening is not None and opening > 0 and (latest / opening - 1) * 100 <= -2.5 and change < 0:
                risk += 6
        if amplitude is not None and turnover is not None:
            risk_available += 15
            risk += 15 if amplitude >= 12 and change is not None and change < 0 else 10 if amplitude >= 9 and change is not None and change < -1 else 0
            if turnover >= 18 and change is not None and change < 0:
                risk += 3
        # Event/fundamental risk is not scored until reliable event/fundamental fields exist.
        if breadth is not None:
            risk_available += 15
            risk += 15 if regime == "系统性偏弱" else 8 if regime == "风险升温" else 0
        if change is not None and amount is not None and amount >= 100_000_000:
            if change <= -2.0:
                risk += 6
            if change <= -3.0:
                risk += 6
        if change is not None and ratio is not None and ratio >= 1.5 and change <= -1.5:
            risk += 8
        intraday_pullback = ((latest / opening) - 1) * 100 if latest is not None and opening is not None and opening > 0 else None
        if intraday_pullback is not None and intraday_pullback <= -1.5:
            risk += 6
        if intraday_pullback is not None and intraday_pullback <= -2.5:
            risk += 4
        risk = min(100, round(risk))
        risk_cov = round(risk_available, 1)
        early_risk = (
            (change is not None and change <= -2.0 and amount is not None and amount >= 100_000_000)
            or (intraday_pullback is not None and intraday_pullback <= -1.5 and change is not None and change < 0)
            or (regime in ("风险升温", "系统性偏弱") and change is not None and change <= -1.0)
        )
        if risk >= 65 or (change is not None and change <= -7):
            risk_tier = "高风险"
        elif risk >= 45 or (change is not None and change <= -4):
            risk_tier = "较高风险"
        elif early_risk or risk >= 30:
            risk_tier = "提前预警"
        elif risk >= 20:
            risk_tier = "风险观察"
        else:
            risk_tier = "无明确风险"
        # Push candidates are deliberately stricter than dashboard risk/opportunity labels.
        # They require leading evidence and explicitly avoid alerts caused only by an already-large move.
        industry_breadth = _num(row.get("行业上涨占比%"))
        ma20 = _num(row.get("前复权MA20"))
        above_ma20 = latest is not None and ma20 is not None and latest > ma20
        sector_confirmed = (
            bool(industry) and sector_n is not None and sector_n >= 5
            and sector_move is not None and industry_breadth is not None
        )
        early_op_reasons = []
        quiet_accumulation = (
            trend in ("多头排列", "偏强震荡") and above_ma20
            and change is not None and -0.3 <= change <= 1.2
            and ratio is not None and 0.6 <= ratio <= 0.95
            and turnover is not None and 1.0 <= turnover <= 8.0
            and amplitude is not None and amplitude <= 4.5
            and amount is not None and amount >= 50_000_000
            and relative_strength is not None and relative_strength >= 0
            and sector_confirmed and sector_move >= 0.4 and industry_breadth >= 60
        )
        volume_expansion = (
            trend in ("多头排列", "偏强震荡") and above_ma20
            and change is not None and 0.0 <= change <= 2.5
            and ratio is not None and 1.1 <= ratio <= 1.8
            and turnover is not None and 1.0 <= turnover <= 12.0
            and amplitude is not None and amplitude <= 6.0
            and amount is not None and amount >= 100_000_000
            and relative_strength is not None and relative_strength >= 0.3
            and sector_confirmed and sector_move >= 0.3 and industry_breadth >= 60
        )
        if quiet_accumulation:
            early_op_reasons.append("趋势保持偏强且价格在MA20上方")
            early_op_reasons.append("窄幅整理、量比低于1，符合缩量蓄势特征")
            early_op_reasons.append(f"行业平均涨幅{sector_move:.2f}%，行业上涨占比{industry_breadth:.0f}%")
        if volume_expansion:
            early_op_reasons.append("趋势保持偏强且价格在MA20上方")
            early_op_reasons.append(f"量比{ratio:.2f}、涨幅{change:.2f}%，属于温和放量而非急拉")
            early_op_reasons.append(f"行业平均涨幅{sector_move:.2f}%，行业上涨占比{industry_breadth:.0f}%")
        early_opportunity_flags.append(bool(quiet_accumulation or volume_expansion))
        early_opportunity_reasons.append("；".join(early_op_reasons))

        early_risk_reasons_list = []
        high_volume_stall = (
            change is not None and -0.8 <= change <= 0.8
            and ratio is not None and ratio >= 1.5
            and turnover is not None and 3.0 <= turnover <= 18.0
            and intraday_pullback is not None and intraday_pullback <= -1.0
            and amount is not None and amount >= 100_000_000
            and sector_confirmed and sector_move <= -0.4 and industry_breadth <= 40
        )
        trend_weakening = (
            trend in ("偏弱震荡", "空头排列")
            and change is not None and -1.5 <= change <= 0.5
            and ratio is not None and ratio >= 1.2
            and amount is not None and amount >= 50_000_000
            and sector_confirmed and sector_move <= -0.3 and industry_breadth <= 45
        )
        sector_spillover = (
            change is not None and -1.5 <= change <= 0.3
            and relative_strength is not None and relative_strength <= -0.5
            and amount is not None and amount >= 100_000_000
            and sector_confirmed and sector_move <= -0.8 and industry_breadth <= 30
        )
        if high_volume_stall:
            early_risk_reasons_list.append("价格尚未大幅下跌，但盘中回落且量能放大")
            early_risk_reasons_list.append(f"行业平均涨幅{sector_move:.2f}%，行业上涨占比仅{industry_breadth:.0f}%")
        if trend_weakening:
            early_risk_reasons_list.append(f"日线趋势为{trend}，量能放大且行业同步转弱")
        if sector_spillover:
            early_risk_reasons_list.append(f"个股相对大盘偏弱，行业平均涨幅{sector_move:.2f}%，上涨占比{industry_breadth:.0f}%")
        early_risk_flags.append(bool(high_volume_stall or trend_weakening or sector_spillover))
        early_risk_reasons.append("；".join(early_risk_reasons_list))

        risk_scores.append(risk)
        risk_coverage.append(risk_cov)
        risk_tiers.append(risk_tier)
        explanations.append("；".join(reasons) if reasons else "未达到机会条件；风险按可用数据评分")

    df["市场环境"] = regime
    df["市场上涨家数占比%"] = round(breadth * 100, 2) if breadth is not None else ""
    df["市场涨跌幅中位数%"] = round(median_change, 2) if median_change is not None else ""
    df["相对大盘强度百分点"] = relative_strengths
    df["市场风险提示"] = (
        "系统性风险：上涨家数占比低于30%或涨跌幅中位数不高于-2%"
        if regime == "系统性偏弱" else
        "风险升温：上涨家数占比低于42%或涨跌幅中位数不高于-0.8%"
        if regime == "风险升温" else "未触发市场级风险阈值"
    )
    df["平衡机会分"] = opportunity_scores
    df["机会数据覆盖率%"] = opportunity_coverage
    df["机会等级"] = opportunity_tiers
    df["平衡风险分"] = risk_scores
    df["风险数据覆盖率%"] = risk_coverage
    df["平衡风险等级"] = risk_tiers
    df["平衡评分依据"] = explanations
    df["提前机会信号"] = early_opportunity_flags
    df["提前机会依据"] = early_opportunity_reasons
    df["提前风险信号"] = early_risk_flags
    df["提前风险依据"] = early_risk_reasons

    # The balanced model becomes the displayed production classification.
    # Old labels are retained in 旧规则信号 for audit and comparison.
    df["信号"] = "普通观察"
    df["信号依据"] = df["平衡评分依据"]
    df.loc[df["机会等级"].isin(["A重点机会", "B机会观察", "逆势强势观察", "逆势强势候选"]), "信号"] = "机会关注"
    df.loc[df["平衡风险等级"].isin(["高风险", "较高风险", "提前预警"]), "信号"] = "风险关注"
    df.loc[df["信号"].eq("风险关注"), "信号依据"] = "提前/确认风险识别：风险分 " + df["平衡风险分"].astype(str) + "分；" + df["平衡风险等级"] + "；" + df["市场风险提示"]
    df["风险等级"] = df["平衡风险等级"]
    df["规则强度分"] = df["平衡风险分"]
    return df
