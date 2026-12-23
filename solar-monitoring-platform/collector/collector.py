"""현장 수집 프로그램: 인버터(RS485 Modbus RTU 또는 Modbus TCP) 값을 읽어 서버로 보냅니다.

- 정해진 주기(기본 5분)마다 모든 인버터를 읽습니다.
- 읽은 값은 먼저 로컬 SQLite(buffer.db)에 저장하고, 서버로 보낸 뒤 '보냄' 표시를 합니다.
  통신이 끊겨도 값이 쌓였다가 연결되면 한꺼번에 보내므로 데이터가 사라지지 않습니다.
사용법: python collector.py config.yaml   (한 번만 읽기: --once)
"""
import argparse, json, logging, os, sqlite3, sys, time
from datetime import datetime, timezone

import httpx, yaml
from pymodbus.client import ModbusSerialClient, ModbusTcpClient

sys.path.insert(0, os.path.dirname(__file__))
from regmap import blocks, decode, load_map, SIZES  # noqa: E402

log = logging.getLogger("collector")


def open_buffer(path):
    db = sqlite3.connect(path)
    db.execute("create table if not exists q(id integer primary key, body text, sent integer default 0)")
    return db


def make_client(link):
    if link["type"] == "tcp":
        return ModbusTcpClient(link["host"], port=link.get("port", 502), timeout=link.get("timeout", 3))
    return ModbusSerialClient(port=link["port"], baudrate=link.get("baudrate", 9600), parity=link.get("parity", "N"),
                              stopbits=link.get("stopbits", 1), bytesize=8, timeout=link.get("timeout", 3))


def read_inverter(client, inv, rmap):
    vals = {}
    for table, start, count, fields in blocks(rmap):
        fn = client.read_input_registers if table == "input" else client.read_holding_registers
        rr = fn(start, count=count, device_id=inv["device_id"])
        if rr.isError():
            raise IOError(f"{inv['id']} 읽기 실패: {rr}")
        regs = rr.registers
        for f in fields:
            off = f["address"] - start
            raw = decode(regs[off:off + SIZES[f["type"]]], f["type"], rmap["word_order"])
            vals[f["name"]] = round(raw * f["scale"], 4)
    return vals


def collect_once(cfg, maps, buf):
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for link in cfg["links"]:
        client = make_client(link)
        connected = client.connect()
        for inv in link["inverters"]:
            rec = {"plant_id": cfg["plant_id"], "inverter_id": inv["id"], "ts": ts, "ok": True, "values": {}}
            try:
                if not connected:
                    raise IOError("통신 연결 실패")
                rec["values"] = read_inverter(client, inv, maps[inv.get("map", link.get("map"))])
            except Exception as e:  # 한 대가 실패해도 나머지는 계속 읽음
                rec["ok"], rec["error"] = False, str(e)[:200]
                log.warning("읽기 실패 %s: %s", inv["id"], e)
            buf.execute("insert into q(body) values(?)", (json.dumps(rec, ensure_ascii=False),))
        client.close()
    buf.commit()


def flush(cfg, buf, http):
    rows = buf.execute("select id, body from q where sent=0 order by id limit 500").fetchall()
    if not rows:
        return 0
    payload = {"readings": [json.loads(b) for _, b in rows]}
    r = http.post(cfg["server"]["url"].rstrip("/") + "/api/ingest", json=payload,
                  headers={"X-API-Key": os.environ.get("INGEST_API_KEY", cfg["server"].get("api_key", ""))})
    r.raise_for_status()
    buf.executemany("update q set sent=1 where id=?", [(i,) for i, _ in rows])
    buf.execute("delete from q where sent=1 and id < (select max(id) - 20000 from q)")  # 오래된 기록 정리
    buf.commit()
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config"); ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open(a.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    base = os.path.dirname(os.path.abspath(a.config))
    maps = {k: load_map(os.path.join(base, v)) for k, v in cfg["maps"].items()}
    buf = open_buffer(os.path.join(base, cfg.get("buffer", "buffer.db")))
    http = httpx.Client(timeout=20)
    while True:
        t0 = time.time()
        collect_once(cfg, maps, buf)
        try:
            while flush(cfg, buf, http) == 500:
                pass
        except Exception as e:
            log.warning("서버 전송 실패 (다음 주기에 다시 보냄): %s", e)
        if a.once:
            break
        time.sleep(max(5, cfg.get("interval_sec", 300) - (time.time() - t0)))


if __name__ == "__main__":
    main()
