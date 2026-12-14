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
            raise SupabaseError(f"HTTP {status} — Supabase gặp lỗi máy chủ. Kiểm tra trạng thái dịch vụ.")
        raise SupabaseError(f"Supabase HTTP {status} — Không thực hiện được {method} trên {table}.")

    if not r.content.strip():
        return []
    try:
        return r.json()
    except ValueError as exc:
        raise SupabaseError("Phản hồi Supabase không phải JSON. Kiểm tra SUPABASE_URL.") from exc


def select_rows(table, params=None):
    return sb_request("GET", table, params=params)


def upsert_rows(table, rows, conflict):
    if not rows:
        return []

    return sb_request(
        "POST",
        table,
        params={"on_conflict": conflict},
        payload=rows,
        prefer="resolution=merge-duplicates,return=minimal",
    )


def delete_rows(table, params=None):
    return sb_request(
        "DELETE",
        table,
        params=params,
        prefer="return=minimal",
    )


def safe_error(e):
    s = str(e)
    if SUPABASE_SECRET_KEY:
        s = s.replace(SUPABASE_SECRET_KEY, "[HIDDEN]")
    return s


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ============================================================
# DATABASE HELPERS
# ============================================================
def get_user(username, login=False):
    rows = select_rows(
        "users",
        {
            "select": "username,full_name,active,role" + (",password_hash" if login else ""),
            "username": f"eq.{username}",
            "limit": "1",
        },
    )
    return rows[0] if rows else None


def get_month_settings(username, year, month):
    rows = select_rows(
        "monthly_shift_settings",
        {
            "select": "morning_hours,afternoon_hours,evening_hours,hourly_rate",
            "username": f"eq.{username}",
            "year": f"eq.{int(year)}",
            "month": f"eq.{int(month)}",
            "limit": "1",
        },
    )
    return rows[0] if rows else None


def save_month_settings(
    username,
    year,
    month,
    morning,
    afternoon,
    evening,
    hourly_rate,
):
    upsert_rows(
        "monthly_shift_settings",
        [{
            "username": username,
            "year": int(year),
            "month": int(month),
            "morning_hours": float(morning),
            "afternoon_hours": float(afternoon),
            "evening_hours": float(evening),
            "hourly_rate": float(hourly_rate),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }],
        "username,year,month",
    )


def shift_hours(settings, shift):
    if not settings:
        return 0.0

    if shift == "Sáng":
        return float(settings.get("morning_hours", 0) or 0)
    if shift == "Chiều":
        return float(settings.get("afternoon_hours", 0) or 0)
    return float(settings.get("evening_hours", 0) or 0)


def summarize(df, settings):
    """Trả về (tổng ca, tổng giờ, tổng lương, chuỗi chi tiết ca, hourly_rate)."""
    hourly_rate = float(settings.get("hourly_rate", 0) or 0) if settings else 0.0

    if df is None or df.empty:
        return 0, 0.0, 0.0, "Chưa có ca nào", hourly_rate

    shifts = df["shift"].tolist()
    total_hours = sum(shift_hours(settings, s) for s in shifts)

    breakdown = " • ".join(
        f"{SHIFT_ICONS[s]} {shifts.count(s)}" for s in SHIFTS
    )

    return (
        len(shifts),
        total_hours,
        total_hours * hourly_rate,
        breakdown,
        hourly_rate,
    )


def build_report(df, settings, hourly_rate, vn_date=True):
    rows = []

    for _, row in df.iterrows():
        shift = str(row["shift"])
        hours = shift_hours(settings, shift)
        d = str(row["work_date"])[:10]

        if vn_date:
            d = datetime.strptime(d, "%Y-%m-%d").strftime("%d/%m/%Y")

        rows.append({
            "Ngày": d,
            "Ca": shift,
            "Số giờ": hours,
            "Lương/giờ": hourly_rate,
            "Tiền ca": hours * hourly_rate,
        })

    return pd.DataFrame(rows)


