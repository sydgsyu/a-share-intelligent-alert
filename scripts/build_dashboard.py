from pathlib import Path
from html import escape
import pandas as pd

DATA = Path("data/latest.csv")
OUT = Path("docs/index.html")


def as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "y")


def main():
    if not DATA.exists():
        raise SystemExit("data/latest.csv 不存在，无法生成看板")
    df = pd.read_csv(DATA).fillna("")

    opportunity = df[df.get("提前机会信号", pd.Series(False, index=df.index)).apply(as_bool)].copy()
    risk = df[df.get("提前风险信号", pd.Series(False, index=df.index)).apply(as_bool)].copy()
    early_codes = set(opportunity.get("代码", pd.Series(dtype=str)).astype(str)) | set(
        risk.get("代码", pd.Series(dtype=str)).astype(str)
    )
    watch = df[~df["代码"].astype(str).isin(early_codes)].copy()

    columns = [
        "市场板块", "代码", "名称", "最新价", "涨跌幅%", "量比", "换手率%", "成交额",
        "趋势判断", "前复权MA5", "前复权MA20", "所属行业",
        "行业样本平均涨跌幅%", "行业上涨占比%", "相对大盘强度百分点",
        "提前机会依据", "提前风险依据"
    ]
    cols = [c for c in columns if c in df.columns]

    def table(frame):
        if frame.empty:
            return "<p class='empty'>暂无满足提前预警条件的记录；普通观察不会推送手机。</p>"
        headers = "".join(f"<th>{escape(str(c))}</th>" for c in cols)
        rows = []
        for _, row in frame[cols].head(300).iterrows():
            cells = "".join(f"<td>{escape(str(row[c]))}</td>" for c in cols)
            rows.append(f"<tr>{cells}</tr>")
        return f"<div class='table-wrap'><table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"

    changes = pd.to_numeric(df.get("涨跌幅%", pd.Series(dtype=float)), errors="coerce")
    advances = int((changes > 0).sum())
    declines = int((changes < 0).sum())
    unchanged = max(0, len(df) - advances - declines)
    median_change = changes.median() if len(df) else float("nan")
    source = str(df["数据来源"].iloc[0]) if len(df) and "数据来源" in df else "未知"
    stamp = str(df["扫描时间(北京时间)"].iloc[0]) if len(df) and "扫描时间(UTC)" in df else "未知"
    market_state = str(df["市场环境"].iloc[0]) if len(df) and "市场环境" in df else "待计算"

    OUT.parent.mkdir(parents=True, exist_ok=True)
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股智能研究与提前预警看板</title><style>
:root{{color-scheme:light dark}}body{{font:15px system-ui,-apple-system,sans-serif;margin:0;padding:18px;background:Canvas;color:CanvasText}}
main{{max-width:1400px;margin:auto}}h1{{font-size:24px}}.sub{{color:GrayText;line-height:1.65}}
.cards{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:18px 0}}
.card{{background:color-mix(in srgb,CanvasText 7%,Canvas);border-radius:12px;padding:14px}}.num{{font-size:26px;font-weight:700}}
nav{{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0}}button{{padding:10px 14px;border:1px solid GrayText;border-radius:9px;background:transparent;color:inherit}}
section{{display:none}}section.active{{display:block}}.table-wrap{{overflow:auto;max-height:72vh}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:9px;border-bottom:1px solid GrayText;text-align:left;white-space:nowrap}}th{{position:sticky;top:0;background:Canvas}}
.empty{{color:GrayText;padding:12px}}.notice{{padding:12px;border:1px solid GrayText;border-radius:10px;margin:14px 0}}
@media(max-width:650px){{.cards{{grid-template-columns:repeat(2,minmax(0,1fr))}}body{{padding:10px}}}}
</style><main><h1>A股智能研究与提前预警看板</h1>
<p class="sub">免费公开数据测试｜不自动下单｜只把有明确先行依据的机会与风险推送手机</p>
<div class="cards"><div class="card">全市场扫描<div class="num">{len(df):,}</div></div><div class="card">提前机会<div class="num">{len(opportunity):,}</div></div><div class="card">提前风险<div class="num">{len(risk):,}</div></div><div class="card">普通观察<div class="num">{len(watch):,}</div></div></div>
<p class="sub">市场环境：{escape(market_state)}<br>数据来源：{escape(source)}<br>扫描时间（北京时间）：{escape(stamp)}</p>
<div class="cards"><div class="card">上涨<div class="num">{advances:,}</div></div><div class="card">下跌<div class="num">{declines:,}</div></div><div class="card">平盘/缺失<div class="num">{unchanged:,}</div></div><div class="card">涨跌幅中位数<div class="num">{median_change:.2f}%</div></div></div>
<div class="notice">预警原则：提前机会须有趋势、量能和行业共振依据；提前风险须有量价走弱或行业扩散依据。单纯已经大涨、大跌、评分或等级不会成为手机预警。未达到条件的股票留在普通观察区。</div>
<nav><button onclick="show('risk')">提前风险</button><button onclick="show('op')">提前机会</button><button onclick="show('watch')">普通观察</button><button onclick="show('all')">全市场扫描</button></nav>
<section id="risk" class="active"><h2>提前风险</h2>{table(risk)}</section>
<section id="op"><h2>提前机会</h2>{table(opportunity)}</section>
<section id="watch"><h2>普通观察（不推送）</h2>{table(watch)}</section>
<section id="all"><h2>全市场扫描（最多展示300条）</h2>{table(df)}</section>
<p class="sub">页面由 GitHub Actions 自动生成。公开行情可能延迟或中断；请以每次扫描的时间戳和数据覆盖率判断新鲜度。</p></main>
<script>function show(id){{document.querySelectorAll('section').forEach(x=>x.classList.toggle('active',x.id===id));}}</script></html>"""
    OUT.write_text(html, encoding="utf-8")
    print(
        f"Dashboard generated: rows={len(df)}; early_opportunity={len(opportunity)}; "
        f"early_risk={len(risk)}; ordinary_watch={len(watch)}"
    )


if __name__ == "__main__":
    main()
