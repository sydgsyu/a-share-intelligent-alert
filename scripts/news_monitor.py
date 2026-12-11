import json, os, re, hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import requests

CN=timezone(timedelta(hours=8))
STATE=Path("data/news_seen.json")
OUT=Path("docs/news_latest.md")
POS=("政策支持","中标","重大合同","业绩预增","回购","增持","产品涨价","获批")
NEG=("立案调查","监管处罚","退市","重大亏损","业绩预亏","减持","停产","事故","债务违约","爆雷","重大诉讼")
HIGH=("国务院","证监会","央行","金融监管总局","交易所","降准","降息","关税","制裁","战争","地震","爆炸","立案调查","退市","债务违约")

def fetch():
    import akshare as ak
    df=ak.stock_info_global_cls()
    if df is None or df.empty: raise RuntimeError("财联社公开电报接口无数据")
    items=[]
    for _,r in df.iterrows():
        vals=[str(v).strip() for v in r.tolist() if pd.notna(v) and str(v).strip()]
        if not vals: continue
        items.append({"标题":vals[0][:300],"内容":" ".join(vals[1:])[:1000]})
    return items[:250]

def main():
    now=datetime.now(CN)
    items=fetch()
    if not items: raise RuntimeError("新闻解析为空，拒绝生成空报告")
    for x in items:
        t=x["标题"]+" "+x["内容"]
        neg=[k for k in NEG if k in t]; pos=[k for k in POS if k in t]; high=[k for k in HIGH if k in t]
        x["类别"]="风险" if neg else ("机会线索" if pos else ("重大消息待研判" if high else "普通资讯"))
        x["触发词"]="、".join((neg or pos or high)[:4])
    state=json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    cutoff=(now-timedelta(days=3)).strftime("%Y-%m-%d")
    state={k:v for k,v in state.items() if str(v)>=cutoff}
    topic=os.getenv("NTFY_TOPIC","").strip()
    server=(os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
    premarket=now.hour==9 and now.minute<=7 and state.get("premarket:"+now.strftime("%Y-%m-%d")) != "sent"
    if premarket:
        selected=[x for x in items if x["类别"]!="普通资讯"][:25]
        lines=[f"# A股盘前消息简报｜{now:%Y-%m-%d %H:%M}（北京时间）","","## 盘前分析与预测框架","- 综合隔夜宏观、监管政策、行业催化与公司消息，形成方向性情景判断。","- 消息线索需核验公告原文；未证实传闻不作为机会依据。","- 盘前预测是情景推演，不代表确定涨跌。","","## 重点消息"]
        for x in selected: lines.append(f"- **{x['类别']}**｜{x['标题']}｜触发词：{x['触发词']}")
        if not selected: lines.append("- 当前接口未检出关键词命中消息；不代表没有重要消息。")
        OUT.parent.mkdir(parents=True,exist_ok=True); OUT.write_text("\n".join(lines),encoding="utf-8")
        body="\n".join(lines)
        if topic:
            r=requests.post(f"{server}/{topic}",data=body.encode(),headers={"Title":f"A股09:00盘前分析｜{now:%m-%d}","Priority":"high","Tags":"newspaper"},timeout=20); r.raise_for_status()
    alerts=[]
    for x in items:
        if x["类别"]=="普通资讯" or not x["触发词"]: continue
        key=hashlib.sha256((x["标题"]+"|"+x["内容"][:100]).encode("utf-8")).hexdigest()
        if key not in state: alerts.append(x); state[key]=now.strftime("%Y-%m-%d")
    alerts=alerts[:10]
    if alerts and topic:
        body="\n\n".join(f"{x['类别']}｜{x['标题']}\n{x['内容'][:400]}" for x in alerts)
        r=requests.post(f"{server}/{topic}",data=body.encode(),headers={"Title":f"A股盘中突发消息｜{len(alerts)}条","Priority":"high","Tags":"newspaper,warning"},timeout=20); r.raise_for_status()
        print(f"盘中突发消息推送成功：{len(alerts)}条")
    else: print("本轮没有新增消息推送")
    STATE.parent.mkdir(parents=True,exist_ok=True); STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"新闻扫描完成：{len(items)}条；盘前窗口={premarket}")
if __name__=="__main__": main()
