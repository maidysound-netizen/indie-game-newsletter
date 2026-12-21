# 인디 게임 개발자 뉴스레터 에이전트

나는 인디 게임 개발자에게 엔진 업데이트·게임잼·플랫폼 정책 소식을 매일 아침 보낸다.
독자는 이 소식을 보고 오늘 작업에 반영할지 정할 수 있다.

## 실행

```bash
pip install -r requirements.txt

# 보내지 않고 결과만 확인 (키 없이 가능)
DRY_RUN=1 python newsletter.py

# 검수가 틀린 요약을 잡는지 테스트
python newsletter.py --self-test-verify

# 실제 발행 (Discord 카드 전송 + Threads용 글 생성)
OPENAI_API_KEY=... DISCORD_WEBHOOK_URL=... python newsletter.py
```

- `OPENAI_API_KEY`가 있으면 LLM이 한국어 브리핑 작성과 검수 판정을 맡고,
  없으면 추출식 요약으로 동작합니다.
- 발행 단계는 Discord 카드 전송과 함께, Threads에 그대로 올릴 수 있는
  글 체인(각 500자 이내)을 `out/threads_post.txt`에 만듭니다.
- 키와 웹훅 주소는 환경변수로만 받습니다. 저장소에 올리지 마세요.

## 구조

`collect → select → report → verify → publish` 5단계.
자세한 설계와 실행 기록은 [REPORT.md](REPORT.md)를 보세요.
