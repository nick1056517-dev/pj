"""인버터 시뮬레이터: 실제 인버터 없이 수집 프로그램과 서버를 시험하기 위한 Modbus TCP 서버.

register_maps/example_inverter.yaml 주소대로 값을 만듭니다.
- 하루 발전 곡선(해 뜨고 지는 사인 곡선)을 따라 출력이 움직입니다.
- --fault 3  : 3번 인버터를 고장(고장 코드 31) 상태로 만듭니다.
- --low 4    : 4번 인버터 출력을 60%로 떨어뜨립니다(발전 저하 시험).
- --hour 12  : 실제 시각 대신 이 시각인 것처럼 계산합니다(밤에 시험할 때).
사용법: python inverter_sim.py --port 5020 --count 4 --rated 100
"""
import argparse, asyncio, math, random
from datetime import datetime

from pymodbus.datastore import ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext
from pymodbus.server import StartAsyncTcpServer


def u32(v):
    v = int(v) & 0xFFFFFFFF
    return [v >> 16, v & 0xFFFF]


def frame(rated_kw, hour, k, fault, total):
    sun = max(0.0, math.sin(math.pi * (hour - 6) / 13)) if 6 < hour < 19 else 0.0
    p = 0 if fault else rated_kw * 1000 * 0.82 * sun * k * random.uniform(0.97, 1.03)
    day_kwh = rated_kw * 0.82 * k * 13 / math.pi * (1 - math.cos(math.pi * max(0, min(13, hour - 6)) / 13)) * (0 if fault else 1)
    pv_v = (650 + 60 * sun) if sun > 0 else 0
    pv_a = p / pv_v if pv_v else 0
    status = 2 if fault else (1 if p > 0 else 0)
    return u32(p) + u32(day_kwh * 10) + u32(total + day_kwh) + [int(pv_v * 10), int(pv_a * 100) & 0xFFFF,
            int((25 + 20 * sun) * 10), status, 31 if fault else 0]


async def updater(ctx, a):
    totals = {i: 120000 + i * 1000 for i in range(1, a.count + 1)}
    while True:
        now = datetime.now()
        hour = a.hour if a.hour is not None else now.hour + now.minute / 60
        for i in range(1, a.count + 1):
            k = 0.6 if i == a.low else 1.0
            ctx[i].setValues(4, 0, frame(a.rated, hour, k, i == a.fault, totals[i]))
        await asyncio.sleep(2)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5020); ap.add_argument("--count", type=int, default=4)
    ap.add_argument("--rated", type=float, default=100); ap.add_argument("--fault", type=int, default=0)
    ap.add_argument("--low", type=int, default=0); ap.add_argument("--hour", type=float, default=None)
    a = ap.parse_args()
    devices = {i: ModbusDeviceContext(ir=ModbusSequentialDataBlock(0, [0] * 32)) for i in range(1, a.count + 1)}
    ctx = ModbusServerContext(devices=devices, single=False)
    asyncio.create_task(updater(ctx, a))
    print(f"시뮬레이터 시작: 127.0.0.1:{a.port}, 인버터 {a.count}대")
    await StartAsyncTcpServer(context=ctx, address=("127.0.0.1", a.port))


if __name__ == "__main__":
    asyncio.run(main())
