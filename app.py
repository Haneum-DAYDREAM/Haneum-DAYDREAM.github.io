"""한음이의 마이룸 — 방문자 수(TODAY/TOTAL)와 방명록 프록시.

미니앱은 바깥 주소를 직접 부를 수 없으므로,
· 방문자 수는 웹(haneum-daydream.github.io)과 같은 abacus 카운터를 이 백엔드가 대신 호출해 숫자만 돌려주고,
· 방명록은 Supabase `guestbook` 테이블을 대신 읽고 쓴다(글마다 비밀번호 `pin`, 삭제는 pin이 맞을 때만).
키 이름은 index.html의 COUNTER_NS / myroom-v2-today-* / myroom-v2-total 과 같아야 한다.
"""

import re
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

ABACUS_BASE = "https://abacus.jasoncameron.dev"
COUNTER_NS = "haneum-daydream.github.io"
TIMEOUT = 4            # 요청 하나가 10초를 넘지 않게 (카운터 두 번 호출)

SUPABASE_URL = "https://poqisxptpkuurzfhsalm.supabase.co"
SUPABASE_KEY = "sb_publishable_1gnmXLFyKYTOwN3MdLoNzg_UYQqrilo"
GB_COLUMNS = "id,nickname,message,created_at"   # pin은 절대 클라이언트로 내보내지 않는다
GB_LIMIT = 20
GB_PIN_MAX = 12
GB_ID_RE = re.compile(r"^[0-9A-Za-z_-]{1,40}$")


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
        "today": counter(kind, "myroom-v2-today-" + kst_date_key()),
        "total": counter(kind, "myroom-v2-total"),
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


def sb_headers(extra=None):
    h = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Accept": "application/json",
    }
    if extra:
        h.update(extra)
    return h


@app.get("/api/guestbook")
def guestbook_list():
    """최근 방명록 — 테이블이 아직 없어도 화면이 깨지지 않게 늘 200으로 답한다."""
    try:
        res = requests.get(
            f"{SUPABASE_URL}/rest/v1/guestbook",
            params={"select": GB_COLUMNS, "order": "created_at.desc", "limit": GB_LIMIT},
            headers=sb_headers(),
            timeout=TIMEOUT,
        )
        if res.status_code >= 400:
            return jsonify(ok=False, entries=[], error="not-ready")
        rows = res.json()
        return jsonify(ok=True, entries=rows if isinstance(rows, list) else [])
    except Exception:
        return jsonify(ok=False, entries=[], error="offline")


@app.post("/api/guestbook")
def guestbook_add():
    data = request.get_json(silent=True) or {}
    nickname = (data.get("nickname") or "").strip()[:12]
    message = (data.get("message") or "").strip()[:60]
    pin = (data.get("pin") or "").strip()[:GB_PIN_MAX]
    if not nickname or not message:
        return jsonify(ok=False, error="empty"), 400
    try:
        res = requests.post(
            f"{SUPABASE_URL}/rest/v1/guestbook",
            headers=sb_headers({"Content-Type": "application/json",
                                "Prefer": "return=representation"}),
            json={"nickname": nickname, "message": message, "pin": pin},
            timeout=TIMEOUT,
        )
        if res.status_code >= 400:
            return jsonify(ok=False, error="not-ready")
        rows = res.json()
        entry = rows[0] if isinstance(rows, list) and rows else None
        if isinstance(entry, dict):
            entry = {k: entry.get(k) for k in GB_COLUMNS.split(",")}
        return jsonify(ok=True, entry=entry)
    except Exception:
        return jsonify(ok=False, error="offline")


@app.post("/api/guestbook/delete")
def guestbook_delete():
    """글 하나 삭제 — id와 pin이 둘 다 맞을 때만 지워진다.

    Supabase `DELETE /rest/v1/guestbook?id=eq.{id}&pin=eq.{pin}`에
    `Prefer: return=representation`으로 보내, 지워진 줄 수를 그대로 돌려준다.
    (0이면 비밀번호가 틀린 것 — 지운 줄이 하나도 없다.)
    """
    data = request.get_json(silent=True) or {}
    gid = str(data.get("id") if data.get("id") is not None else "").strip()
    pin = (data.get("pin") or "").strip()[:GB_PIN_MAX]
    if not GB_ID_RE.match(gid) or not pin:
        return jsonify(ok=False, error="empty"), 400
    try:
        res = requests.delete(
            f"{SUPABASE_URL}/rest/v1/guestbook",
            params={"id": "eq." + gid, "pin": "eq." + pin},
            headers=sb_headers({"Prefer": "return=representation"}),
            timeout=TIMEOUT,
        )
        if res.status_code >= 400:
            return jsonify(ok=False, error="not-ready")
        try:
            rows = res.json()
        except ValueError:
            rows = []
        deleted = len(rows) if isinstance(rows, list) else 0
        return jsonify(ok=True, deleted=deleted)
    except Exception:
        return jsonify(ok=False, error="offline")
