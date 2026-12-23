"""모니터링 서버 (FastAPI).

- POST /api/ingest         현장 수집 장치가 값을 보냄 (X-API-Key 필요)
- GET  /api/plants         발전소 목록
- PUT  /api/plants/{id}    발전소 이름·용량·인버터 정격 등록 (관리자 키 필요)
- GET  /api/plants/{id}/summary   현재 출력, 오늘 발전량, 인버터별 최신 값
- GET  /api/plants/{id}/series?date=YYYY-MM-DD   하루 출력 곡선 (5분 단위)
- GET  /api/plants/{id}/daily?days=30            일별 발전량
- GET  /api/alarms?plant_id=&state=open|all      알람 목록
- POST /api/alarms/{id}/ack                      알람 확인 처리
- GET  /                   모니터링 화면
환경변수: DB_PATH, INGEST_API_KEY(수집 장치용), ADMIN_API_KEY(관리용), VIEW_TOKEN(화면 접속용, 비우면 공개), ALERT_WEBHOOK_URL
"""
import asyncio, os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

import alarms
from alarms import KST
from db import DB, FIELDS

db = DB()
HERE = os.path.dirname(__file__)


@asynccontextmanager
async def lifespan(app):
    async def loop():
        while True:
            try:
                alarms.check_stale(db)
            except Exception as e:  # 감시 루프는 죽지 않게
                alarms.log.error("check_stale: %s", e)
            await asyncio.sleep(60)
    t = asyncio.create_task(loop())
    yield
    t.cancel()

app = FastAPI(title="햇살발전 모니터링 서버", lifespan=lifespan)


def need(key_env, given):
    want = os.environ.get(key_env, "")
    if not want:
        raise HTTPException(500, f"{key_env} 환경변수가 설정되지 않았습니다")
    if given != want:
        raise HTTPException(401, "인증 키가 맞지 않습니다")


def viewer(request: Request):
    tok = os.environ.get("VIEW_TOKEN", "")
    if tok and request.headers.get("X-View-Token") != tok and request.query_params.get("token") != tok:
        raise HTTPException(401, "접속 토큰이 필요합니다")


class Reading(BaseModel):
    plant_id: str
    inverter_id: str
    ts: str
    ok: bool = True
    error: str | None = None
    values: dict = {}


class Ingest(BaseModel):
    readings: list[Reading]


@app.post("/api/ingest")
def ingest(body: Ingest, x_api_key: str = Header(default="")):
    need("INGEST_API_KEY", x_api_key)
    rows, plants, invs = [], set(), set()
    for r in body.readings:
        datetime.fromisoformat(r.ts)  # 시각 형식 확인
        v = r.values
        rows.append((r.plant_id, r.inverter_id, r.ts, int(r.ok), r.error, *[v.get(f) for f in FIELDS]))
        plants.add(r.plant_id); invs.add((r.plant_id, r.inverter_id))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db.many("insert or ignore into plants(id, name, created) values(?,?,?)", [(p, p, now) for p in plants])
    db.many("insert or ignore into inverters(plant_id, inverter_id) values(?,?)", list(invs))
    db.many(f"insert or replace into readings(plant_id, inverter_id, ts, ok, error, {', '.join(FIELDS)}) values({', '.join('?' * (5 + len(FIELDS)))})", rows)
    alarms.on_readings(db, [r.model_dump() for r in body.readings])
    return {"saved": len(rows)}


class PlantIn(BaseModel):
    name: str | None = None
    capacity_kw: float | None = None
    region: str | None = None
    inverters: dict[str, float] | None = None  # {"INV-01": 100}


