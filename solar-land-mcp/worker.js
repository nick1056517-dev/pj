// 태양광 토지정보 — VWorld(국가공간정보) 토지 정보를 조회하는 원격 MCP 서버 (Cloudflare Workers)
//
// 도구: land_lookup({ address }) → 지목, 면적, 용도지역, 지형, 공시지가, 토지이용 규제
//
// 환경 변수 (Cloudflare 대시보드 → Worker → 설정 → 변수 및 비밀):
//   VWORLD_KEY  (비밀)  브이월드 오픈API 인증키
//   VWORLD_DOMAIN       인증키를 발급받을 때 등록한 서비스 URL (예: https://example.com). 비워도 됨
//   PATH_TOKEN  (비밀)  주소를 아무나 쓰지 못하게 하는 임의의 긴 문자열. 커넥터 URL은 https://<worker>/mcp/<PATH_TOKEN>

const SERVER = { name: '태양광 토지정보', version: '1.0.0' };

const TOOLS = [{
  name: 'land_lookup',
  title: '필지 토지 정보 조회',
  description: '한국 주소(지번 또는 도로명)로 필지의 지목, 토지 면적(㎡), 용도지역, 지형(높이·형상), 공시지가, 토지이용 규제(농업진흥구역 등)를 국가공간정보(VWorld)에서 조회합니다.',
  inputSchema: {
    type: 'object',
    properties: {
      address: { type: 'string', description: '조회할 주소. 예: 경상북도 의성군 의성읍 중리리 123' },
      pnu: { type: 'string', description: '19자리 필지고유번호. 알면 address 대신 사용' },
    },
  },
}];

const PROVINCES = [
  ['서울', '서울'], ['부산', '대구·울산·부산'], ['대구', '대구·울산·부산'], ['울산', '대구·울산·부산'], ['인천', '인천'],
  ['광주', '광주'], ['대전', '세종·대전'], ['세종', '세종·대전'], ['경기', '경기'], ['강원', '강원'],
  ['충청북', '충북'], ['충북', '충북'], ['충청남', '충남'], ['충남', '충남'], ['전라북', '전북'], ['전북', '전북'],
  ['전라남', '전남'], ['전남', '전남'], ['경상북', '경북'], ['경북', '경북'], ['경상남', '경남'], ['경남', '경남'], ['제주', '제주'],
];

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const want = env.PATH_TOKEN ? `/mcp/${env.PATH_TOKEN}` : '/mcp';
    if (url.pathname === '/' || url.pathname === '/health') return new Response('ok');
    if (url.pathname !== want) return new Response('not found', { status: 404 });
    if (req.method === 'GET') return new Response('Method Not Allowed', { status: 405, headers: { Allow: 'POST' } });
    if (req.method === 'DELETE') return new Response(null, { status: 204 });
    if (req.method !== 'POST') return new Response('Method Not Allowed', { status: 405 });

    let msg;
    try { msg = await req.json(); } catch { return rpcErr(null, -32700, 'Parse error'); }
    if (Array.isArray(msg)) {
      const out = (await Promise.all(msg.map(m => handle(m, env)))).filter(Boolean);
      return out.length ? json(out) : new Response(null, { status: 202 });
    }
    const res = await handle(msg, env);
    return res ? json(res) : new Response(null, { status: 202 });
  },
};

async function handle(m, env) {
  const { id, method, params } = m || {};
  if (id === undefined || id === null) return null; // 알림(notification)은 응답 없음
  try {
    switch (method) {
      case 'initialize':
        return ok(id, {
          protocolVersion: params?.protocolVersion || '2025-06-18',
          capabilities: { tools: { listChanged: false } },
          serverInfo: SERVER,
          instructions: '한국 필지의 토지 정보를 조회합니다. land_lookup에 주소를 넣으세요.',
        });
      case 'ping': return ok(id, {});
      case 'tools/list': return ok(id, { tools: TOOLS });
      case 'tools/call': {
        if (params?.name !== 'land_lookup') return err(id, -32602, `unknown tool: ${params?.name}`);
        const data = await landLookup(params.arguments || {}, env);
        return ok(id, {
          content: [{ type: 'text', text: JSON.stringify(data) }],
          structuredContent: data,
          isError: !data.ok,
        });
      }
      default: return err(id, -32601, `Method not found: ${method}`);
    }
  } catch (e) {
    return err(id, -32603, String(e?.message || e));
  }
}

