"""동네 빵집 예약 — 손님 예약 화면과 사장님 관리 화면."""

import hmac
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import db

BASE_DIR = Path(__file__).resolve().parent

STATUS_LABELS = {
    "pending": "대기",
    "ready": "준비완료",
    "picked_up": "수령완료",
    "cancelled": "취소",
}

OPEN_STATUSES = ("pending", "ready")  # 아직 찾아가지 않은 예약

MAX_QTY_PER_ITEM = 50
RATE_LIMIT_COUNT = 3           # 같은 연락처로
RATE_LIMIT_WINDOW = timedelta(minutes=10)  # 이 시간 안에 최대 RATE_LIMIT_COUNT건


@dataclass
class Settings:
    db_path: str = field(default_factory=lambda: os.environ.get(
        "BAKERY_DB_PATH", str(BASE_DIR.parent / "bakery.db")))
    admin_password: Optional[str] = field(default_factory=lambda: os.environ.get(
        "BAKERY_ADMIN_PASSWORD") or None)
    secret_key: str = field(default_factory=lambda: os.environ.get(
        "BAKERY_SECRET_KEY") or secrets.token_hex(32))
    timezone: str = field(default_factory=lambda: os.environ.get("BAKERY_TZ", "Asia/Seoul"))
    open_time: str = field(default_factory=lambda: os.environ.get("BAKERY_OPEN", "08:00"))
    close_time: str = field(default_factory=lambda: os.environ.get("BAKERY_CLOSE", "20:00"))
    slot_minutes: int = 30
    days_ahead: int = 7          # 오늘부터 며칠 뒤까지 예약 가능 (일주일)
    lead_minutes: int = 30       # 지금부터 최소 몇 분 뒤 시간만 선택 가능


def _parse_hhmm(value: str) -> time:
    return datetime.strptime(value, "%H:%M").time()