def to_excel_bytes(report, sheet_name):
    output = io.BytesIO()

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        report.to_excel(writer, index=False, sheet_name=sheet_name)

    output.seek(0)
    return output.getvalue()


XLSX_MIME = (
    "application/vnd.openxmlformats-officedocument."
    "spreadsheetml.sheet"
)


def monthly_settings_form(username, year, month, current):

    st.subheader(
        f"⚙️ Cấu hình tháng {month:02d}/{year}",

    )

    with st.form(f"settings_{username}_{year}_{month}_{state.get('revision', 0)}"):
        c1, c2, c3, c4 = st.columns(4)

        morning = c1.number_input(
            "☀️ Sáng (giờ)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=float(
                current.get("morning_hours", 4) if current else 4
            ),
        )

        afternoon = c2.number_input(
            "🌤️ Chiều (giờ)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=float(
                current.get("afternoon_hours", 4) if current else 4
            ),
        )

        evening = c3.number_input(
            "🌙 Tối (giờ)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=float(
                current.get("evening_hours", 4) if current else 4
            ),
        )

        hourly_rate = c4.number_input(
            "💰 Lương / giờ (đ)",
            min_value=0.0,
            step=1000.0,
            format="%.0f",
            value=float(
                current.get("hourly_rate", 0) if current else 0
            ),
        )

        if st.form_submit_button(
            "💾 Lưu cấu hình tháng",
            width="stretch",
        ):
            try:
                if get_month_settings(username, year, month) != current:
                    st.warning("Cấu hình đã thay đổi. Hãy tải lại dữ liệu trước khi chỉnh sửa.")
                    return
                save_month_settings(
                    username, year, month,
                    morning, afternoon, evening, hourly_rate,
                )
                reset_view("Đã lưu giờ ca và mức lương.")
                st.rerun()

            except Exception as e:
                st.error("Không lưu được cấu hình tháng.")
                st.code(safe_error(e))




# ============================================================
# ADMIN
# ============================================================
def create_account():
    with st.expander("➕ Tạo tài khoản"):
        with st.form("create_user"):
            c1, c2 = st.columns(2)

            username = c1.text_input("Tên đăng nhập *")
            full_name = c1.text_input("Họ tên *")
            password = c1.text_input("Mật khẩu *", type="password")

            role = c2.selectbox("Vai trò", ["employee", "admin"], format_func=lambda r: ROLES[r])
            department = c2.text_input("Bộ phận")
            position = c2.text_input("Chức vụ")

            if st.form_submit_button(
                "➕ Tạo tài khoản",
                width="stretch",
            ):
                if (
                    not username.strip()
                    or not full_name.strip()
                    or not password
                ):
                    st.error("Nhập đủ thông tin.")
                else:
                    try:
                        sb_request(
                            "POST", "users", payload=[{
                                "username": username.strip(),
                                "password_hash": sha256(password),
                                "full_name": full_name.strip(),
                                "role": role,
                                "department": department.strip(),
                                "position": position.strip(),
                                "active": True,
                            }],
                            prefer="return=minimal",
                        )
                        state.pop("directory", None)
                        reset_view("Đã tạo tài khoản.")
                        st.rerun()
                    except Exception as e:
                        st.error("Không tạo được tài khoản.")
                        st.code(safe_error(e))

ROLES = {"admin": "Quản trị viên", "employee": "Nhân viên"}


def reset_view(message=None):
    state.pop("snapshot", None)
    state.revision = state.get("revision", 0) + 1
    if message:
        state.notice = message


def refresh():
    reset_view()
    state.pop("directory", None)


def directory():
    cache = state.get("directory")
    if cache and monotonic() - cache[0] < 60:
        return cache[1]
    users = []
    while True:
        page = select_rows("users", {
            "select": "username,full_name,role,department,position,active",
            "order": "full_name.asc,username.asc",
            "limit": "500", "offset": str(len(users)),
        })
        users.extend(page)
        if len(page) < 500:
            break
    state.directory = (monotonic(), users)
    return users


