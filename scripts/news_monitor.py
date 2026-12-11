import hashlib, json, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import requests

CN=timezone(timedelta(hours=8))
STATE=Path("data/news_seen.json")
OUT=Path("docs/news_latest.md")
POS=("政策支持","中标","重大合同","业绩预增","回购","增持","产品涨价","获批","订单增长")
NEG=("立案调查","监管处罚","退市","重大亏损","业绩预亏","减持","停产","事故","债务违约","爆雷","重大诉讼","处罚")
HIGH=("国务院","证监会","央行","金融监管总局","交易所","降准","降息","关税","制裁","战争","地震","爆炸","立案调查","退市","债务违约")

def fetch():
    import akshare as ak
    df=ak.stock_info_global_cls()
    if df is None or df.empty: raise RuntimeError("财联社公开电报接口无数据")
    items=[]
    for _,row in df.iterrows():
        d={str(k):str(v).strip() for k,v in row.items() if pd.notna(v)}
        title=next((v for k,v in d.items() if any(w in k for w in ("标题","title"))),"")
        content=next((v for k,v in d.items() if any(w in k for w in ("内容","content","摘要"))),"")
        stamp=next((v for k,v in d.items() if any(w in k for w in ("时间","日期","time"))),"")
        link=next((v for k,v in d.items() if "链接" in k or "url" in k.lower()),"")
        if not title:
            vals=[v for v in d.values() if v and not v.startswith("http")]
            title=vals[0] if vals else ""
            content=" ".join(vals[1:])
        if title: items.append({"时间":stamp,"标题":title[:300],"内容":content[:1000],"链接":link})
    if not items: raise RuntimeError("新闻接口字段无法解析")
    return items[:250]

def push(topic,server,title,body):
    if not topic: print("未配置NTFY_TOPIC，消息仅写入运行日志/看板"); return False
    r=requests.post(f"{server}/{topic}",data=body.encode(),headers={"Title":title.encode(),"Priority":"high","Tags":"newspaper,warning"},timeout=20)
    r.raise_for_status(); return True

def main():
    now=datetime.now(CN); items=fetch()
    for x in items:
        t=x["标题"]+" "+x["内容"]
        neg=[k for k in NEG if k in t]; pos=[k for k in POS if k in t]; high=[k for k in HIGH if k in t]
        x["类别"]="风险" if neg else ("机会线索" if pos else ("重大消息待研判" if high else "普通资讯"))
        x["触发词"]="、".join((neg or pos or high)[:4])
    STATE.parent.mkdir(parents=True,exist_ok=True)
    state=json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    cutoff=(now-timedelta(days=3)).strftime("%Y-%m-%d")
    state={k:v for k,v in state.items() if str(v)>=cutoff}
    topic=os.getenv("NTFY_TOPIC","").strip(); server=(os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
    prekey="premarket:"+now.strftime("%Y-%m-%d")
    premarket=((now.hour==8 and now.minute>=50) or (now.hour==9 and now.minute<=7)) and state.get(prekey)!="sent"
    if premarket:
        risks=sum(x["类别"]=="风险" for x in items); opps=sum(x["类别"]=="机会线索" for x in items)
        highn=sum(x["类别"]=="重大消息待研判" for x in items)
        stance="消息偏谨慎：风险线索多于机会线索" if risks>opps else ("消息偏积极：机会线索多于风险线索" if opps>risks else "消息面暂时均衡：等待开盘验证")
        selected=[x for x in items if x["类别"]!="普通资讯"][:25]
        lines=[f"# A股盘前分析与预测｜{now:%Y-%m-%d %H:%M}（北京时间）","",f"## 消息面温度：{stance}",f"- 风险线索：{risks}条；机会线索：{opps}条；重大待研判：{highn}条。","- 该判断仅统计当前公开电报关键词命中，不等于市场涨跌概率。","- 开盘观察：关注沪深主要指数开盘方向、上涨/下跌家数、成交额变化及领涨行业持续性。","- 若指数走弱且下跌家数扩散，优先防守；若量价配合且行业扩散，再观察机会。","- 未经核实传闻不纳入机会判断，重大公司消息需核对交易所公告。","","## 重点消息"]
        for x in selected: lines.append(f"- **{x['类别']}**｜{x['时间']}｜{x['标题']}｜{x['链接']}")
        if not selected: lines.append("- 暂无命中关键词的高相关消息；不代表没有重要消息。")
        OUT.parent.mkdir(parents=True,exist_ok=True); OUT.write_text("\n".join(lines),encoding="utf-8")
        push(topic,server,f"A股09:00盘前分析｜{now:%m-%d}","\n".join(lines))
        state[prekey]="sent"
    alerts=[]
    for x in items:
        if x["类别"]=="普通资讯" or not x["触发词"]: continue
        key=hashlib.sha256((x["时间"]+"|"+x["标题"]+"|"+x["内容"][:100]).encode()).hexdigest()
        if key not in state: alerts.append(x); state[key]=now.strftime("%Y-%m-%d")
    alerts=alerts[:10]
    if alerts:
        body="\n\n".join(f"{x['类别']}｜{x['时间']}\n{x['标题']}\n{x['内容'][:350]}\n原文：{x['链接']}" for x in alerts)
        if push(topic,server,f"A股盘中突发消息｜{len(alerts)}条",body): print(f"盘中突发消息推送成功：{len(alerts)}条")
    else: print("本轮没有新增关键词命中消息")
    STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"新闻扫描完成：{len(items)}条；盘前窗口={premarket}")
if __name__=="__main__": main()
