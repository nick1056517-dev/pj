"""SQLite 저장소. 서버 한 대(구글 클라우드 VM)에서 디스크 파일 하나로 운영합니다."""
import os, sqlite3, threading

SCHEMA = """
create table if not exists plants(id text primary key, name text, capacity_kw real, region text, created text);
create table if not exists inverters(plant_id text, inverter_id text, rated_kw real, primary key(plant_id, inverter_id));
create table if not exists readings(plant_id text, inverter_id text, ts text, ok integer, error text,
  ac_power_w real, daily_kwh real, total_kwh real, pv_v real, pv_a real, temp_c real, status integer, fault integer,
  primary key(plant_id, inverter_id, ts));
create index if not exists readings_ts on readings(plant_id, ts);
create table if not exists alarms(id integer primary key, plant_id text, inverter_id text, kind text, level text,
  message text, opened text, closed text, acked integer default 0);
create index if not exists alarms_open on alarms(plant_id, closed);
"""
FIELDS = ["ac_power_w", "daily_kwh", "total_kwh", "pv_v", "pv_a", "temp_c", "status", "fault"]


class DB:
    def __init__(self, path=None):
        self.path = path or os.environ.get("DB_PATH", "monitoring.db")
        self.lock = threading.Lock()
        self.cx = sqlite3.connect(self.path, check_same_thread=False)
        self.cx.row_factory = sqlite3.Row
        self.cx.execute("pragma journal_mode=wal")
        self.cx.executescript(SCHEMA)

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.cx.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with self.lock:
            cur = self.cx.execute(sql, args); self.cx.commit(); return cur.lastrowid

    def many(self, sql, rows):
        with self.lock:
            self.cx.executemany(sql, rows); self.cx.commit()