def read_shifts(username, year, month):
    start = date(year, month, 1)
    end = start + timedelta(days=calendar.monthrange(year, month)[1])
    rows = select_rows("attendance", {
        "select": "work_date,shift",
        "username": f"eq.{username}",
        "and": f"(work_date.gte.{start},work_date.lt.{end})",
        "scheduled": "eq.true",
        "order": "work_date.asc,shift.asc",
    })
    return {(r["work_date"], r["shift"]) for r in rows if r["shift"] in SHIFTS}


def save_schedule(person, year, month, original, desired, settings):
    args = (person, year, month)
    if read_shifts(*args) != original or get_month_settings(*args) != settings:
        raise SupabaseError("Lịch hoặc mức lương đã thay đổi. Hãy tải lại và kiểm tra trước khi lưu.")
    added, removed = desired - original, original - desired
    if added:
        upsert_rows("attendance", [
            dict(username=person, work_date=d, shift=s, scheduled=True,
                 hours=shift_hours(settings, s), updated_at=datetime.now(timezone.utc).isoformat())
            for d, s in sorted(added)
        ], "username,work_date,shift")
    for shift in SHIFTS:
        days = sorted(d for d, s in removed if s == shift)
        if days:
            delete_rows("attendance", {"username": f"eq.{person}", "shift": f"eq.{shift}",
                                       "scheduled": "eq.true", "work_date": f"in.({','.join(days)})"})
    confirmed = read_shifts(*args)
    if confirmed != desired:
        raise SupabaseError("Dữ liệu sau khi lưu khác với lịch đã chọn.")
    return confirmed


def schedule(person, year, month, original, settings):
    st.caption("Tích ca rồi bấm Lưu lịch tháng. Lưu trước khi đổi màn hình, chỉnh cấu hình hoặc tải lại.")
    dates = [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1]+1)]
    rows = [{"Ngày": f"{d.day:02}  {WEEKDAYS[d.weekday()]}" + (" •" if d == today else ""),
             **{s: (d.isoformat(), s) in original for s in SHIFTS}} for d in dates]
    if today in dates:
        st.caption(f"• Hôm nay là {WEEKDAYS[today.weekday()]}, ngày {today:%d/%m}.")
    key = f"{person}_{year}_{month}_{state.get('revision', 0)}"
    with st.form("calendar_" + key, border=False):
        edited = st.data_editor(pd.DataFrame(rows), key="grid_" + key, hide_index=True,
            disabled=["Ngày"], height=438, row_height=36,
            column_config={"Ngày": st.column_config.TextColumn(width=78),
                           **{s: st.column_config.CheckboxColumn(s, width=62, required=True)
                              for s in SHIFTS}})
        save = st.form_submit_button(f"Lưu lịch tháng {month:02}/{year}", type="primary", width="stretch")
    if not save:
        return
    desired = {(dates[i].isoformat(), s) for i, row in edited.iterrows() for s in SHIFTS if row[s]}
    if desired == original:
        st.info("Lịch không có thay đổi.")
        return
    try:
        verified = save_schedule(person, year, month, original, desired, settings)
    except SupabaseError as exc:
        st.error(str(exc))
        st.warning("Chưa xác nhận được toàn bộ lịch. Tải lại để kiểm tra các ca đã ghi.")
        return
    state.snapshot = (state.snapshot[0], verified, settings, datetime.now(VN))
    state.revision = state.get("revision", 0) + 1
    state.notice = f"Đã lưu {len(verified)} ca · Thêm {len(desired-original)} · Bỏ {len(original-desired)}"
    st.rerun()


