from pathlib import Path
from html import escape
import pandas as pd

DATA = Path("data/latest.csv")
OUT = Path("docs/index.html")

def main():
    if not DATA.exists():
        raise SystemExit("data/latest.csv 不存在，无法生成看板")
    df = pd.read_csv(DATA).fillna("")
    counts = df.get("信号", pd.Series(dtype=str)).value_counts().to_dict()
    cols = [c for c in ["市场板块","代码","名称","最新价","涨跌幅%","成交额","量比","换手率%","振幅%","市场环境","市场上涨家数占比%","市场涨跌幅中位数%","市场风险提示","相对大盘强度百分点","平衡机会分","机会数据覆盖率%","机会等级","平衡风险分","风险数据覆盖率%","平衡风险等级","旧规则信号","风险等级","规则强度分","风险触发项数","趋势判断","前复权MA5","前复权MA10","前复权MA20","前复权MA60","所属行业","行业样本数","行业样本平均涨跌幅%","日成交量/近5日均量","量能确认","统计置信度","信号依据","信号"] if c in df.columns]
    def table(frame):
        if frame.empty:
            return "<p class='empty'>暂无符合条件的记录</p>"
        headers = "".join(f"<th>{escape(str(c))}</th>" for c in cols)
        rows = []
        for _, row in frame[cols].head(300).iterrows():
            cells = "".join(f"<td>{escape(str(row[c]))}</td>" for c in cols)
            rows.append(f"<tr>{cells}</tr>")
        return f"<div class='table-wrap'><table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    opportunity = df[df.get("信号", "") == "机会关注"]
    risk = df[df.get("信号", "") == "风险关注"]
    watch = df[df.get("信号", "") == "普通观察"]
    scanned = len(df)
    changes = pd.to_numeric(df.get("涨跌幅%", pd.Series(dtype=float)), errors="coerce")
    advances = int((changes > 0).sum())
    declines = int((changes < 0).sum())
    unchanged = max(0, scanned - advances - declines)
    median_change = changes.median() if scanned else float("nan")
    source = str(df["数据来源"].iloc[0]) if scanned and "数据来源" in df else "未知"
    stamp = str(df["扫描时间(UTC)"].iloc[0]) if scanned and "扫描时间(UTC)" in df else "未知"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股智能预警看板</title><style>
:root{{color-scheme:light dark}}body{{font:15px system-ui,-apple-system,sans-serif;margin:0;padding:18px;background:Canvas;color:CanvasText}}
main{{max-width:1200px;margin:auto}}h1{{font-size:24px}}.sub{{color:GrayText}}.cards{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:18px 0}}
.card{{background:color-mix(in srgb,CanvasText 7%,Canvas);border-radius:12px;padding:14px}}.num{{font-size:26px;font-weight:700}}
nav{{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0}}button{{padding:10px 14px;border:1px solid GrayText;border-radius:9px;background:transparent;color:inherit}}
section{{display:none}}section.active{{display:block}}.table-wrap{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:9px;border-bottom:1px solid GrayText;text-align:left;white-space:nowrap}}th{{position:sticky;top:0;background:Canvas}}
.warning{{padding:12px;border:1px solid #b7791f;border-radius:10px;margin:14px 0}}.empty{{color:GrayText}}@media(max-width:650px){{.cards{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
</style><main><h1>📈 A股智能预警看板</h1><p class="sub">免费测试版｜非交易所直连行情｜不自动下单</p>
<div class="cards"><div class="card">扫描股票<div class="num">{scanned:,}</div></div><div class="card">机会关注<div class="num">{len(opportunity):,}</div></div><div class="card">风险关注<div class="num">{len(risk):,}</div></div><div class="card">普通观察<div class="num">{len(watch):,}</div></div></div>
<p class="sub">数据来源：{escape(source)}<br>扫描时间（UTC）：{escape(stamp)}</p><div class="cards"><div class="card">上涨<div class="num">{advances:,}</div></div><div class="card">下跌<div class="num">{declines:,}</div></div><div class="card">平盘/缺失<div class="num">{unchanged:,}</div></div><div class="card">涨跌幅中位数<div class="num">{median_change:.2f}%</div></div></div>
<div class="warning">风险预警升级为提前预警：结合全市场上涨家数占比、涨跌幅中位数、个股跌幅、量比及日内相对开盘回撤，尽量在深跌前识别风险；市场风险升温/系统性偏弱会单独推送。逆势强势股独立筛选，避免大盘下跌时漏掉相对强势机会。旧规则信号保留作审计对照。机会评分100分：市场环境15、行业15、趋势20、量能流动性15、价格结构15、基本面事件10、风险收益比10。基本面事件与风险收益比尚未完整接入，缺失数据不加分；A档要求覆盖率≥90%，B档≥80%。所有分数均为规则研究分，不是胜率、收益预测或买卖建议。</div>
<nav><button onclick="show('risk')">⚠️ 风险关注</button><button onclick="show('op')">⭐ 机会关注</button><button onclick="show('watch')">👀 普通观察</button><button onclick="show('all')">🌐 全部扫描</button></nav>
<section id="risk" class="active"><h2>风险关注</h2>{table(risk)}</section><section id="op"><h2>机会关注</h2>{table(opportunity)}</section><section id="watch"><h2>普通观察</h2>{table(watch)}</section><section id="all"><h2>全量结果（最多展示300条）</h2>{table(df)}</section>
<p class="sub">自动生成页面；如数据未更新，请查看 GitHub Actions 最近一次扫描状态。</p></main>
<script>function show(id){{document.querySelectorAll('section').forEach(x=>x.classList.toggle('active',x.id===id));}}</script></html>"""
    OUT.write_text(html, encoding="utf-8")
    print(f"Dashboard generated: {OUT}; rows={scanned}")

if __name__ == "__main__":
    main()
