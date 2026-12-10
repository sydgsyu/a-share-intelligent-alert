import streamlit as st
import pandas as pd
from pathlib import Path
from scanner import fetch_market, classify

st.set_page_config(page_title="A股智能预警看板", page_icon="📈", layout="wide")
st.title("📈 A股智能预警看板")
st.caption("免费测试版｜沪深A股公开行情初筛｜不自动下单｜不构成投资建议")


@st.cache_data(ttl=60)
def load_saved():
    path = Path("data/latest.csv")
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


if st.button("🔄 立即扫描沪深A股", type="primary"):
    with st.spinner("正在获取公开行情并进行数据完整性检查…"):
        try:
            st.session_state["scan_df"] = classify(fetch_market())
            st.success("扫描完成；请留意数据来源和扫描时间")
        except Exception as exc:
            st.error(f"扫描失败，本次不会覆盖已保存结果：{exc}")

df = st.session_state.get("scan_df")
if df is None or df.empty:
    df = load_saved()
if df.empty:
    st.info("暂无已保存结果。点击上方按钮开始一次免费扫描。")
    st.stop()

op = df[df["信号"] == "机会关注"]
risk = df[df["信号"] == "风险关注"]
watch = df[df["信号"] == "普通观察"]
m1, m2, m3, m4 = st.columns(4)
m1.metric("扫描股票", f"{len(df):,}")
m2.metric("机会关注", f"{len(op):,}")
m3.metric("风险关注", f"{len(risk):,}")
m4.metric("普通观察", f"{len(watch):,}")

meta = []
if "数据来源" in df.columns:
    meta.append(f"数据来源：{df['数据来源'].dropna().iloc[0]}")
if "扫描时间(UTC)" in df.columns:
    meta.append(f"扫描时间（UTC）：{df['扫描时间(UTC)'].dropna().iloc[0]}")
if meta:
    st.caption("｜".join(meta))

columns = [c for c in [
    "代码", "名称", "最新价", "涨跌幅%", "成交额", "量比",
    "换手率%", "振幅%", "信号依据", "信号"
] if c in df.columns]
t1, t2, t3, t4 = st.tabs(["⭐ 机会关注", "⚠️ 风险关注", "👀 普通观察", "🌐 扫描结果"])
with t1:
    st.dataframe(op[columns], use_container_width=True, hide_index=True)
with t2:
    st.dataframe(risk[columns], use_container_width=True, hide_index=True)
with t3:
    st.dataframe(watch[columns], use_container_width=True, hide_index=True)
with t4:
    st.dataframe(df[columns], use_container_width=True, hide_index=True)

st.download_button(
    "下载扫描结果 CSV",
    df.to_csv(index=False).encode("utf-8-sig"),
    "a_share_scan.csv",
    "text/csv",
)
st.warning(
    "当前全市场扫描使用东方财富公开行情接口及其备用域名；腾讯、新浪、同花顺目前仅完成单点连通性探测，"
    "尚未验证为可替代的全市场数据源。沪深A股样本不代表覆盖北交所。公开行情可能延迟、限流或变更；"
    "机会/风险均为规则初筛，尚未完成历史回测、样本外验证及准确率评估，不可直接作为买卖依据。"
)
