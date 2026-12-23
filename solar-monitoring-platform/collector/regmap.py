"""레지스터 맵(YAML)을 읽고, Modbus 레지스터 값을 실제 단위 값으로 바꿉니다."""
import yaml

SIZES = {"uint16": 1, "int16": 1, "uint32": 2, "int32": 2}


def load_map(path):
    with open(path, encoding="utf-8") as f:
        m = yaml.safe_load(f)
    for fld in m["fields"]:
        if fld["type"] not in SIZES:
            raise ValueError(f"지원하지 않는 형식: {fld['type']} ({fld['name']})")
        fld.setdefault("table", "input")
        fld.setdefault("scale", 1)
    m.setdefault("word_order", "big")
    return m


def decode(regs, typ, word_order="big"):
    if typ == "uint16":
        return regs[0]
    if typ == "int16":
        v = regs[0]
        return v - 0x10000 if v >= 0x8000 else v
    hi, lo = (regs[0], regs[1]) if word_order == "big" else (regs[1], regs[0])
    v = (hi << 16) | lo
    if typ == "int32" and v >= 0x80000000:
        v -= 0x100000000
    return v


def blocks(m):
    """연속된 주소를 묶어 읽기 횟수를 줄입니다. (table, start, count, [fields])"""
    out = []
    for table in ("input", "holding"):
        fs = sorted((f for f in m["fields"] if f["table"] == table), key=lambda f: f["address"])
        cur = None
        for f in fs:
            end = f["address"] + SIZES[f["type"]]
            if cur and f["address"] <= cur[1] + cur[2] and end - cur[1] <= 100:
                cur[2] = max(cur[2], end - cur[1]); cur[3].append(f)
            else:
                cur = [table, f["address"], end - f["address"], [f]]; out.append(cur)
    return out
