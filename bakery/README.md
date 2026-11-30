# 동네 빵집 예약

손님이 빵과 찾으러 올 시간을 골라 예약하고, 사장님이 날짜별 목록으로 확인하는 작은 웹 앱입니다.
FastAPI + SQLite + 서버 렌더링 HTML이라 빌드 과정 없이 바로 실행됩니다.

## 실행

```bash
cd bakery
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
BAKERY_ADMIN_PASSWORD='원하는비밀번호' .venv/bin/uvicorn app.main:create_app --factory --port 8000
```

- 손님 화면: http://localhost:8000/
- 사장님 화면: http://localhost:8000/admin (위 비밀번호로 로그인)

처음 실행하면 `bakery.db`가 만들어지고 샘플 빵 6종이 들어갑니다. 메뉴는 `/admin/breads`에서 추가하거나 판매를 중지할 수 있습니다.

## 설정 (환경변수)

| 이름 | 기본값 | 설명 |
|---|---|---|
| `BAKERY_ADMIN_PASSWORD` | 없음 | 사장님 비밀번호. 없으면 로그인할 수 없음 |
| `BAKERY_SECRET_KEY` | 실행할 때마다 무작위 | 로그인 쿠키 서명 키. 고정하지 않으면 재시작할 때 로그아웃됨 |
| `BAKERY_DB_PATH` | `bakery/bakery.db` | SQLite 파일 위치 |
| `BAKERY_TZ` | `Asia/Seoul` | 가게 시간대 |
| `BAKERY_OPEN` / `BAKERY_CLOSE` | `08:00` / `20:00` | 영업시간. 마지막 픽업 시간은 마감 30분 전 |

## 규칙

- 픽업 시간은 30분 단위이고, 지금부터 30분 이후 ~ 7일 뒤(일주일)까지 고를 수 있습니다.
- 빵 한 종류당 최대 50개. 재고 한도는 없습니다.
- 같은 연락처(뒷자리)로는 10분 안에 최대 3건까지 예약할 수 있습니다.
- 예약 상태: 대기 → 준비완료 → 수령완료 / 취소.
- 사장님 화면은 처음에 **오늘** 날짜를 열고, 아직 찾아가지 않은 예약(대기·준비완료)과 그 빵 합계만 먼저 보여 줍니다. 수령완료·취소된 예약은 아래 "끝난 예약"을 눌러야 펼쳐집니다.

## 테스트

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```
