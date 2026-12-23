"""알람 규칙. 들어온 값과 시간을 보고 알람을 열고 닫습니다.

규칙 (값은 config로 바꿀 수 있게 상수로 둠)
- 고장: 인버터 고장 코드가 0이 아니면 '고장' (긴급)
- 통신 이상: 인버터를 읽지 못했으면 '통신 이상' (주의)
- 통신 끊김: 낮(06~19시)에 마지막 값이 STALE_MIN분보다 오래되면 '통신 끊김' (주의)
- 발전 저하: 10~15시에 같은 발전소 다른 인버터 평균(정격 대비) 대비 LOW_RATIO 미만이면 '발전 저하' (주의)
조건이 풀리면 알람을 자동으로 닫습니다(closed 시각 기록).
"""
import json, logging, os, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
STALE_MIN = 20
LOW_RATIO = 0.7
log = logging.getLogger("alarms")


def now_utc():
    return datetime.now(timezone.utc)


def notify(alarm):
    """알림 보내기. ALERT_WEBHOOK_URL이 있으면 JSON으로 보냄(문자·카카오 연동 업체 웹훅 등)."""
    url = os.environ.get("ALERT_WEBHOOK_URL")
    log.warning("알람 %s %s %s: %s", alarm["level"], alarm["plant_id"], alarm["inverter_id"], alarm["message"])
    if not url:
        return
    try:
        req = urllib.request.Request(url, data=json.dumps(alarm, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5)
    except Exception as e:
        log.error("알림 전송 실패: %s", e)


def set_alarm(db, plant, inv, kind, active, level="주의", message="", at=None):
    at = at or now_utc().isoformat(timespec="seconds")
    cur = db.q("select id from alarms where plant_id=? and inverter_id=? and kind=? and closed is null", (plant, inv, kind))
    if active and not cur:
        aid = db.x("insert into alarms(plant_id, inverter_id, kind, level, message, opened) values(?,?,?,?,?,?)",
                   (plant, inv, kind, level, message, at))
        notify({"id": aid, "plant_id": plant, "inverter_id": inv, "kind": kind, "level": level, "message": message, "opened": at})
    elif not active and cur:
        db.x("update alarms set closed=? where id=?", (at, cur[0]["id"]))


def on_readings(db, readings):
    """수집 값이 들어올 때 실행."""
    by_plant = {}
    for r in readings:
        v = r.get("values") or {}
        set_alarm(db, r["plant_id"], r["inverter_id"], "통신 이상", not r.get("ok", True), "주의",
                  f"인버터를 읽지 못했습니다: {r.get('error', '')}", r["ts"])
        if r.get("ok", True):
            f = int(v.get("fault") or 0)
            set_alarm(db, r["plant_id"], r["inverter_id"], "고장", f != 0, "긴급", f"인버터 고장 코드 {f}", r["ts"])
            set_alarm(db, r["plant_id"], r["inverter_id"], "통신 끊김", False, at=r["ts"])
            by_plant.setdefault((r["plant_id"], r["ts"]), []).append(r)
    for (plant, ts), rs in by_plant.items():
        hour = datetime.fromisoformat(ts).astimezone(KST).hour
        rated = {i["inverter_id"]: i["rated_kw"] or 0 for i in db.q("select inverter_id, rated_kw from inverters where plant_id=?", (plant,))}
        ratios = {}
        for r in rs:
            kw = rated.get(r["inverter_id"]) or 0
            if kw > 0 and int(r["values"].get("fault") or 0) == 0:
                ratios[r["inverter_id"]] = (r["values"].get("ac_power_w") or 0) / 1000 / kw
        for inv, ratio in ratios.items():
            peers = [x for k, x in ratios.items() if k != inv]
            ref = sum(peers) / len(peers) if peers else 0
            low = 10 <= hour < 15 and ref > 0.2 and ratio < ref * LOW_RATIO
            set_alarm(db, plant, inv, "발전 저하", low, "주의",
                      f"다른 인버터 평균의 {ratio / ref * 100:.0f}% 수준입니다" if ref else "", ts)


def check_stale(db):
    """1분마다 실행: 낮인데 값이 안 들어오는 인버터를 찾음."""
    now = now_utc()
    if not 6 <= now.astimezone(KST).hour < 19:
        return
    limit = (now - timedelta(minutes=STALE_MIN)).isoformat(timespec="seconds")
    for r in db.q("select plant_id, inverter_id, max(ts) last from readings group by plant_id, inverter_id"):
        set_alarm(db, r["plant_id"], r["inverter_id"], "통신 끊김", r["last"] < limit, "주의",
                  f"{STALE_MIN}분 넘게 값이 들어오지 않습니다 (마지막 {r['last']})")
