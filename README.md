# tractrac-gpx

TracTrac 레이스에서 원하는 보트의 항적을 **GPX 파일**로 뽑아내는 도구.

라이브 뷰어가 쓰는 위치 데이터(`.mtb` 바이너리)를 직접 받아서 디코딩한다.
별도 의존성 없이 **Python 3 표준 라이브러리만으로** 동작한다.
(인증서 검증 오류가 나는 환경에서 자동 처리되며, `certifi`가 설치돼 있으면 그걸 사용한다.)

---

## 사용법

### 1) 보트 목록 보기

```bash
python3 tractrac_gpx.py list "<뷰어 또는 race.json URL>"
```

`name(정식명) / nameShort(약칭) / 번호(uniqueId) / uuid` 를 출력한다.

예시 출력:
```
보트 13척:
  name                     nameShort                   #  uuid
  ARCTURUS+                ARCTURUS+                  35  166d9800-42b2-013f-caf8-342e996a9920
  CAMARADES                YACH X Random()            32  a3fdc640-42b1-013f-caf5-342e996a9920
  GLORY                    GLORY                      33  c3c7e4b0-42b1-013f-caf6-342e996a9920
  ...
```

### 2) 특정 보트를 GPX로 저장

```bash
python3 tractrac_gpx.py gpx "<URL>" "CAMARADES"             # 정식명으로
python3 tractrac_gpx.py gpx "<URL>" "YACH X Random()"       # 약칭으로
python3 tractrac_gpx.py gpx "<URL>" 32                      # 번호(uniqueId)로
python3 tractrac_gpx.py gpx "<URL>" a3fdc640-... -o out.gpx # uuid + 출력경로 지정
python3 tractrac_gpx.py gpx "<URL>" GLORY --utc            # 시간을 UTC로 (기본은 대만시간)
python3 tractrac_gpx.py gpx "<URL>" GLORY --tz 9           # 시간대 직접 지정(+9 등)
```

- **URL**: 뷰어 주소(`https://live.tractrac.com/viewer/index.html?target=...`)나
  race `.json` 주소 둘 다 가능.
- **보트 선택자**: 이름·약칭·번호·uuid 아무거나. 부분 일치도 되고,
  여러 보트와 겹치면 후보를 알려준다.
- **시간대**: 기본 **대만시간(UTC+8)**. `--utc` 또는 `--tz <시간>` 으로 변경.
- **출력 경로**: 생략하면 `<보트이름>.gpx` 로 저장.

---

## 파이썬에서 직접 호출

```python
from tractrac_gpx import load_race, list_boats, find_boat, save_gpx

URL = "https://live.tractrac.com/viewer/index.html?target=https://em.event3.tractrac.com/events/.../races/....json"

# 보트 목록
race, _ = load_race(URL)
for b in list_boats(race):
    print(b["name"], b["nameShort"], b["uuid"])

# GPX 저장 -> (저장경로, 포인트수, 트랙리스트) 반환
out_path, n, track = save_gpx(URL, "CAMARADES", out_path="camarades.gpx", tz_hours=8)
print(out_path, n)
```

`track` 의 각 원소: `(timestamp_ms, lat, lon, speed, direction, height)`

---

## 동작 원리 (간단)

1. 뷰어 URL이면 `target` 파라미터에서 race `.json` 주소를 꺼낸다.
2. race `.json` 을 받는다. (데이터 서버는 `Referer: https://live.tractrac.com/`
   헤더로 인증하므로 토큰/로그인 불필요 — 이 헤더를 자동으로 붙인다.)
3. `.json` 의 `parameters → stored-uri → all` 에서 위치데이터(`.mtb`) 주소를 얻는다.
4. `.mtb` 바이너리를 받아 블록 단위(`[size][type][payload]`)로 파싱,
   선택한 보트의 위경도·시간을 모아 GPX로 출력한다.

> 좌표/시간은 실제 값(위도≈25.1, 경도≈121.8 = 대만 지룽섬)으로 검증 완료.