def create_app(settings: Optional[Settings] = None,
               now: Optional[Callable[[], datetime]] = None) -> FastAPI:
    settings = settings or Settings()
    tz = ZoneInfo(settings.timezone)
    clock = now or (lambda: datetime.now(tz).replace(tzinfo=None))

    db.init_db(settings.db_path)

    app = FastAPI(title="동네 빵집 예약", docs_url=None, redoc_url=None)
    app.add_middleware(SessionMiddleware, secret_key=settings.secret_key,
                       same_site="lax", max_age=60 * 60 * 12)
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "templates")
    templates.env.globals["STATUS_LABELS"] = STATUS_LABELS
    templates.env.filters["won"] = lambda v: f"{v:,}원"

    def conn():
        return db.closing(db.connect(settings.db_path))

    # ---- 시간대 계산 ------------------------------------------------------

    def all_slots() -> list[str]:
        start = datetime.combine(date.today(), _parse_hhmm(settings.open_time))
        end = datetime.combine(date.today(), _parse_hhmm(settings.close_time))
        slots, t = [], start
        while t < end:
            slots.append(t.strftime("%H:%M"))
            t += timedelta(minutes=settings.slot_minutes)
        return slots

    def available_dates() -> list[date]:
        today = clock().date()
        dates = [today + timedelta(days=i) for i in range(settings.days_ahead + 1)]
        # 오늘 남은 시간대가 없으면 오늘은 빼기
        if not slots_for(today):
            dates = dates[1:]
        return dates

    def slots_for(d: date) -> list[str]:
        earliest = clock() + timedelta(minutes=settings.lead_minutes)
        return [s for s in all_slots()
                if datetime.combine(d, _parse_hhmm(s)) >= earliest]

    # ---- 손님 화면 --------------------------------------------------------

    def render_form(request: Request, errors=None, values=None, status_code=200):
        with conn() as c:
            breads = db.list_breads(c)
        dates = available_dates()
        return templates.TemplateResponse(request, "index.html", {
            "breads": breads,
            "dates": dates,
            "slots_by_date": {d.isoformat(): slots_for(d) for d in dates},
            "errors": errors or [],
            "values": values or {},
            "max_qty": MAX_QTY_PER_ITEM,
        }, status_code=status_code)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return render_form(request)

    @app.post("/reservations")
    async def create_reservation(request: Request):
        form = await request.form()
        name = str(form.get("customer_name", "")).strip()
        phone = str(form.get("phone", "")).strip()
        pickup_date = str(form.get("pickup_date", "")).strip()
        pickup_time = str(form.get("pickup_time", "")).strip()
        values = {k: str(v) for k, v in form.items()}
        errors = []

        if not 1 <= len(name) <= 20:
            errors.append("이름을 1~20자로 입력해 주세요.")
        if not re.fullmatch(r"\d{4}", phone):
            errors.append("전화번호 뒷자리 4자리를 숫자로 입력해 주세요.")

        try:
            d = date.fromisoformat(pickup_date)
        except ValueError:
            d = None
        if d is None or d not in available_dates():
            errors.append("찾으러 오실 날짜를 다시 골라 주세요.")
        elif pickup_time not in slots_for(d):
            errors.append("찾으러 오실 시간을 다시 골라 주세요. (영업시간 안, 지금부터 "
                          f"{settings.lead_minutes}분 이후)")

        with conn() as c:
            active = {b["id"]: b for b in db.list_breads(c)}
            items = []
            for bread_id in active:
                raw = str(form.get(f"qty_{bread_id}", "") or "0").strip()
                if not raw.isdigit() or int(raw) > MAX_QTY_PER_ITEM:
                    errors.append(f"{active[bread_id]['name']} 수량은 0~{MAX_QTY_PER_ITEM}개로 "
                                  "입력해 주세요.")
                    continue
                if int(raw) > 0:
                    items.append((bread_id, int(raw)))
            if not items and not any("수량" in e for e in errors):
                errors.append("빵을 한 개 이상 골라 주세요.")

            now_dt = clock()
            if not errors:
                since = (now_dt - RATE_LIMIT_WINDOW).strftime("%Y-%m-%d %H:%M:%S")
                if db.count_recent_by_phone(c, phone, since) >= RATE_LIMIT_COUNT:
                    errors.append("짧은 시간에 예약이 너무 많아요. 잠시 후 다시 시도해 주세요.")

            if errors:
                return render_form(request, errors, values, status_code=400)

            code = secrets.token_hex(4).upper()
            db.create_reservation(
                c, code, name, phone, f"{pickup_date} {pickup_time}",
                now_dt.strftime("%Y-%m-%d %H:%M:%S"), items,
            )
        return RedirectResponse(f"/reservations/{code}", status_code=303)

    @app.get("/reservations/{code}", response_class=HTMLResponse)
    def reservation_detail(request: Request, code: str):
        with conn() as c:
            res = db.get_reservation_by_code(c, code.upper())
        if res is None:
            raise HTTPException(404, "예약을 찾을 수 없어요.")
        total = sum(i["price"] * i["quantity"] for i in res["items"])
        return templates.TemplateResponse(request, "reservation.html",
                                          {"r": res, "total": total})

    # ---- 사장님 화면 ------------------------------------------------------

    def is_admin(request: Request) -> bool:
        return request.session.get("admin") is True

    def require_admin(request: Request):
        if not is_admin(request):
            raise HTTPException(303, headers={"Location": "/admin/login"})

    @app.get("/admin/login", response_class=HTMLResponse)
    def login_form(request: Request):
        return templates.TemplateResponse(request, "admin/login.html", {
            "error": None, "configured": settings.admin_password is not None})

    @app.post("/admin/login")
    async def login(request: Request):
        form = await request.form()
        given = str(form.get("password", ""))
        if settings.admin_password and hmac.compare_digest(
                given.encode(), settings.admin_password.encode()):
            request.session["admin"] = True
            return RedirectResponse("/admin", status_code=303)
        return templates.TemplateResponse(request, "admin/login.html", {
            "error": "비밀번호가 맞지 않아요.",
            "configured": settings.admin_password is not None,
        }, status_code=401)

    @app.post("/admin/logout")
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/admin/login", status_code=303)

    @app.get("/admin", response_class=HTMLResponse)
    def admin_list(request: Request, date: Optional[str] = None):
        require_admin(request)
        try:
            day = datetime.strptime(date, "%Y-%m-%d").date() if date else clock().date()
        except ValueError:
            day = clock().date()
        with conn() as c:
            reservations = db.list_reservations_for_date(c, day.isoformat())

        # 아직 찾아가지 않은 예약(대기/준비완료)을 먼저 시간대별로 보여 주고,
        # 수령완료·취소된 예약은 아래 접힌 영역으로 보낸다.
        groups: dict[str, list] = {}
        done: list = []
        totals: dict[str, int] = {}
        for r in reservations:
            if r["status"] in OPEN_STATUSES:
                groups.setdefault(r["pickup_at"][11:], []).append(r)
                for i in r["items"]:
                    totals[i["name"]] = totals.get(i["name"], 0) + i["quantity"]
            else:
                done.append(r)

        today = clock().date()
        return templates.TemplateResponse(request, "admin/list.html", {
            "day": day,
            "is_today": day == today,
            "today": today,
            "prev_day": day - timedelta(days=1),
            "next_day": day + timedelta(days=1),
            "groups": groups,
            "done": done,
            "totals": totals,
            "open_count": sum(len(v) for v in groups.values()),
        })

    @app.post("/admin/reservations/{reservation_id}/status")
    async def change_status(request: Request, reservation_id: int):
        require_admin(request)
        form = await request.form()
        status = str(form.get("status", ""))
        if status not in STATUS_LABELS:
            raise HTTPException(400, "알 수 없는 상태예요.")
        with conn() as c:
            if not db.update_status(c, reservation_id, status):
                raise HTTPException(404, "예약을 찾을 수 없어요.")
        back = str(form.get("date", ""))
        target = f"/admin?date={back}" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", back) else "/admin"
        return RedirectResponse(target, status_code=303)

    @app.get("/admin/breads", response_class=HTMLResponse)
    def admin_breads(request: Request, error: Optional[str] = None):
        require_admin(request)
        with conn() as c:
            breads = db.list_breads(c, active_only=False)
        return templates.TemplateResponse(request, "admin/breads.html",
                                          {"breads": breads, "error": error})

    @app.post("/admin/breads")
    async def add_bread(request: Request):
        require_admin(request)
        form = await request.form()
        name = str(form.get("name", "")).strip()
        price = str(form.get("price", "")).strip()
        if not 1 <= len(name) <= 30 or not price.isdigit():
            return RedirectResponse("/admin/breads?error=이름(1~30자)과+가격(숫자)을+확인해+주세요.",
                                    status_code=303)
        with conn() as c:
            try:
                db.add_bread(c, name, int(price))
            except db.sqlite3.IntegrityError:
                return RedirectResponse("/admin/breads?error=이미+있는+이름이에요.",
                                        status_code=303)
        return RedirectResponse("/admin/breads", status_code=303)

    @app.post("/admin/breads/{bread_id}/toggle")
    async def toggle_bread(request: Request, bread_id: int):
        require_admin(request)
        form = await request.form()
        with conn() as c:
            db.set_bread_active(c, bread_id, form.get("active") == "1")
        return RedirectResponse("/admin/breads", status_code=303)

    return app

