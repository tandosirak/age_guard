# -*- coding: utf-8 -*-
"""
age_guard.py - 생년월일로 사용자별 열람 등급을 자동으로 맞춘다 (가족용 연령 필터).

북오아시스 코어에는 이미 사용자별 "열람 허용 등급"(content_rating_max: 전체/15세/18세/성인망가/포르노)과
책별 등급(books_lv)이 있다. 이 플러그인은
  1) 관리자가 설정 화면에서 각 계정의 생년월일을 적어 두면, 6시간마다(또는 '지금 적용') 만 나이를 계산해
       만 15세 미만 → 전체이용가(0), 만 15~18세 → 15세(15), 만 19세 이상 → 18세(18)
     로 content_rating_max를 맞추고, 만 19세 미만이면 성인 보관함 접근(has_adult_access)을 끈다.
     - 관리자 계정은 건드리지 않는다.
     - 만 19세가 되면 등급은 18까지만 자동으로 올린다. 성인망가/포르노(19/20)나 성인 보관함 접근은
       관리자가 직접 켜야 한다(자동으로 주지 않음).
  2) 등급 표시가 없는 책 중 경로에 성인 표시(기본: /성인/, 19금, (성인), [성인])가 있는 책을 '18세'로 표시한다.
     바꾼 책과 원래 값은 플러그인 테이블에 남겨 되돌릴 수 있다. metadata_locked 책은 건드리지 않는다.
바뀐 등급은 그 사용자가 다음에 로그인할 때부터 적용된다(코어가 로그인 때 세션에 등급을 담기 때문).
"""
import fcntl
import re
import threading
import time
from datetime import date, datetime

from plugins.metadata.base import BaseMetadataProvider

LOCK_PATH = "/app/cache/plugin_age_guard.lock"
DB_TYPES = ("general", "adult", "audiobook", "video")
TAG_TABLE = "plugin_age_guard_tagged"
# "(19)"/"[19]"는 권 번호(예: 위인전집 (19)윤봉길)와 구분되지 않아 기본값에서 뺐다.
DEFAULT_KEYWORDS = "/성인/,19금,(성인),[성인]"


def age_on(birth, today=None):
    today = today or date.today()
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def level_for(age):
    if age < 15:
        return 0
    if age < 19:
        return 15
    return 18