def people(users):
    a, b, c = st.columns(3)
    a.metric("Tài khoản", len(users))
    b.metric("Đang hoạt động", sum(bool(u["active"]) for u in users))
    c.metric("Đã khóa", sum(not u["active"] for u in users))
    create_account()
    query = st.text_input("Tìm nhân viên", placeholder="Tên, tài khoản hoặc bộ phận").strip().casefold()
    status = st.radio("Trạng thái", ["Tất cả", "Đang hoạt động", "Đã khóa"], horizontal=True)
    result = []
    for u in users:
        label = "Đang hoạt động" if u["active"] else "Đã khóa"
        if status not in ("Tất cả", label):
            continue
        if query not in " ".join(str(u[k]) for k in ("full_name", "username", "department")).casefold():
            continue
        result.append({"Họ tên": u["full_name"], "Tài khoản": u["username"],
                       "Bộ phận": u["department"], "Chức vụ": u["position"],
                       "Vai trò": ROLES.get(u["role"]), "Trạng thái": label})
    if result:
        st.dataframe(pd.DataFrame(result), hide_index=True, width="stretch")
    else:
        st.info("Không có tài khoản phù hợp.")


def show_report(df, settings, rate, person, year, month, admin):
    if df.empty:
        st.info("Tháng này chưa có ca đã lưu.")
        return
    report = build_report(df, settings, rate, vn_date=not admin)
    sheet = "BangLuong" if admin else "BangCong"
    st.download_button("Tải bảng lương Excel" if admin else "Tải bảng công Excel",
                       data=lambda: to_excel_bytes(report, sheet),
                       file_name=f"{sheet}_{person}_{year}_{month:02}.xlsx",
                       mime=XLSX_MIME, on_click="ignore")
    st.dataframe(report, hide_index=True, width="stretch",
                 column_config={k: st.column_config.NumberColumn(format="localized")
                                for k in ["Lương/giờ", "Tiền ca"]})


def dashboard(user):
    admin = user["role"] == "admin"
    with st.sidebar:
        st.subheader("Chấm công")
        st.text(user["full_name"])
        st.caption(ROLES[user["role"]])
        if st.button("Đăng xuất", width="stretch"):
            logout()
    st.markdown(f"""<div class="banner"><small>{'QUẢN TRỊ' if admin else 'LỊCH CÁ NHÂN'} &nbsp; · &nbsp; {today:%d/%m/%Y}</small>
    <h2>{'Quản lý chấm công' if admin else 'Chào ' + escape(user['full_name']) + '!'}</h2></div>""",
                unsafe_allow_html=True)
    if "notice" in state:
        st.success(state.pop("notice"))
    sections = ["Nhân viên", "Xếp ca", "Bảng lương"] if admin else ["Lịch làm việc", "Bảng công"]
    view = st.radio("Chức năng", sections, horizontal=True, label_visibility="collapsed")
    person = user["username"]
    if admin:
        users = directory()
        if view == "Nhân viên":
            state.pop("snapshot", None)
            st.button("Tải lại danh sách", on_click=refresh)
            people(users)
            return
        names = {u["username"]: f"{u['full_name']} (@{u['username']})" +
                 ("" if u["active"] else " · Đã khóa") for u in users if u["role"] == "employee"}
        if not names:
            st.info("Hãy tạo tài khoản nhân viên trước khi xếp ca.")
            return
        person = st.selectbox("Nhân viên", list(names), format_func=names.get, key="person")
    a,b,c = st.columns([2,2,2], vertical_alignment="bottom")
    month = a.selectbox("Tháng", range(1,13), index=today.month-1, format_func=lambda n:f"Tháng {n:02}")
    year = b.number_input("Năm", 2020, 2100, today.year)
    c.button("Tải lại dữ liệu", on_click=refresh, width="stretch")
    context = (person, year, month, view)
    if state.get("snapshot", (None,))[0] != context:
        reset_view()
        state.snapshot = (context, read_shifts(person, year, month),
                          get_month_settings(person, year, month), datetime.now(VN))
    _, original, settings, loaded = state.snapshot
    df = pd.DataFrame(sorted(original, key=lambda r:(r[0], SHIFTS.index(r[1]))), columns=["work_date","shift"])
    count,hours,pay,detail,rate = summarize(df,settings)
    st.caption(f"Đã lưu · {month:02}/{year} · Cập nhật lúc {loaded:%H:%M} (giờ Việt Nam)")
    money = f"{pay:,.0f} ₫".replace(",", ".") if settings else "—"
    st.markdown(f"""<div class="totals"><div>Số ca<b>{count}</b></div>
        <div>Giờ làm<b>{f'{hours:g}' if settings else '—'}</b></div>
        <div>Lương dự tính<b>{money}</b></div></div>""", unsafe_allow_html=True)
    st.caption(detail)
    if not settings:
        st.info("Chưa đặt giờ ca và lương. Mở " + ("Xếp ca" if admin else "Lịch làm việc") + " để cấu hình.")
    if view in ("Lịch làm việc","Xếp ca"):
        with st.expander("Giờ mỗi ca và lương theo giờ", expanded=not settings):
            monthly_settings_form(person, year, month, settings)
        schedule(person, year, month, original, settings)
    elif settings:
        show_report(df,settings,rate,person,year,month,admin)


