import streamlit as st
import requests
import hashlib
import hmac
import io
import calendar
from datetime import date, datetime

from datetime import timezone, timedelta
from html import escape
from time import monotonic

st.set_page_config(page_title="Chấm công", page_icon="📅", layout="wide",
                   initial_sidebar_state="auto")
VN = timezone(timedelta(hours=7))
today = datetime.now(VN).date()
state = st.session_state
SHIFTS = ["Sáng", "Chiều", "Tối"]
SHIFT_ICONS = {"Sáng": "☀️", "Chiều": "🌤️", "Tối": "🌙"}
WEEKDAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]

# ============================================================
# SECRETS
# ============================================================
try:
    SUPABASE_URL = st.secrets["SUPABASE_URL"].strip().rstrip("/")
    SUPABASE_SECRET_KEY = st.secrets["SUPABASE_SECRET_KEY"].strip()
except Exception:
    SUPABASE_URL = ""
    SUPABASE_SECRET_KEY = ""

REST_URL = f"{SUPABASE_URL}/rest/v1" if SUPABASE_URL else ""


# ============================================================
def headers():
    return {
        "apikey": SUPABASE_SECRET_KEY,
        "Content-Type": "application/json",
    }


class SupabaseError(RuntimeError):
    """Thông báo có thể hiển thị mà không lộ dữ liệu phản hồi."""


class SchemaError(SupabaseError):
    pass


def sb_request(method, table, params=None, payload=None, prefer=None):
    if not SUPABASE_URL or not SUPABASE_SECRET_KEY:
        raise RuntimeError("Chưa cấu hình Supabase Secrets.")

    h = headers()
    if prefer:
        h["Prefer"] = prefer

    try:
        if "_http" not in state:
            state._http = requests.Session()
        r = state._http.request(
            method,
            f"{REST_URL}/{table}",
            params=params or {},
            json=payload,
            headers=h,
            timeout=(5, 20), allow_redirects=False,
        )

    except requests.exceptions.Timeout as exc:
        raise SupabaseError("Supabase phản hồi quá chậm. Kiểm tra dữ liệu trước khi lưu lại.") from exc
    except requests.exceptions.RequestException as exc:
        raise SupabaseError("Không kết nối được Supabase. Kiểm tra mạng và SUPABASE_URL.") from exc

    status = r.status_code
    if status == 526:
        raise SupabaseError(
            "HTTP 526 — Cloudflare không xác minh được chứng chỉ SSL của máy chủ Supabase. "
            "Kiểm tra trạng thái dự án và SUPABASE_URL. Nếu dự án đang Paused, hãy chọn Restore."
        )
    if 300 <= status < 400:
        raise SupabaseError("Kiểm tra địa chỉ dự án trong SUPABASE_URL.")
    if status == 409 and table == "users":
        raise SupabaseError("Tên đăng nhập đã tồn tại. Hãy chọn tên khác.")
    if not r.ok:
        try:
            data = r.json()
        except ValueError:
            data = {}
        code = data.get("code") if isinstance(data, dict) else None
        if code in ("42P01", "42703", "PGRST204", "PGRST205"):
            raise SchemaError(f"Supabase {code} — Không tìm thấy bảng hoặc cột khi truy vấn {table}. Kiểm tra cả bộ nhớ đệm schema.")
        if status in (401, 403):
            raise SupabaseError(f"HTTP {status} — Kiểm tra API key và quyền truy cập Supabase.")
        if status >= 500:
