import streamlit as st
import pandas as pd
import requests
import hashlib
import hmac
import io
import calendar
from datetime import date, datetime

# ============================================================
# 🕘 CHẤM CÔNG LỊCH 3 CA — BẢN GIAO DIỆN MỚI
# ============================================================
# Luồng (giữ nguyên):
# 1) Mở lịch tháng.
# 2) Tick ca Sáng / Chiều / Tối.
# 3) Checkbox chỉ thay đổi "bản nháp" trong session.
# 4) Bấm DUY NHẤT 1 LẦN: "LƯU LỊCH THÁNG".
# 5) App đồng bộ TOÀN BỘ tháng lên Supabase.
#
# Secrets:
# SUPABASE_URL = "https://....supabase.co"
# SUPABASE_SECRET_KEY = "sb_secret_..."
# ============================================================

st.set_page_config(
    page_title="Web Chấm Công",
    page_icon="🕘",
    layout="wide",
    initial_sidebar_state="expanded",
)

SHIFTS = ["Sáng", "Chiều", "Tối"]
SHIFT_ICONS = {"Sáng": "☀️", "Chiều": "🌤️", "Tối": "🌙"}
# Mã ASCII cho từng ca — dùng làm key widget để CSS tô màu theo ca
SHIFT_CODE = {"Sáng": "sang", "Chiều": "chieu", "Tối": "toi"}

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
# SQL SETUP / MIGRATION
# ============================================================
SQL_SETUP = r"""
-- CHẠY 1 LẦN TRONG SUPABASE SQL EDITOR

-- 1. Users
create table if not exists public.users (
    id uuid primary key default gen_random_uuid(),
    username text unique not null,
    password_hash text not null,
    full_name text not null,
    role text not null default 'employee'
        check (role in ('admin','employee')),
    department text default '',
    position text default '',
    active boolean not null default true,
    created_at timestamptz not null default now()
);

-- 2. Attendance / lịch ca
create table if not exists public.attendance (
    id uuid primary key default gen_random_uuid(),
    username text not null,
    work_date date not null,
    shift text not null default 'Sáng',
    scheduled boolean not null default true,
    hours numeric(8,2) not null default 0,
    check_in text default '',
    check_out text default '',
    status text default 'Đã xếp ca',
    note text default '',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

-- Nếu attendance cũ đã tồn tại thì bổ sung cột
alter table public.attendance
add column if not exists shift text;

alter table public.attendance
add column if not exists scheduled boolean default true;

alter table public.attendance
add column if not exists hours numeric(8,2) default 0;
