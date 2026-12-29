"""매일 아침 시세를 텔레그램으로 보내고 history.json에 기록합니다.

환경 변수
  TELEGRAM_BOT_TOKEN  텔레그램 봇 토큰 (BotFather가 발급)
  TELEGRAM_CHAT_ID    메시지를 받을 내 chat id
  DASHBOARD_URL       (선택) 메시지 끝에 붙일 대시보드 주소

로컬 확인:  python notify.py --dry-run   (보내지도 저장하지도 않고 출력만)
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OZ_G = 31.1034768   # 1 트로이온스 (g)
DON_G = 3.75        # 1돈 (g)
KST = datetime.timezone(datetime.timedelta(hours=9))
HIST = Path(__file__).with_name("history.json")
KEEP_DAYS = 400

ITEMS = [  # (키, 라벨, 소수점, 앞기호, 뒷단위)
    ("gold_usd_oz", "🥇 금 국제시세", 2, "$", "/oz"),
    ("gold_krw_don", "🥇 금 한돈", 0, "", "원"),
    ("btc_krw", "₿ 비트코인", 0, "", "원"),
    ("ndx", "📈 나스닥 100", 2, "", ""),
    ("usdt_krw", "💲 테더 USDT", 0, "", "원"),
    ("usd_krw", "🇺🇸 달러", 2, "", "원"),
    ("jpy_krw_100", "🇯🇵 일본 100엔", 2, "", "원"),
    ("php_krw", "🇵🇭 필리핀 페소", 2, "", "원"),
    ("vnd_krw_100", "🇻🇳 베트남 100동", 2, "", "원"),
]


def get_json(url, body=None):
    headers = {"User-Agent": "daily-rates/1.0", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def fetch():
    v, errors = {}, []
    try:
        rates = get_json("https://open.er-api.com/v6/latest/USD")["rates"]
        v["usd_krw"] = rates["KRW"]
        v["jpy_krw_100"] = rates["KRW"] / rates["JPY"] * 100
        v["php_krw"] = rates["KRW"] / rates["PHP"]
        v["vnd_krw_100"] = rates["KRW"] / rates["VND"] * 100
    except Exception as e:
        errors.append(f"환율: {e}")
    try:
        for t in get_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-USDT"):
            key = {"KRW-BTC": "btc_krw", "KRW-USDT": "usdt_krw"}.get(t["market"])
            if key:
                v[key] = t["trade_price"]
    except Exception as e:
        errors.append(f"업비트: {e}")
    try:  # 대시보드와 같은 값: 하이퍼리퀴드 XYZ100 기준가 (나스닥 100 선물 호가를 지수로 환산)
        meta, ctxs = get_json("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs", "dex": "xyz"})
        names = [a["name"] for a in meta["universe"]]
        v["ndx"] = float(ctxs[names.index("xyz:XYZ100")]["oraclePx"])
    except Exception as e:
        errors.append(f"나스닥 100: {e}")
    try:
        v["gold_usd_oz"] = get_json("https://api.gold-api.com/price/XAU")["price"]
        if "usd_krw" in v:
            v["gold_krw_don"] = v["gold_usd_oz"] / OZ_G * DON_G * v["usd_krw"]
    except Exception as e:
        errors.append(f"금시세: {e}")
    return v, errors


def load_history():
    try:
        h = json.loads(HIST.read_text(encoding="utf-8"))
        return h if isinstance(h, list) else []
    except (FileNotFoundError, ValueError):
        return []


def fmt(x, d):
    return f"{x:,.{d}f}"


def build_message(v, prev, errors, now):
    days = "월화수목금토일"
    lines = [f"☀️ <b>{now.month}월 {now.day}일 ({days[now.weekday()]}) 아침 시세</b>", ""]
    for key, label, d, pre, unit in ITEMS:
        if key not in v:
            lines.append(f"{label}  —")
            continue
        line = f"{label}  <b>{pre}{fmt(v[key], d)}{unit}</b>"
        if prev and prev.get(key):
            p = (v[key] / prev[key] - 1) * 100
            arrow = "▲" if p > 0.005 else "▼" if p < -0.005 else "–"
            line += f"  {arrow}{abs(p):.2f}%"
        lines.append(line)
        if key == "gold_krw_don":
            lines.append(f"      부가세 포함 {fmt(v[key] * 1.1, 0)}원")
        if key == "usdt_krw" and "usd_krw" in v:
            kp = (v[key] / v["usd_krw"] - 1) * 100
            lines.append(f"      김치프리미엄 {kp:+.2f}%")
    if prev:
        lines += ["", f"<i>변동률: {prev['date']} 아침 대비</i>"]
    if errors:
        lines += ["", "⚠️ 불러오지 못한 항목: " + ", ".join(e.split(":")[0] for e in errors)]
    url = os.environ.get("DASHBOARD_URL", "").strip()
    if url:
        lines += ["", f'📊 <a href="{url}">대시보드 열기</a>']
    return "\n".join(lines)


def find_chat_id(token):
    """TELEGRAM_CHAT_ID가 비어 있을 때: 봇에게 최근 보낸 메시지에서 chat id를 찾습니다."""
    res = get_json(f"https://api.telegram.org/bot{token}/getUpdates")
    for u in reversed(res.get("result", [])):
        msg = u.get("message") or u.get("edited_message") or {}
        if msg.get("chat", {}).get("id"):
            chat = str(msg["chat"]["id"])
            print(f"찾은 chat id: {chat}  (TELEGRAM_CHAT_ID 시크릿에 저장하세요)")
            return chat
    sys.exit("chat id를 찾지 못했습니다. 텔레그램에서 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요.")


def send_telegram(text):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or find_chat_id(token)
    data = urllib.parse.urlencode({
        "chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            me = "@" + get_json(f"https://api.telegram.org/bot{token}/getMe")["result"]["username"]
        except Exception:
            me = "(확인 불가)"
        sys.exit(f"텔레그램 전송 실패: 봇 {me}, chat id 끝자리 {chat[-3:]}, 응답 {e.code} {detail}")
    if not res.get("ok"):
        raise RuntimeError(res)


def main():
    dry = "--dry-run" in sys.argv
    now = datetime.datetime.now(KST)
    today = now.strftime("%Y-%m-%d")

    # 예약 실행(기본/백업)은 오늘 이미 보냈으면 건너뜁니다. 수동 실행은 항상 보냅니다.
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and any(
        h.get("date") == today for h in load_history()
    ):
        print(f"{today} 시세는 이미 보냈습니다. 건너뜁니다.")
        return

    v, errors = fetch()
    for e in errors:
        print("경고:", e, file=sys.stderr)
    if not v:
        sys.exit("모든 데이터 소스가 실패했습니다.")

    history = [h for h in load_history() if h.get("date") != today]
    prev = history[-1] if history else None
    text = build_message(v, prev, errors, now)
    print(text)
    if dry:
        return

    send_telegram(text)
    history.append({"date": today, **{k: round(x, 6) for k, x in v.items()}})
    HIST.write_text(json.dumps(history[-KEEP_DAYS:], ensure_ascii=False, indent=0), encoding="utf-8")


if __name__ == "__main__":
    main()