@app.put("/api/plants/{pid}")
def put_plant(pid: str, body: PlantIn, x_api_key: str = Header(default="")):
    need("ADMIN_API_KEY", x_api_key)
    db.x("insert or ignore into plants(id, name, created) values(?,?,?)", (pid, pid, datetime.now(timezone.utc).isoformat(timespec="seconds")))
    for k in ("name", "capacity_kw", "region"):
        if getattr(body, k) is not None:
            db.x(f"update plants set {k}=? where id=?", (getattr(body, k), pid))
    for inv, kw in (body.inverters or {}).items():
        db.x("insert into inverters(plant_id, inverter_id, rated_kw) values(?,?,?) on conflict do update set rated_kw=excluded.rated_kw", (pid, inv, kw))
    return {"ok": True}


@app.get("/api/plants")
def plants(request: Request):
    viewer(request)
    return db.q("select * from plants order by id")


def day_range(date):
    d = datetime.fromisoformat(date).replace(tzinfo=KST) if date else datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return d.astimezone(timezone.utc).isoformat(timespec="seconds"), (d + timedelta(days=1)).astimezone(timezone.utc).isoformat(timespec="seconds")


@app.get("/api/plants/{pid}/summary")
def summary(pid: str, request: Request):
    viewer(request)
    p = db.q("select * from plants where id=?", (pid,))
    if not p:
        raise HTTPException(404, "발전소가 없습니다")
    a, b = day_range(None)
    invs = db.q("""select i.inverter_id, i.rated_kw, r.* from inverters i left join readings r
        on r.plant_id=i.plant_id and r.inverter_id=i.inverter_id
        and r.ts=(select max(ts) from readings where plant_id=i.plant_id and inverter_id=i.inverter_id)
        where i.plant_id=? order by i.inverter_id""", (pid,))
    today = db.q("select inverter_id, max(daily_kwh) kwh from readings where plant_id=? and ts>=? and ts<? and ok=1 group by inverter_id", (pid, a, b))
    open_alarms = db.q("select count(*) n from alarms where plant_id=? and closed is null", (pid,))[0]["n"]
    return {"plant": p[0], "now_kw": round(sum((i["ac_power_w"] or 0) for i in invs) / 1000, 2),
            "today_kwh": round(sum(t["kwh"] or 0 for t in today), 1), "open_alarms": open_alarms,
            "last_ts": max((i["ts"] or "" for i in invs), default=""), "inverters": invs}


@app.get("/api/plants/{pid}/series")
def series(pid: str, request: Request, date: str | None = None):
    viewer(request)
    a, b = day_range(date)
    rows = db.q("select ts, sum(ac_power_w)/1000.0 kw from readings where plant_id=? and ts>=? and ts<? and ok=1 group by ts order by ts", (pid, a, b))
    return [{"ts": r["ts"], "kw": round(r["kw"] or 0, 2)} for r in rows]


@app.get("/api/plants/{pid}/daily")
def daily(pid: str, request: Request, days: int = Query(30, le=400)):
    viewer(request)
    since = (datetime.now(KST) - timedelta(days=days)).astimezone(timezone.utc).isoformat(timespec="seconds")
    rows = db.q("select ts, inverter_id, daily_kwh from readings where plant_id=? and ts>=? and ok=1", (pid, since))
    best = {}
    for r in rows:
        d = datetime.fromisoformat(r["ts"]).astimezone(KST).date().isoformat()
        k = (d, r["inverter_id"]); best[k] = max(best.get(k, 0), r["daily_kwh"] or 0)
    out = {}
    for (d, _), v in best.items():
        out[d] = out.get(d, 0) + v
    return [{"date": d, "kwh": round(v, 1)} for d, v in sorted(out.items())]


@app.get("/api/alarms")
def list_alarms(request: Request, plant_id: str | None = None, state: str = "open"):
    viewer(request)
    sql, args = "select * from alarms where 1=1", []
    if plant_id:
        sql += " and plant_id=?"; args.append(plant_id)
    if state == "open":
        sql += " and closed is null"
    return db.q(sql + " order by opened desc limit 200", args)


@app.post("/api/alarms/{aid}/ack")
def ack(aid: int, request: Request):
    viewer(request)
    db.x("update alarms set acked=1 where id=?", (aid,))
    return {"ok": True}


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "static", "index.html"))