class AgeGuardMetadataProvider(BaseMetadataProvider):
    id = "age_guard"
    name = "가족용 연령 필터"
    is_searchable = False
    config_schema = [
        {"key": "adult_keywords", "label": "성인 표시로 볼 경로 단어 (쉼표로 구분)", "type": "text", "default": DEFAULT_KEYWORDS},
        {"key": "tag_books", "label": "경로에 성인 표시가 있는 책을 18세로 표시", "type": "checkbox", "default": True},
    ]

    def search(self, db_type, query):
        return []

    def apply(self, db_type, book_id, item_data):
        return False, "이 플러그인은 메타데이터 적용을 지원하지 않습니다."

    def _cfg(self):
        try:
            return self.get_plugin_config("general", default={}) or {}
        except Exception:
            return {}

    @staticmethod
    def _is_admin():
        try:
            from flask import session
            return session.get("role") == "admin"
        except Exception:
            return False

    # ---------------------------------------------------------------- users
    def apply_ages(self):
        cfg = self._cfg()
        gw = self.get_db_gateway("general")
        users = gw.fetch_all("SELECT id, username, role, content_rating_max, has_adult_access FROM users") or []
        changes = []
        for u in users:
            raw = (cfg.get(f"birth_{u['id']}") or "").strip()
            if u["role"] == "admin" or not raw:
                continue
            try:
                birth = datetime.strptime(raw[:10], "%Y-%m-%d").date()
            except ValueError:
                changes.append(f"{u['username']}: 생년월일 형식 오류({raw})")
                continue
            age = age_on(birth)
            target = level_for(age)
            cur = int(u["content_rating_max"] if u["content_rating_max"] is not None else 18)
            new = target if age < 19 else max(cur, target)   # 성인은 관리자가 올려 둔 19/20을 낮추지 않음
            adult = 0 if age < 19 else None                  # 성인 보관함은 끄기만 하고 자동으로 켜지 않음
            if new == cur and (adult is None or int(u["has_adult_access"] or 0) == 0):
                continue
            for dbt in DB_TYPES:
                g = self.get_db_gateway(dbt)
                try:
                    g.execute("UPDATE users SET content_rating_max = ? WHERE username = ? AND role != 'admin'", (new, u["username"]))
                    if adult is not None:
                        g.execute("UPDATE users SET has_adult_access = 0 WHERE username = ? AND role != 'admin'", (u["username"],))
                except Exception as e:
                    print(f"[age_guard] {dbt} {u['username']}: {e}")
            label = {0: "전체이용가", 15: "15세", 18: "18세", 19: "성인망가", 20: "포르노"}.get(new, new)
            changes.append(f"{u['username']}: 만 {age}세 → {label}" + (" · 성인 보관함 끔" if adult == 0 else ""))
        return changes

    # ---------------------------------------------------------------- books
    def tag_books(self):
        cfg = self._cfg()
        if cfg.get("tag_books", True) in (False, "false", "0", 0):
            return 0
        words = [w.strip() for w in (cfg.get("adult_keywords") or DEFAULT_KEYWORDS).split(",") if w.strip()]
        if not words:
            return 0
        gw = self.get_db_gateway("general")
        gw.execute(f"CREATE TABLE IF NOT EXISTS {TAG_TABLE} (book_id INTEGER PRIMARY KEY, old_lv TEXT, tagged_at TEXT)")
        cond = " OR ".join(["file_path LIKE ?"] * len(words))
        args = tuple(f"%{w}%" for w in words)
        rows = gw.fetch_all(f"""SELECT id, books_lv FROM books WHERE COALESCE(is_deleted,0)=0 AND COALESCE(metadata_locked,0)=0
                                AND LOWER(COALESCE(books_lv,'')) IN ('', 'everyone', '일반', 'g', 'pg') AND ({cond})""", args) or []
        now = datetime.now().isoformat()
        for r in rows:
            gw.execute(f"INSERT OR IGNORE INTO {TAG_TABLE} VALUES (?,?,?)", (r["id"], r["books_lv"] or "", now))
            gw.execute("UPDATE books SET books_lv = '18세' WHERE id = ? AND COALESCE(metadata_locked,0)=0", (r["id"],))
        return len(rows)

    def _loop(self):
        lock = open(LOCK_PATH, "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        time.sleep(120)
        while True:
            try:
                ch = self.apply_ages()
                n = self.tag_books()
                if ch or n:
                    print(f"[age_guard] users: {ch} | books tagged: {n}")
            except Exception as e:
                print(f"[age_guard] error: {e}")
            time.sleep(6 * 3600)

    def start_background_service(self, db_type):
        threading.Thread(target=self._loop, name="age_guard", daemon=True).start()

    # ---------------------------------------------------------------- settings RPC
    def run_context_menu_action(self, db_type, action_id, context):
        if not self._is_admin():
            return {"success": False, "error": "관리자만 사용할 수 있습니다."}
        gw = self.get_db_gateway("general")
        if action_id == "list_users":
            rows = gw.fetch_all("SELECT id, username, role, content_rating_max, has_adult_access FROM users ORDER BY id") or []
            return {"success": True, "users": [dict(r) for r in rows]}
        if action_id == "apply_now":
            ch = self.apply_ages()
            n = self.tag_books()
            msg = (" / ".join(ch) if ch else "바뀐 계정 없음") + f" · 성인 표시 책 {n}권 새로 표시"
            return {"success": True, "message": msg + " (다음 로그인부터 적용)"}
        if action_id == "undo_tags":
            gw.execute(f"CREATE TABLE IF NOT EXISTS {TAG_TABLE} (book_id INTEGER PRIMARY KEY, old_lv TEXT, tagged_at TEXT)")
            rows = gw.fetch_all(f"SELECT book_id, old_lv FROM {TAG_TABLE}") or []
            for r in rows:
                gw.execute("UPDATE books SET books_lv = ? WHERE id = ? AND books_lv = '18세'", (r["old_lv"], r["book_id"]))
            gw.execute(f"DELETE FROM {TAG_TABLE}")
            return {"success": True, "message": f"{len(rows)}권의 등급 표시를 원래대로 돌렸어요. (자동 표시를 끄려면 체크도 해제하세요)"}
        return {"success": False, "error": "unknown action"}
