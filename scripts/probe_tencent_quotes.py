import re
import time
import requests

SINA_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
TENCENT_URL = "https://qt.gtimg.cn/q="
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://gu.qq.com/",
}

def get_sina_codes():
    codes = []
    for page in range(1, 101):
        params = {
            "page": page, "num": 100, "sort": "symbol", "asc": 1,
            "node": "hs_a", "symbol": "", "_s_r_a": "page",
        }
        response = requests.get(SINA_URL, params=params, headers=HEADERS, timeout=25)
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list):
            raise RuntimeError("Sina returned a non-list payload")
        codes.extend(str(row.get("code", "")) for row in rows if row.get("code"))
        if len(rows) < 100:
            break
        time.sleep(0.3)
    else:
        raise RuntimeError("Sina pagination hit the safety limit")
    # Same Shanghai/Shenzhen A-share universe currently used by scanner.py.
    codes = sorted(set(c for c in codes if re.match(r"^(000|001|002|003|300|301|600|601|603|605|688|689)", c)))
    if len(codes) < 800:
        raise RuntimeError(f"Sina universe unexpectedly small: {len(codes)}")
    return codes

def to_tencent(code):
    return ("sh" if code.startswith(("600", "601", "603", "605", "688", "689")) else "sz") + code

def main():
    codes = get_sina_codes()
    ok = 0
    bad = []
    # Tencent quote endpoint supports comma-separated symbols; use conservative batches.
    for start in range(0, len(codes), 80):
        batch = codes[start:start + 80]
        symbols = ",".join(to_tencent(c) for c in batch)
        response = requests.get(TENCENT_URL + symbols, headers=HEADERS, timeout=25)
        response.raise_for_status()
        body = response.text
        returned = {}
        for market, symbol, payload in re.findall(r'v_(sh|sz)(\d{6})="([^"]*)"', body):
            fields = payload.split("~")
            if len(fields) > 6 and fields[2].isdigit() and fields[3] not in ("", "0", "0.00"):
                returned[fields[2]] = fields
        ok += sum(1 for c in batch if c in returned)
        if len(returned) < max(1, int(len(batch) * 0.5)):
            bad.append(f"batch {start // 80 + 1}: {len(returned)}/{len(batch)}")
        time.sleep(0.25)
    ratio = ok / len(codes)
    print(f"Sina universe: {len(codes)} symbols")
    print(f"Tencent valid quotes: {ok}/{len(codes)} ({ratio:.1%})")
    if bad:
        print("Low-return batches: " + "; ".join(bad[:10]))
    if ratio < 0.90:
        raise RuntimeError("Tencent quote coverage below 90%; do not promote to primary source")
    print("PASS: Tencent batch quotes meet 90% coverage threshold for the tested Sina universe.")
    print("NOTE: This validates price/volume quote retrieval only; it does NOT validate volume ratio or Beijing Stock Exchange coverage.")

if __name__ == "__main__":
    main()
