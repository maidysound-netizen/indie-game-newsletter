# 인디 게임 개발자 뉴스레터 에이전트

나는 인디 게임 개발자에게 엔진 업데이트·게임잼·플랫폼 정책 소식을 매일 아침 보낸다.
독자는 이 소식을 보고 오늘 작업에 반영할지 정할 수 있다.

매일 07:30(KST) GitHub Actions가 RSS 3곳에서 하루치 새 글을 모아 3~5건을 고르고,
AI가 한국어로 요약한 뒤 검수를 거쳐 **카드뉴스 이미지**로 Discord 채널에 보낸다.
새 글이 없는 날은 "오늘은 새 소식이 없어요" 카드 1장을 보내고, 그날 이미 발행했으면 늦게 도는 예약 실행은 건너뛴다.

- **보고서(제출물): [REPORT.md](REPORT.md)** — 분야와 독자, 소스 채택표, 선별 방법, 구조도, 실행 기록, 회고
- **발표 자료: [docs/presentation.pptx](docs/presentation.pptx)** — 10장, 키노트·파워포인트로 열림 (발표자 노트에 대본)
- 코드: [newsletter.py](newsletter.py) (LangGraph) · 카드 이미지: [make_cards.py](make_cards.py)
- 자동 실행: [.github/workflows/daily-discord.yml](.github/workflows/daily-discord.yml) (매일 07:30 KST)

![실제 발행한 카드뉴스](docs/discord_cards_2026-12-21.png)

## 실행

```bash
pip install -r requirements.txt

# 보내지 않고 결과만 확인 (키 없이 가능)
DRY_RUN=1 python newsletter.py

# 검수가 틀린 요약을 잡는지 테스트
python newsletter.py --self-test-verify

# 실제 발행 (Discord 카드뉴스 전송 + Threads용 글 생성)
OPENAI_API_KEY=... DISCORD_WEBHOOK_URL=... python newsletter.py
```

- `OPENAI_API_KEY`가 있으면 LLM이 한국어 브리핑 작성과 검수 판정을 맡고,
  없으면 추출식 요약으로 동작합니다.
- 발행 단계는 Discord 카드 전송과 함께, Threads에 그대로 올릴 수 있는
  글 체인(각 500자 이내)을 `out/threads_post.txt`에 만듭니다.
- 키와 웹훅 주소는 환경변수로만 받습니다. 저장소에 올리지 마세요.
- `.env.example`을 `.env`로 복사해 값을 넣으면 실행할 때 자동으로 읽습니다
  (이미 설정된 환경변수가 우선). 값 앞뒤의 공백·따옴표·줄바꿈은 벗겨냅니다.

### 401 Unauthorized가 나올 때

- 로그에 `OpenAI가 키를 거부함 (401)`이 찍히면 `OPENAI_API_KEY`가 틀렸거나 폐기된 키입니다.
  이 경우 실행은 멈추지 않고 추출식 요약으로 계속 진행합니다.
  [API 키 페이지](https://platform.openai.com/api-keys)에서 새 키를 받아 넣으세요.
- `Discord가 웹훅을 거부함 (401)`이면 웹훅이 삭제됐거나 주소가 잘린 것입니다.
  채널 설정 > 연동 > 웹후크에서 주소를 다시 복사하세요.

## 구조

LangGraph `StateGraph` 노드 그래프:
`collect → select → report → verify (→ rewrite → verify) → publish`.
뽑힌 기사가 없으면 select에서 바로 publish로 가고, 검수 불합격 건은 rewrite 노드에서 한 번 다시 쓴다.
`python newsletter.py --graph`로 그래프 구조를 출력할 수 있다.
자세한 설계와 실행 기록은 [REPORT.md](REPORT.md)를 보세요.
