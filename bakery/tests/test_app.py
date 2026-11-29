from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.main import Settings, create_app

NOW = datetime(2026, 12, 1, 10, 0)  # 화요일 오전 10시


@pytest.fixture
def client(tmp_path):
    settings = Settings(db_path=str(tmp_path / "test.db"), admin_password="pw",
                        secret_key="test", timezone="Asia/Seoul")
    return TestClient(create_app(settings, now=lambda: NOW))


def reserve(client, **overrides):
    data = {"customer_name": "김손님", "phone": "1234",
            "pickup_date": "2026-12-01", "pickup_time": "11:00", "qty_1": "2", "qty_2": "1"}
    data.update(overrides)
    return client.post("/reservations", data=data, follow_redirects=False)


def login(client):
    r = client.post("/admin/login", data={"password": "pw"}, follow_redirects=False)
    assert r.status_code == 303


def test_form_shows_breads_and_only_future_slots(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "소금빵" in r.text
    assert '"2026-12-01": ["10:30"' in r.text  # 10:00 + 최소 30분
    assert '"2026-12-02": ["08:00"' in r.text
    assert "19:30" in r.text and "20:00" not in r.text


def test_booking_window_is_one_week(client):
    page = client.get("/").text
    assert '"2026-12-08"' in page and '"2026-12-09"' not in page
    assert reserve(client, pickup_date="2026-12-08", pickup_time="08:00").status_code == 303


def test_create_and_view_reservation(client):
    r = reserve(client)
    assert r.status_code == 303
    page = client.get(r.headers["location"])
    assert page.status_code == 200
    assert "김손님" in page.text and "우유식빵" in page.text
    assert "12,000원" in page.text  # 4500*2 + 3000


@pytest.mark.parametrize("override, message", [
    ({"pickup_time": "10:00"}, "시간을 다시"),          # 너무 이른 시간
    ({"pickup_time": "21:00"}, "시간을 다시"),          # 영업시간 밖
    ({"pickup_date": "2026-11-30"}, "날짜를 다시"),     # 과거
    ({"pickup_date": "2026-12-09"}, "날짜를 다시"),     # 일주일(12/8)보다 뒤
    ({"qty_1": "0", "qty_2": "0"}, "한 개 이상"),
    ({"qty_1": "-1"}, "수량은"),
    ({"qty_1": "999"}, "수량은"),
    ({"phone": "12a4"}, "뒷자리 4자리"),
    ({"customer_name": "  "}, "이름을"),
])
def test_invalid_reservations_rejected(client, override, message):
    r = reserve(client, **override)
    assert r.status_code == 400
    assert message in r.text


def test_inactive_bread_ignored(client):
    login(client)
    client.post("/admin/breads/1/toggle", data={"active": "0"})
    r = reserve(client, qty_1="3", qty_2="0")
    assert r.status_code == 400  # 판매 중지된 빵만 고르면 빈 예약


def test_rate_limit_per_phone(client):
    for _ in range(3):
        assert reserve(client).status_code == 303
    r = reserve(client)
    assert r.status_code == 400 and "너무 많아요" in r.text


def test_admin_requires_login(client):
    for path in ["/admin", "/admin/breads"]:
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/login"
    r = client.post("/admin/reservations/1/status", data={"status": "ready"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.post("/admin/login", data={"password": "wrong"}).status_code == 401


def test_admin_list_totals_and_status(client):
    reserve(client, pickup_time="11:00", qty_1="2", qty_2="1")
    reserve(client, customer_name="이손님", phone="5678", pickup_time="10:30",
            qty_1="1", qty_2="0")
    login(client)

    page = client.get("/admin").text  # 날짜 없이 열면 오늘
    assert "오늘 · 12월 1일" in page and "픽업할 예약 <strong>2건</strong>" in page
    assert page.index("10:30") < page.index("11:00")  # 시간순
    assert "<span>우유식빵</span><strong>3개</strong>" in page
    assert "끝난 예약" not in page

    # 수령완료·취소된 예약은 합계와 위쪽 목록에서 빠지고 아래 '끝난 예약'으로 간다
    r = client.post("/admin/reservations/1/status",
                    data={"status": "picked_up", "date": "2026-12-01"}, follow_redirects=False)
    assert r.headers["location"] == "/admin?date=2026-12-01"
    client.post("/admin/reservations/2/status", data={"status": "ready"})
    page = client.get("/admin").text
    assert "픽업할 예약 <strong>1건</strong>" in page
    assert "<span>우유식빵</span><strong>1개</strong>" in page
    assert "<span>소금빵</span>" not in page
    assert page.index("이손님") < page.index("끝난 예약 1건") < page.index("김손님")

    other = client.get("/admin?date=2026-12-02").text
    assert "오늘 ·" not in other and 'href="/admin" class="today-link"' in other
    assert "이 날 픽업할 예약이 없어요" in other

    assert client.post("/admin/reservations/1/status", data={"status": "bogus"}).status_code == 400
    assert client.post("/admin/reservations/99/status", data={"status": "ready"}).status_code == 404


def test_admin_add_bread(client):
    login(client)
    client.post("/admin/breads", data={"name": "에그타르트", "price": "2800"})
    assert "에그타르트" in client.get("/").text
    r = client.post("/admin/breads", data={"name": "에그타르트", "price": "2800"},
                    follow_redirects=False)
    assert "error" in r.headers["location"]


def test_admin_login_disabled_without_password(tmp_path):
    settings = Settings(db_path=str(tmp_path / "t.db"), admin_password=None, secret_key="x")
    c = TestClient(create_app(settings, now=lambda: NOW))
    assert "BAKERY_ADMIN_PASSWORD" in c.get("/admin/login").text
    assert c.post("/admin/login", data={"password": ""}).status_code == 401
