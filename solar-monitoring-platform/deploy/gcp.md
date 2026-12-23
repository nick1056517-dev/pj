# 구글 클라우드에 서버 올리기

가장 단순하고 싼 방법: **Compute Engine VM 1대 + Docker**. 데이터는 VM 디스크의 SQLite 파일에 저장합니다.
(발전소가 수백 곳으로 늘면 Cloud SQL(PostgreSQL)로 옮기는 것을 검토합니다.)

## 대표가 할 일 (계정·결제)
1. https://console.cloud.google.com 에 가입하고 결제 카드 등록 (신규 가입 무료 크레딧은 가입 시 조건 확인)
2. 새 프로젝트 만들기 (예: haessal-monitoring)
3. **결제 → 예산 및 알림**에서 월 예산(예: 3만 원)과 알림 메일 설정
4. **Compute Engine → VM 인스턴스 만들기**
   - 리전: asia-northeast3 (서울)
   - 머신: e2-small (시연 단계, 나중에 키울 수 있음)
   - 부팅 디스크: Ubuntu 24.04 LTS, 20GB
   - 방화벽: HTTP·HTTPS 트래픽 허용 체크
5. VM 목록의 **SSH** 버튼을 눌러 터미널 열기

## SSH 터미널에서 (그대로 복사해 실행)
```bash
sudo apt-get update && sudo apt-get install -y docker.io git
git clone https://github.com/nick1056517-dev/pj.git
cd pj/solar-monitoring-platform/server
sudo docker build -t haessal-mon .
```
비밀 키 만들기 (출력된 두 줄을 메모장에 따로 보관, 누구에게도 공유하지 않기):
```bash
echo "INGEST_API_KEY=$(openssl rand -hex 24)"; echo "ADMIN_API_KEY=$(openssl rand -hex 24)"
```
서버 실행 (키 두 개를 위에서 만든 값으로 바꿔서):
```bash
sudo docker run -d --restart=always --name mon -p 80:8000 -v /var/lib/haessal:/data \
  -e INGEST_API_KEY=위에서만든값1 -e ADMIN_API_KEY=위에서만든값2 haessal-mon
```
확인: 브라우저에서 `http://VM외부IP/healthz` → `{"ok":true}`

## 다음 단계
- 도메인 연결 + HTTPS: 도메인을 사면 Caddy 같은 프록시로 무료 인증서를 붙입니다 (안내는 Claude에게 요청).
- 고객이 화면을 볼 때 비밀번호처럼 쓰려면 `-e VIEW_TOKEN=...` 을 넣고 `http://주소/?token=...` 으로 접속합니다.
- 백업: VM 디스크 스냅샷 일정(매일)을 콘솔에서 설정합니다.
