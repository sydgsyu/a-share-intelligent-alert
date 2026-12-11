import os
from datetime import datetime,timedelta,timezone
from pathlib import Path
import pandas as pd
import requests

CN=timezone(timedelta(hours=8))
URL="https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
HEAD={"User-Agent":"Mozilla/5.0","Referer":"https://vip.stock.finance.sina.com.cn/mkt/"}

def main():
    now=datetime.now(CN)
    if now.hour!=9 or not 23<=now.minute<=29:
        print(f"非竞价窗口 {now:%H:%M}，跳过"); return
    rows=[]
    for page in range(1,101):
        r=requests.get(URL,params={"page":page,"num":100,"sort":"symbol","asc":1,"node":"hs_a","symbol":"","_s_r_a":"page"},headers=HEAD,timeout=20); r.raise_for_status()
        batch=r.json()
        if not isinstance(batch,list): raise RuntimeError("新浪竞价数据格式异常")
        rows.extend(batch)
        if len(batch)<100: break
    df=pd.DataFrame(rows)
    needed={"code","name","open","settlement"}
    if df.empty or not needed.issubset(df.columns): raise RuntimeError("缺少竞价开盘价或昨收字段")
    df=df.rename(columns={"code":"代码","name":"名称","open":"竞价价","settlement":"昨收"})
    df["竞价价"]=pd.to_numeric(df["竞价价"],errors="coerce"); df["昨收"]=pd.to_numeric(df["昨收"],errors="coerce")
    df=df[df["代码"].astype(str).str.match(r"^(000|001|002|003|300|301|600|601|603|605|688|689)")].copy()
    valid=df["竞价价"].notna() & df["昨收"].notna() & (df["昨收"]>0) & (df["竞价价"]>0)
    df=df[valid].copy()
    if len(df)<800: raise RuntimeError(f"有效竞价价格覆盖不足：{len(df)}只；拒绝把缺失数据当成无异动")
    df["竞价涨跌幅%"]=(df["竞价价"]/df["昨收"]-1)*100
    hi=df[df["竞价涨跌幅%"]>=3].sort_values("竞价涨跌幅%",ascending=False).head(12)
    lo=df[df["竞价涨跌幅%"]<=-3].sort_values("竞价涨跌幅%").head(12)
    lines=[f"北京时间：{now:%Y-%m-%d %H:%M}",f"有效竞价样本：{len(df)}只","提示：按竞价价格相对昨收筛选；不是开盘后确认信号，且本数据源未验证竞价量能。"]
    if not hi.empty:
        lines.append("【高开机会线索】")
        lines += [f"{row['代码']} {row['名称']}｜+{row['竞价涨跌幅%']:.2f}%" for _,row in hi.iterrows()]
    if not lo.empty:
        lines.append("【低开风险提示】")
        lines += [f"{row['代码']} {row['名称']}｜{row['竞价涨跌幅%']:.2f}%" for _,row in lo.iterrows()]
    if hi.empty and lo.empty: lines.append("未发现超过±3%的竞价异动。")
    body="\n".join(lines); Path("docs").mkdir(exist_ok=True); Path("docs/auction_latest.md").write_text("# A股09:25集合竞价提示\n\n"+body,encoding="utf-8")
    topic=os.getenv("NTFY_TOPIC","").strip()
    if topic:
        server=(os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
        r=requests.post(f"{server}/{topic}",data=body.encode(),headers={"Title":"A股09:25集合竞价机会与风险","Priority":"high","Tags":"chart_with_upwards_trend,warning"},timeout=20); r.raise_for_status()
        print(f"竞价提示已推送；高开{len(hi)}只、低开{len(lo)}只")
    else: print("NTFY_TOPIC 未配置，仅生成看板报告")
if __name__=="__main__": main()