// ---------- VWorld 조회 ----------
async function landLookup({ address, pnu }, env) {
  const key = env.VWORLD_KEY;
  const steps = [];
  if (!key) return { ok: false, error: 'VWORLD_KEY가 설정되지 않았습니다.' };
  const dom = env.VWORLD_DOMAIN ? `&domain=${encodeURIComponent(env.VWORLD_DOMAIN)}` : '';
  address = String(address || '').trim();
  let refined = address, point = null, jibun = null;

  if (!pnu) {
    if (!address) return { ok: false, error: '주소를 입력하세요.' };
    // 1) 주소 → 좌표 (지번 먼저, 안 되면 도로명)
    for (const type of ['PARCEL', 'ROAD']) {
      const g = await getJSON(`https://api.vworld.kr/req/address?service=address&request=getcoord&version=2.0&crs=epsg:4326&format=json&refine=true&simple=false&type=${type}&address=${encodeURIComponent(address)}&key=${key}${dom}`, steps, `geocode_${type}`);
      if (g?.response?.status === 'OK' && g.response.result?.point) {
        point = g.response.result.point;
        refined = g.response.refined?.text || address;
        break;
      }
    }
    if (!point) return { ok: false, error: '주소를 좌표로 바꾸지 못했습니다. 지번까지 정확히 입력했는지 확인하세요.', steps };
    // 2) 좌표 → 필지(PNU) : 연속지적도
    const d = await getJSON(`https://api.vworld.kr/req/data?service=data&request=GetFeature&data=LP_PA_CBND_BUBUN&format=json&crs=EPSG:4326&geometry=false&attribute=true&size=1&geomFilter=POINT(${point.x}%20${point.y})&key=${key}${dom}`, steps, 'parcel');
    const f = d?.response?.result?.featureCollection?.features?.[0]?.properties;
    if (!f?.pnu) return { ok: false, error: '그 위치의 필지를 찾지 못했습니다.', address_refined: refined, steps };
    pnu = f.pnu; jibun = f.jibun || null;
    if (f.addr) refined = f.addr;
  }

  // 3) 토지특성 (면적·지목·용도지역·지형·공시지가)
  const lc = await getJSON(`https://api.vworld.kr/ned/data/getLandCharacteristics?pnu=${pnu}&format=json&numOfRows=20&pageNo=1&key=${key}${dom}`, steps, 'characteristics');
  const rows = findFields(lc);
  const latest = rows.sort((a, b) => (+b.stdrYear || 0) - (+a.stdrYear || 0))[0] || null;

  // 4) 토지이용계획 (농업진흥구역, 보전산지 등)
  const lu = await getJSON(`https://api.vworld.kr/ned/data/getLandUseAttr?pnu=${pnu}&format=json&numOfRows=100&pageNo=1&key=${key}${dom}`, steps, 'land_use');
  const regs = [...new Set(findFields(lu).map(r => r.prposAreaDstrcCodeNm).filter(Boolean))];

  const jimokFromJibun = jibun ? (String(jibun).match(/[가-힣]+$/) || [null])[0] : null;
  const out = {
    ok: !!latest || !!jimokFromJibun,
    source: 'VWorld 국가공간정보 (토지특성·토지이용계획·연속지적도)',
    address_input: address || null,
    address_refined: refined,
    province: provinceOf(refined),
    pnu,
    mountain_lot: pnu?.charAt(10) === '2',
    jimok: latest?.lndcgrCodeNm || jimokFromJibun,
    area_m2: latest ? toNum(latest.lndpclAr) : null,
    zoning: latest?.prposArea1Nm || null,
    zoning2: latest?.prposArea2Nm || null,
    land_use_situation: latest?.ladUseSittnNm || null,
    terrain_height: latest?.tpgrphHgCodeNm || null,
    terrain_shape: latest?.tpgrphFrmCodeNm || null,
    road_side: latest?.roadSideCodeNm || null,
    official_price_won_per_m2: latest ? toNum(latest.pblntfPclnd) : null,
    data_year: latest?.stdrYear || null,
    regulations: regs,
  };
  if (!out.ok) { out.error = '토지특성 자료를 받지 못했습니다.'; out.steps = steps; }
  return out;
}

async function getJSON(u, steps, label) {
  try {
    const r = await fetch(u, { headers: { Accept: 'application/json' } });
    const t = await r.text();
    steps.push({ step: label, http: r.status });
    try { return JSON.parse(t); } catch { steps.push({ step: label, note: t.slice(0, 200) }); return null; }
  } catch (e) {
    steps.push({ step: label, error: String(e?.message || e) });
    return null;
  }
}

// VWorld NED 응답에서 레코드 배열(field)을 찾아 꺼냄
function findFields(o) {
  if (!o || typeof o !== 'object') return [];
  if (Array.isArray(o.field)) return o.field;
  if (o.field && typeof o.field === 'object') return [o.field];
  for (const v of Object.values(o)) { const f = findFields(v); if (f.length) return f; }
  return [];
}
const toNum = v => { const n = parseFloat(String(v ?? '').replace(/,/g, '')); return isFinite(n) ? n : null; };
const provinceOf = a => (PROVINCES.find(([k]) => String(a || '').trim().startsWith(k)) || [null, null])[1];

const json = b => new Response(JSON.stringify(b), { headers: { 'Content-Type': 'application/json; charset=utf-8' } });
const ok = (id, result) => ({ jsonrpc: '2.0', id, result });
const err = (id, code, message) => ({ jsonrpc: '2.0', id, error: { code, message } });
const rpcErr = (id, code, message) => json(err(id, code, message));
