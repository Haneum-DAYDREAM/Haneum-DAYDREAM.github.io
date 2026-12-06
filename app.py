"""한음이의 마이룸 — 방문자 수(TODAY/TOTAL) 프록시.

미니앱은 바깥 주소를 직접 부를 수 없으므로, 웹(haneum-daydream.github.io)과
같은 abacus 카운터를 이 백엔드가 대신 호출해 숫자만 돌려준다.
키 이름은 index.html의 COUNTER_NS / myroom-today-* / myroom-total 과 같아야 한다.
"""

from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, jsonify

app = Flask(__name__)

ABACUS_BASE = "https://abacus.jasoncameron.dev"
COUNTER_NS = "haneum-daydream.github.io"
TIMEOUT = 4          # 요청 하나가 10초를 넘지 않게 (카운터 두 번 호출)


def kst_date_key():
    """KST(UTC+9) 날짜 키 — 한국은 서머타임이 없어 고정 오프셋으로 계산한다."""
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def counter(kind, key):
    """kind='hit'이면 +1 한 뒤의 값, 'get'이면 현재 값. 실패하면 None."""
    url = f"{ABACUS_BASE}/{kind}/{COUNTER_NS}/{key}"
    try:
        res = requests.get(url, timeout=TIMEOUT, headers={"Accept": "application/json"})
        res.raise_for_status()
        value = res.json().get("value")
        return value if isinstance(value, int) else None
    except Exception:
        return None


def read_counts(bump):
    kind = "hit" if bump else "get"
    return {
        "today": counter(kind, "myroom-today-" + kst_date_key()),
        "total": counter(kind, "myroom-total"),
    }


@app.get("/api/load")
def load():
    # 자주 바뀌는 값은 넣지 않는다 — 넣으면 열 때마다 새로고침 배너가 뜬다.
    return jsonify(ok=True)


@app.post("/api/visit")
def visit():
    # 방문 1회 집계: TODAY·TOTAL +1 (웹이 abacus를 직접 부를 때와 같은 숫자)
    return jsonify(read_counts(True))


@app.get("/api/visit")
def visit_read():
    # 집계 없이 현재 값만
    return jsonify(read_counts(False))
