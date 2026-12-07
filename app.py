"""한음이의 마이룸 — 방문자 수(TODAY/TOTAL)와 방명록 프록시.

미니앱은 바깥 주소를 직접 부를 수 없으므로, 이 백엔드가 대신 부르고 숫자만 돌려준다.
· 방문자 수는 웹(haneum-daydream.github.io)과 같은 Supabase `public.bump_visit(p_day)` RPC —
  웹이 페이지에서 RPC를 바로 부르는 것과 같은 표(site_visits)를 올려서 어디서 봐도 숫자가 같다.
· 방명록은 Supabase `guestbook` 테이블을 대신 읽고 쓴다(글마다 비밀번호 `pin`, 삭제는 pin이 맞을 때만).
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

TIMEOUT = 6            # 요청 하나가 6초를 넘지 않게

SUPABASE_URL = "https://poqisxptpkuurzfhsalm.supabase.co"
SUPABASE_KEY = "sb_publishable_1gnmXLFyKYTOwN3MdLoNzg_UYQqrilo"
GB_COLUMNS = "id,nickname,message,created_at"   # pin은 절대 클라이언트로 내보내지 않는다
GB_LIMIT = 20           # 한 번에 돌려주는 글 수(기본값)
GB_MAX_LIMIT = 100      # 한 요청에 허용하는 최대 글 수 — 과도한 조회를 막는다
GB_PIN_MAX = 12
GB_ID_RE = re.compile(r"^[0-9A-Za-z_-]{1,40}$")

# 요청마다 프로세스가 새로 뜨므로, 마지막으로 올린 값은 파일에 적어 둔다
# — site_visits SELECT가 막혀 있을 때 GET /api/visit의 fallback
DATA_DIR = os.environ.get("DATA_DIR", ".")
VISIT_FILE = os.path.join(DATA_DIR, "visit_last.json")


def kst_date_key():
    """KST(UTC+9) 날짜 키 — 한국은 서머타임이 없어 고정 오프셋으로 계산한다."""
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def sb_headers(extra=None):
    h = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Accept": "application/json",
    }
    if extra:
        h.update(extra)
    return h


def _count(value):
    # bool은 int의 하위형이라 숫자 판별에서 빼 둔다
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _query_int(name, default, lo, hi):
    """쿼리스트링의 정수 — 없거나 이상하면 기본값, 범위는 lo~hi로 자른다."""
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def remember_visit(day, counts):
    """마지막으로 올린 값을 파일에 남긴다(요청마다 프로세스가 새로 뜨므로)."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(VISIT_FILE, "w", encoding="utf-8") as fh:
            json.dump({"day": day, "today": counts.get("today"), "total": counts.get("total")}, fh)
    except Exception:
        pass


def last_visit(day):
    """파일에 남은 마지막 값 — today는 같은 날짜일 때만 돌려준다."""
    try:
        with open(VISIT_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return {
            "today": _count(data.get("today")) if data.get("day") == day else None,
            "total": _count(data.get("total")),
        }
    except Exception:
        return {"today": None, "total": None}


def bump_visit():
    """Supabase RPC `bump_visit(p_day)` — 오늘·전체를 +1 하고 올라간 뒤의 두 숫자를 돌려준다.

    응답은 `[{"today_count": 숫자, "total_count": 숫자}]` (객체로 와도 받는다). 실패하면 None.
    """
    day = kst_date_key()
    try:
        res = requests.post(
            f"{SUPABASE_URL}/rest/v1/rpc/bump_visit",
            headers=sb_headers({"Content-Type": "application/json"}),
            json={"p_day": day},
            timeout=TIMEOUT,
        )
        if res.status_code >= 400:
            return {"today": None, "total": None}
        data = res.json()
        row = data[0] if isinstance(data, list) and data else data
        if not isinstance(row, dict):
            return {"today": None, "total": None}
        counts = {"today": _count(row.get("today_count")), "total": _count(row.get("total_count"))}
        if counts["today"] is not None or counts["total"] is not None:
            remember_visit(day, counts)
        return counts
    except Exception:
        return {"today": None, "total": None}


def read_visit():
    """집계 없이 현재 값 — site_visits SELECT가 열려 있으면 표에서, 아니면 마지막으로 올린 값을 돌려준다."""
    day = kst_date_key()
    try:
        res = requests.get(
            f"{SUPABASE_URL}/rest/v1/site_visits",
            params={"day": f"in.({day},total)", "select": "day,count"},
            headers=sb_headers(),
            timeout=TIMEOUT,
        )
        if res.status_code < 400:
            rows = res.json()
            if isinstance(rows, list):
                found = {r.get("day"): _count(r.get("count")) for r in rows if isinstance(r, dict)}
                return {"today": found.get(day), "total": found.get("total")}
    except Exception:
        pass
    # SELECT 권한이 없을 때(anon 롤) — 마지막으로 올린 값을 파일에서
    return last_visit(day)


@app.get("/api/load")
def load():
    # 자주 바뀌는 값은 넣지 않는다 — 넣으면 열 때마다 새로고침 배너가 뜬다.
    return jsonify(ok=True)


@app.post("/api/visit")
def visit():
    # 방문 1회 집계: TODAY·TOTAL +1 (웹이 Supabase RPC를 직접 부를 때와 같은 숫자)
    return jsonify(bump_visit())


@app.get("/api/visit")
def visit_read():
    # 집계 없이 현재 값만
    return jsonify(read_visit())


@app.get("/api/guestbook")
def guestbook_list():
    """최근 방명록 — offset/limit으로 20개씩 끊어 준다.

    화면은 limit=21(20+1)을 보내 21개가 오면 '더 있을 글'로 보고 20개만 그린다.
    테이블이 아직 없어도 화면이 깨지지 않게 늘 200으로 답한다.
    """
    offset = _query_int("offset", 0, 0, 1000000)
    limit = _query_int("limit", GB_LIMIT, 1, GB_MAX_LIMIT)
    params = {"select": GB_COLUMNS, "order": "created_at.desc", "limit": limit}
    if offset:
        params["offset"] = offset
    try:
        res = requests.get(
            f"{SUPABASE_URL}/rest/v1/guestbook",
            params=params,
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
