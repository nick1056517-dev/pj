"""끝에서 끝까지 시험: 시뮬레이터 → 수집 프로그램 → 서버 → 알람.
실행: cd solar-monitoring-platform && python -m pytest -q tests
"""
import json, os, socket, sqlite3, subprocess, sys, time

import yaml
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "collector")); sys.path.insert(0, os.path.join(ROOT, "server"))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def test_pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "m.db"))
    monkeypatch.setenv("INGEST_API_KEY", "test-ingest"); monkeypatch.setenv("ADMIN_API_KEY", "test-admin")
    port = free_port()
    sim = subprocess.Popen([sys.executable, os.path.join(ROOT, "simulator", "inverter_sim.py"), "--port", str(port),
                            "--hour", "12", "--fault", "3", "--low", "4"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(3)
        import collector, alarms
        import app as server
        # 정오(한국시각)로 고정해 '발전 저하' 규칙이 동작하게 함
        cfg = {"plant_id": "demo", "links": [{"type": "tcp", "host": "127.0.0.1", "port": port, "map": "ex",
               "inverters": [{"id": f"INV-0{i}", "device_id": i} for i in range(1, 5)]}]}
        maps = {"ex": collector.load_map(os.path.join(ROOT, "register_maps", "example_inverter.yaml"))}
        buf = sqlite3.connect(":memory:"); buf.execute("create table q(id integer primary key, body text, sent integer default 0)")
        collector.collect_once(cfg, maps, buf)
        readings = [json.loads(b) for (b,) in buf.execute("select body from q")]
        for r in readings:
            r["ts"] = "2026-12-23T03:00:00+00:00"  # 12:00 KST
        c = TestClient(server.app)
        assert c.post("/api/ingest", json={"readings": readings}, headers={"X-API-Key": "wrong"}).status_code == 401
        assert c.put("/api/plants/demo", json={"name": "시험 발전소", "capacity_kw": 400,
                     "inverters": {f"INV-0{i}": 100 for i in range(1, 5)}}, headers={"X-API-Key": "test-admin"}).status_code == 200
        assert c.post("/api/ingest", json={"readings": readings}, headers={"X-API-Key": "test-ingest"}).json() == {"saved": 4}
        s = c.get("/api/plants/demo/summary").json()
        assert len(s["inverters"]) == 4 and s["now_kw"] > 150
        kinds = {(a["inverter_id"], a["kind"]) for a in c.get("/api/alarms?plant_id=demo").json()}
        assert ("INV-03", "고장") in kinds and ("INV-04", "발전 저하") in kinds
        assert not any(i in ("INV-01", "INV-02") for i, _ in kinds)
        # 다음 값에서 고장이 풀리면 알람이 닫히는지
        fixed = [dict(r, ts="2026-12-23T03:05:00+00:00", values=dict(r["values"], fault=0)) for r in readings if r["inverter_id"] == "INV-03"]
        c.post("/api/ingest", json={"readings": fixed}, headers={"X-API-Key": "test-ingest"})
        kinds2 = {(a["inverter_id"], a["kind"]) for a in c.get("/api/alarms?plant_id=demo").json()}
        assert ("INV-03", "고장") not in kinds2
        assert c.get("/").status_code == 200
    finally:
        sim.terminate()
