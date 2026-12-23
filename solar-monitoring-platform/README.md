# 햇살발전 발전소 모니터링 플랫폼 (1차 버전)

인버터 값을 현장에서 읽어 서버로 보내고, 서버가 저장·알람 판단을 하고, 화면으로 보여 주는 프로그램입니다.

```
인버터 ──RS485/Modbus──▶ 수집 프로그램(collector) ──HTTPS──▶ 서버(server) ──▶ 모니터링 화면
                         (현장 소형 PC·게이트웨이)            (구글 클라우드 VM)
```

| 폴더 | 내용 |
|---|---|
| `collector/` | 현장 수집 프로그램. 5분마다 인버터를 읽고, 통신이 끊겨도 저장했다가 다시 보냄 |
| `register_maps/` | 인버터 레지스터 맵. **예시 파일만 있음** → 실제 인버터 제조사 문서로 새로 만들어야 함 |
| `server/` | 서버(API·알람·화면). `Dockerfile` 포함 |
| `simulator/` | 인버터 시뮬레이터. 실제 인버터 없이 시험할 때 사용 (고장·발전 저하 흉내 가능) |
| `tests/` | 시뮬레이터→수집→서버→알람 끝에서 끝까지 시험 |
| `deploy/gcp.md` | 구글 클라우드 설치 순서 |

## 알람 규칙
| 종류 | 조건 | 등급 |
|---|---|---|
| 고장 | 인버터 고장 코드 ≠ 0 | 긴급 |
| 통신 이상 | 인버터를 읽지 못함 | 주의 |
| 통신 끊김 | 낮(06~19시)에 20분 넘게 값이 안 들어옴 | 주의 |
| 발전 저하 | 10~15시, 같은 발전소 다른 인버터 평균의 70% 미만 | 주의 |

조건이 풀리면 자동으로 닫힙니다. `ALERT_WEBHOOK_URL`을 넣으면 알람을 JSON으로 보냅니다(문자·카카오 알림 업체 연동용).

## 내 컴퓨터에서 시험해 보기
```bash
pip install -r server/requirements.txt -r collector/requirements.txt pytest
python -m pytest -q tests
```
화면까지 보려면 터미널 3개에서:
```bash
python simulator/inverter_sim.py --hour 12 --fault 3 --low 4
cd server && INGEST_API_KEY=test ADMIN_API_KEY=admin uvicorn app:app --port 8000
cd collector && cp config.example.yaml config.yaml && INGEST_API_KEY=test python collector.py config.yaml
```
브라우저에서 http://127.0.0.1:8000

## 아직 안 된 것 (현장 연결 후 할 일)
- 실제 인버터 레지스터 맵 작성과 값 검증 (제조사 문서 필요)
- 정품 로거를 쓰는 경우, 로거가 우리 서버로 보내는 방식(Modbus TCP·MQTT·API)에 맞춘 수신부 추가
- HTTPS·도메인, 고객별 로그인, 문자·카카오 알림 업체 연동, 일사량(기상) 데이터 연동, 월간 보고서 자동 생성
- 에너지공단 REMS 연계는 요건 확인 후 별도 개발

## 보안
- 키·비밀번호는 코드나 GitHub에 넣지 말고 환경변수로만 넣습니다 (`.env.example` 참고, `.env`는 올리지 않음).
- 수집 장치는 `INGEST_API_KEY`, 발전소 등록은 `ADMIN_API_KEY`가 있어야 합니다.
