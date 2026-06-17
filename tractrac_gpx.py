#!/usr/bin/env python3
"""
TracTrac 보트 트랙 → GPX 추출 모듈.

사용법:
  # 1) 보트 목록 보기
  python3 tractrac_gpx.py list "<뷰어 또는 race.json URL>"

  # 2) 특정 보트를 GPX로 저장 (이름/약칭/번호/uuid 중 아무거나로 선택)
  python3 tractrac_gpx.py gpx "<URL>" "CAMARADES"
  python3 tractrac_gpx.py gpx "<URL>" "YACH X Random()" -o my.gpx
  python3 tractrac_gpx.py gpx "<URL>" 32 --utc          # uniqueId=32, 시간 UTC로

URL 은 뷰어 주소(...index.html?target=...) 또는 race .json 주소 둘 다 가능.
시간 기본값: 대만시간(UTC+8). --utc 또는 --tz <시간> 으로 변경.
"""
import sys, json, struct, datetime, argparse, ssl
from urllib.parse import urlparse, parse_qs
from urllib.request import Request, urlopen

REFERER = "https://live.tractrac.com/"   # 데이터 서버가 이 Referer 로 인증함


def _ssl_context():
    """macOS Python 인증서 문제 대응: certifi 있으면 사용, 없으면 미검증."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx


_SSL = _ssl_context()


# ----------------------------- 네트워크 -----------------------------
def _fetch(url, binary=False):
    req = Request(url, headers={"Referer": REFERER,
                                "User-Agent": "Mozilla/5.0 tractrac-gpx"})
    with urlopen(req, timeout=60, context=_SSL) as r:
        data = r.read()
    if data[:13] == b"Unauthorized:":
        raise RuntimeError(f"인증 실패(토큰/Referer): {url}\n  -> {data.decode(errors='replace')}")
    return data if binary else data.decode("utf-8")


def _race_url_from(url):
    """뷰어 URL 이면 target 파라미터에서 race.json URL 을 꺼낸다."""
    q = parse_qs(urlparse(url).query)
    if "target" in q:
        return q["target"][0]
    return url


def load_race(url):
    """race.json 을 받아 (race_dict, race_json_url) 반환."""
    race_url = _race_url_from(url)
    race = json.loads(_fetch(race_url))
    return race, race_url


# ----------------------------- 보트 목록 -----------------------------
def list_boats(race):
    """[{uuid,name,nameShort,uniqueId,color,classId}] 정렬해서 반환."""
    out = []
    for uuid, c in race.get("competitors", {}).items():
        out.append({
            "uuid": uuid,
            "name": c.get("name", ""),
            "nameShort": c.get("nameShort", ""),
            "uniqueId": c.get("uniqueId", ""),
            "color": c.get("color", ""),
            "classId": c.get("classId", ""),
        })
    out.sort(key=lambda x: (x["name"] or "").lower())
    return out


def find_boat(boats, selector):
    """selector(이름/약칭/uniqueId/uuid) 로 보트 1개를 찾는다. 모호하면 예외."""
    s = str(selector).strip()
    sl = s.lower()
    # 1순위: uuid 또는 uniqueId 정확히 일치
    exact = [b for b in boats if b["uuid"] == s or str(b["uniqueId"]) == s]
    # 2순위: name/nameShort 정확히 일치(대소문자 무시)
    if not exact:
        exact = [b for b in boats
                 if b["name"].lower() == sl or b["nameShort"].lower() == sl]
    # 3순위: 부분 일치
    if not exact:
        exact = [b for b in boats
                 if sl in b["name"].lower() or sl in b["nameShort"].lower()]
    if not exact:
        raise RuntimeError(f"'{selector}' 에 맞는 보트가 없습니다.")
    if len(exact) > 1:
        names = ", ".join(f"{b['name']}/{b['nameShort']}" for b in exact)
        raise RuntimeError(f"'{selector}' 가 여러 보트와 일치합니다: {names}")
    return exact[0]


# ----------------------------- .mtb 파서 -----------------------------
# (위치데이터 바이너리. 뷰어의 MultipleDataReader.worker 포맷을 역해독한 것.)
_TRUE_HEADING, _M, _RTK, _HACC, _DTL, _ISCLR, _MSGSZ = 1, 2, 4, 8, 16, 32, 64
_CP_RAW, _CP_SNAPPED, _CP_DIMS, _CP_SNAP_DIMS = 0x12, 0x13, 0x19, 0x1b


class _Reader:
    def __init__(s, buf): s.b = buf; s.o = 0
    def u8(s):  v = s.b[s.o]; s.o += 1; return v
    def i16(s): v = struct.unpack(">h", s.b[s.o:s.o+2])[0]; s.o += 2; return v
    def i32(s): v = struct.unpack(">i", s.b[s.o:s.o+4])[0]; s.o += 4; return v
    def u32(s): v = struct.unpack(">I", s.b[s.o:s.o+4])[0]; s.o += 4; return v
    def i64(s): c = s.b[s.o:s.o+8]; s.o += 8; return int.from_bytes(c[2:8], "big")
    def f32(s): v = struct.unpack(">f", s.b[s.o:s.o+4])[0]; s.o += 4; return v
    def f64(s): v = struct.unpack(">d", s.b[s.o:s.o+8])[0]; s.o += 8; return v
    def uuid(s):
        h = s.b[s.o:s.o+16].hex(); s.o += 16
        return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
    def skip(s, n): s.o += n


def _read_position(r, ts, snapped, dims):
    ptype = -1
    if dims:
        ptype = r.u8()
    lon = r.i32() / 1e7
    lat = r.i32() / 1e7
    height = r.f32()
    speed = r.i16() / 10.0
    direction = r.i16() / 10.0
    if not dims:
        if snapped:
            r.f64()
    else:
        consumed = 0
        if ptype & _TRUE_HEADING: r.i16(); consumed += 2
        if ptype & _M:            r.f64(); consumed += 8
        if ptype & _RTK:          r.u8();  consumed += 1
        if ptype & _HACC:         r.i32(); consumed += 4
        if ptype & _DTL:          r.f64(); consumed += 8
        if ptype & _ISCLR:        r.u8();  consumed += 1
        msgsize = 0
        if ptype & _MSGSZ:        msgsize = r.i16(); consumed += 2
        if msgsize > 0 and msgsize - consumed > 0:
            r.skip(msgsize - consumed)
    return lat, lon, height, speed, direction, ts


def _read_competitor_positions(r, current_size, snapped, dims, target_uuid, out):
    budget = current_size - 0x24
    o0 = r.o; r.skip(32); budget -= (r.o - o0)
    while budget > 0:
        o0 = r.o
        r.i32()                       # record length(무시)
        flag = r.u8()
        if flag in (1, 3): r.i32()    # 보조 타임스탬프
        else:              r.i64()
        if flag in (2, 3): ts = (r.i32() + 0x80000000) * 1000
        else:              ts = r.i64()
        uuid = r.uuid()
        lat, lon, h, sp, di, _ = _read_position(r, ts, snapped, dims)
        budget -= (r.o - o0)
        if uuid == target_uuid:
            out.append((ts, lat, lon, sp, di, h))


def parse_track(mtb_bytes, target_uuid):
    """.mtb 바이너리에서 target 보트의 (ts_ms,lat,lon,speed,dir,height) 목록 반환."""
    r = _Reader(mtb_bytes); N = len(mtb_bytes)
    out = []
    while r.o + 8 <= N:
        block_start = r.o
        current_size = r.u32()
        btype = r.u32()
        payload_end = block_start + 8 + current_size
        if btype == 6:  # RACE_SEQUENCE_TYPE
            r.uuid(); r.uuid()
            subtype = r.i32()
            if subtype == _CP_RAW:
                _read_competitor_positions(r, current_size, False, False, target_uuid, out)
            elif subtype == _CP_DIMS:
                _read_competitor_positions(r, current_size, False, True, target_uuid, out)
            elif subtype == _CP_SNAPPED:
                _read_competitor_positions(r, current_size, True, False, target_uuid, out)
            elif subtype == _CP_SNAP_DIMS:
                _read_competitor_positions(r, current_size, False, True, target_uuid, out)
        r.o = payload_end   # 블록 단위로 항상 재동기화
    # 시간순 정렬 + 중복 타임스탬프 제거
    out.sort(key=lambda x: x[0])
    dedup = []; last = None
    for rec in out:
        if rec[0] != last:
            dedup.append(rec); last = rec[0]
    return dedup


# ----------------------------- GPX -----------------------------
def _iso(ms, tz):
    return datetime.datetime.fromtimestamp(ms/1000, tz).isoformat(timespec="milliseconds")


def build_gpx(track, name, tz):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="tractrac-gpx" '
        'xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.topografix.com/GPX/1/1 '
        'http://www.topografix.com/GPX/1/1/gpx.xsd">',
        f'  <metadata><name>{_xml(name)}</name><time>{_iso(track[0][0], tz)}</time></metadata>',
        f'  <trk><name>{_xml(name)}</name><trkseg>',
    ]
    for ts, lat, lon, sp, di, h in track:
        lines.append(f'    <trkpt lat="{lat:.7f}" lon="{lon:.7f}">'
                     f'<ele>{h:.1f}</ele><time>{_iso(ts, tz)}</time></trkpt>')
    lines += ['  </trkseg></trk>', '</gpx>']
    return "\n".join(lines)


def _xml(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;").replace('"', "&quot;"))


def save_gpx(url, selector, out_path=None, tz_hours=8):
    """URL + 보트 선택자 → GPX 파일 저장. 저장 경로와 포인트 수 반환."""
    race, _ = load_race(url)
    boats = list_boats(race)
    boat = find_boat(boats, selector)

    stored = race.get("parameters", {}).get("stored-uri", {}).get("all")
    if not stored:
        raise RuntimeError("race.json 에 stored-uri/all (.mtb 경로)가 없습니다.")
    if stored.startswith("//"):
        stored = "https:" + stored

    mtb = _fetch(stored, binary=True)
    track = parse_track(mtb, boat["uuid"])
    if not track:
        raise RuntimeError(f"{boat['name']} 의 위치 데이터가 없습니다.")

    tz = datetime.timezone(datetime.timedelta(hours=tz_hours))
    label = boat["name"] or boat["nameShort"] or boat["uuid"]
    if boat["nameShort"] and boat["nameShort"] != boat["name"]:
        label = f"{boat['name']} ({boat['nameShort']})"
    gpx = build_gpx(track, label, tz)

    if out_path is None:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (boat["name"] or boat["uuid"]))
        out_path = f"{safe}.gpx"
    open(out_path, "w").write(gpx)
    return out_path, len(track), track


# ----------------------------- CLI -----------------------------
def _cmd_list(args):
    race, _ = load_race(args.url)
    boats = list_boats(race)
    print(f"보트 {len(boats)}척:")
    print(f"  {'name':24} {'nameShort':24} {'#':>4}  uuid")
    for b in boats:
        print(f"  {b['name'][:24]:24} {b['nameShort'][:24]:24} {str(b['uniqueId']):>4}  {b['uuid']}")


def _cmd_gpx(args):
    tz = 0 if args.utc else (args.tz if args.tz is not None else 8)
    out, n, track = save_gpx(args.url, args.boat, args.out, tz_hours=tz)
    t0 = _iso(track[0][0], datetime.timezone(datetime.timedelta(hours=tz)))
    t1 = _iso(track[-1][0], datetime.timezone(datetime.timedelta(hours=tz)))
    print(f"저장: {out}  ({n} 포인트)")
    print(f"시간: {t0} ~ {t1}  (UTC{tz:+d})")


def main():
    p = argparse.ArgumentParser(description="TracTrac 보트 트랙 → GPX")
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("list", help="보트 목록 출력")
    pl.add_argument("url")
    pl.set_defaults(func=_cmd_list)

    pg = sub.add_parser("gpx", help="보트 트랙을 GPX로 저장")
    pg.add_argument("url")
    pg.add_argument("boat", help="이름/약칭/번호/uuid")
    pg.add_argument("-o", "--out", help="출력 파일 경로")
    pg.add_argument("--tz", type=int, help="시간대 오프셋(시간). 기본 8(대만)")
    pg.add_argument("--utc", action="store_true", help="UTC로 저장")
    pg.set_defaults(func=_cmd_gpx)

    args = p.parse_args()
    try:
        args.func(args)
    except RuntimeError as e:
        print("오류:", e, file=sys.stderr); sys.exit(1)


if __name__ == "__main__":
    main()
