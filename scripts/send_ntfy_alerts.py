import json
import os
from pathlib import Path
import requests
import pandas as pd

DATA = Path("data/latest.csv")
STATE = Path("data/ntfy_sent.json")

def main():
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC 未配置；跳过手机推送（不会影响扫描）")
        return
    if not DATA.exists():
        raise SystemExit("扫描结果不存在")
    df = pd.read_csv(DATA).fillna("")
    sent = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    alerts = df[df["信号"].isin(["机会关注", "风险关注"])]
    new_alerts = []
    for _, row in alerts.iterrows():
        key = "|".join([str(row.get("代码", "")), str(row.get("信号", "")), str(row.get("信号依据", ""))])
        if key not in sent:
            new_alerts.append(row)
            sent[key] = True
    if not new_alerts:
        print("没有新的机会/风险信号，不发送重复通知")
    else:
        server = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
        if not server.startswith(("https://", "http://")):
            raise SystemExit("NTFY_SERVER 必须是完整的 http(s) 地址")
        title = "A股预警：新增机会/风险信号"
        lines = []
        for row in new_alerts[:20]:
            lines.append(f"{row.get('信号')}｜{row.get('代码')} {row.get('名称')}｜涨跌幅 {row.get('涨跌幅%')}%｜{row.get('信号依据')}")
        body = "\n".join(lines)
        response = requests.post(
            f"{server}/{topic}",
            data=body.encode("utf-8"),
            headers={"Title": title.encode("utf-8"), "Priority": "high"},
            timeout=20,
        )
        response.raise_for_status()
        print(f"ntfy sent: {min(len(new_alerts), 20)} alerts")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