def logout():
    if "_http" in state:
        state._http.close()
    state.clear()
    st.rerun()


def main():
    if not SUPABASE_URL or not SUPABASE_SECRET_KEY:
        st.warning("Thiếu SUPABASE_URL hoặc SUPABASE_SECRET_KEY trong Streamlit Secrets.")
        return
    if "username" not in state:
        _, center, _ = st.columns([1, 2, 1])
        with center:
            st.markdown('<div class="banner"><small>CHẤM CÔNG</small><h2>Chào bạn!</h2>Đăng nhập để xem lịch và tổng giờ làm.</div>', unsafe_allow_html=True)
            with st.form("login"):
                name = st.text_input("Tên đăng nhập").strip()
                password = st.text_input("Mật khẩu", type="password")
                if st.form_submit_button("Đăng nhập", type="primary", width="stretch"):
                    user = get_user(name, True) if name and password else None
                    if user and user["active"] and hmac.compare_digest(user["password_hash"], sha256(password)):
                        state.username = user["username"]
                        state._signed_in = {k: user[k] for k in ("username", "full_name", "role", "active")}
                        st.rerun()
                        return
                    st.error("Thông tin đăng nhập không đúng hoặc tài khoản đã bị khóa.")
        return
    user = state.pop("_signed_in", None) or get_user(state.username)
    if not user or not user["active"] or user["role"] not in ROLES:
        logout()
    global pd
    import pandas as pd
    dashboard(user)


st.markdown("""<style>
.block-container{max-width:1050px;padding-top:4rem}
.banner{border-radius:18px;background:linear-gradient(115deg,#103b49,#087568);color:white;padding:20px 24px}
.banner h2{color:white;font-size:1.65rem;padding:5px 0;overflow-wrap:anywhere}
.banner small{font-weight:600;letter-spacing:.1em;color:#bdf6e6}
.totals{display:grid;grid-template-columns:1fr 1fr 1.6fr;gap:10px}
.totals>div{border:1px solid #879fa84d;border-radius:14px;padding:14px;font-size:.9rem}
.totals b{display:block;font-size:1.5rem;overflow-wrap:anywhere}
.totals>div:last-child{background:#dff6ee;color:#075949}
button[kind="primary"],button[kind="primaryFormSubmit"]{background:#087568;border-color:#087568;color:white}
@media(max-width:640px){.totals{gap:4px}.totals>div{padding:9px 5px;font-size:.75rem}.totals b{font-size:1rem}.banner{padding:15px}.banner h2{font-size:1.25rem}}
</style>""",unsafe_allow_html=True)
try:
    main()
except SupabaseError as exc:
    st.error(str(exc))
    st.button("Thử lại", on_click=refresh)
    if "username" in state and st.button("Thoát tài khoản"):
        logout()
