# stage-report

에이전트가 워크플로의 한 단계를 마쳤을 때 사람이 읽고 다음 단계로 갈지 정할 단계 보고서를 만드는 Claude Code 스킬입니다. 입력(JSON)을 검사한 뒤 인쇄할 수 있는 HTML 한 파일로 만듭니다. [review-gates](https://github.com/studio-js/review-gates)의 정의 파일로 단계 표시줄을 그립니다. export 파일에서는 결정 선택지, 사람이 확인할 항목, 자동 검사 결과를 받아 사용합니다.

## 예시

| 예시 | 주요 수치 | 근거 파일 |
|---|---|---|
| LMS 개발 에이전트 키트 첫 실행의 실행 결과(`examples/lms-kit-first-run`) | 기능 23 / 23개 통과(QA(품질 검사) 추가 9개 포함), 배포한 사이트의 수용 테스트 83 / 83건(배포 직후 처음 실행했을 때는 82건), 347분, 추정 비용 47.7달러(실행 예산 150달러의 32%), 구현 반복 24 / 45회 | `runs/20261030-2130-data-bootcamp/state.json`, `REPORT.md`, `events.jsonl` |
| AI 뉴스 0917호의 선별(`examples/ai-news-0917-select`) | 수집 99건(직전 호 161건), 검증 통과 82 / 87개, 선정 3건, 사용자 지시로 1번 꼭지 교체 | `output/0917/02_windowed.json`, `03_verified.json`, `04_selected/lineup.json` |
| 교안 문체 검수 방식 비교의 3라운드(`examples/tone-method-round3`) | 채택 조건 9개 중 7개 통과, 고친 글의 문체 위반 9건 → 1건, 문체 독자가 표시한 고칠 곳 72곳 → 39곳, 글 1편에 사용한 토큰 약 82만 → 약 71만 | `orchestration/tone_unify_20261014/STATUS.md`, `RESULT.md`, `design.md` |

![LMS 키트 첫 실행의 실행 결과 단계 보고서](examples/lms-kit-first-run/report.png)

다른 두 예시의 화면은 `examples/ai-news-0917-select/report.png`, `examples/tone-method-round3/report.png` 입니다. 폴더마다 입력(`input.json`), review-gates export 파일(`gate.json`), HTML, Markdown 요약이 있습니다.

## 보고서 구성

| 순서 | 구역 | 보이는 것 |
|---|---|---|
| 0 | 머리 | 단계 표시줄(워크플로의 게이트와 현재 게이트), 단계 이름, 이 게이트에서 정하는 것 |
| 1 | 결론 | 무슨 일이 있었는지 두 문장 이내 |
| 2 | 사람이 정할 것 | 「승인하면 · 수정 요청하면 · 중단하면」과 그때 일어나는 일 |
| 3 | 사람이 확인할 것 | 항목마다 확인할 대상의 이름, 이번 실행의 값, 판단 기준과 할 일, 상태(확인 필요 · 이상 없음). 확인 필요가 먼저 |
| 4 | 결과 수치 | 「47.7 / 150달러 · 실행 예산의 32%」와 막대, 「9건 → 1건 · 옛 방식과 비교」처럼 값과 기준을 한 줄에 |
| 5 | 바뀐 것 | 만든 것과 고친 것 |
| 6 | 자동 검사 결과 | ✓ 통과, ✗ 실패, ○ 건너뜀 |
| 7 | 위험과 남은 문제 | 높음, 보통, 낮음 |
| 8 | 다음 단계 | 승인하면 할 일부터 |
| 9 | 근거 파일 | 번호를 매긴 목록. 본문에는 이 번호가 나옵니다 |
| 10 | 결정을 기록하는 명령 | 사람이 Claude Code 에서 직접 실행하는 명령 3줄 |

필수 키가 빠진 입력, 근거가 없는 확인 항목, 맞지 않는 수치의 기준값, review-gates 기록과 다른 자동 검사 결과가 있으면 `render_report.py` 는 보고서를 만들지 않습니다. 기준값이나 단위가 없는 수치, 제목 · 값 · 기준이 빠진 확인 항목, 본문의 파일 경로, 두 문장 넘는 결론, 60자 넘는 문장, 대시, 과장하는 말, 설명 없는 약어, 이 컴퓨터의 경로나 메일 주소, 토큰은 경고로 알립니다.

[korean-ai-tone](https://github.com/studio-js/korean-ai-tone) 스킬이 같은 폴더에 있으면 `render_report.py` 가 그 스킬의 검사기로 보고서의 글을 검사하고 걸린 문체 패턴을 경고로 알립니다. 검사기가 세지 못하는 표현은 실행 기록을 주지 않은 독자에게 보고서만 읽혀서 찾습니다(SKILL.md 「만드는 순서」 7번).

## 설치

```
git clone https://github.com/studio-js/stage-report.git ~/.claude/skills/stage-report
```

## 사용 방법

「중간 결과 보고서 만들어 줘」, 「단계 보고서」 같은 요청에 사용합니다. review-gates로 진행하는 워크플로에서는 단계를 마치고 제출하기 전에 실행합니다.

```
python3 ~/.claude/skills/review-gates/scripts/gate.py export select -o frag.json
python3 ~/.claude/skills/stage-report/scripts/render_report.py input.json --gate frag.json \
  --workflow ~/.claude/skills/review-gates/workflows/ai-news.toml -o report.html --md report.md
python3 ~/.claude/skills/stage-report/scripts/selftest.py    # 자체 시험 57개(예시 3개 포함)
```

`--workflow` 를 생략하면 단계 표시줄 없이 머리줄에 「게이트 2/4」만 표시됩니다. review-gates 없이 만드는 보고서는 `input.json` 하나로 만듭니다(`examples/tone-method-round3`).

## 파일 구성

| 경로 | 내용 |
|---|---|
| `SKILL.md` | 스킬 본문. 보고서 순서, 결과 수치 작성 방법, 만드는 순서, 글쓰기, 화면 디자인 |
| `scripts/render_report.py` | 입력 검사와 HTML, Markdown 만들기 |
| `scripts/selftest.py` | 자체 시험 |
| `schema.json` | 입력 형식(JSON Schema) |
| `examples/` | 실제 기록으로 만든 예시 3개와 1280px 폭 캡처 |

## 요구 사항

- Python 3.9 이상. 외부 패키지는 사용하지 않습니다. `--workflow` 로 정의 파일(TOML)을 읽으려면 Python 3.11 이상이 필요합니다.
- 글꼴은 Pretendard, Apple SD Gothic Neo, Noto Sans KR 순서로 사용하고 HTML 파일에 포함하지 않습니다. 세 글꼴이 모두 없는 컴퓨터에서는 시스템 글꼴로 보입니다.
- 문체 검사는 선택 사항입니다. korean-ai-tone 스킬이 없으면 건너뛰고 출력에 「문체 검사 건너뜀」이라고 알립니다.
- 수치가 맞는지는 검사하지 않습니다. 근거 파일의 숫자는 입력(JSON)을 만드는 에이전트가 직접 옮깁니다. 검사는 기준값과 단위, 기준값의 종류가 있는지까지만 확인합니다.

## 만든 배경

단계를 마친 에이전트가 만든 결과 파일은 작업마다 형식이 달랐습니다. LMS 키트는 `REPORT.md`, AI 뉴스는 `report.json`, 문체 검수 방식 비교는 `STATUS.md` 였습니다. 어떤 작업이든 사람이 정할 것과 확인할 것, 기준값과 비교한 수치를 한 보고서에서 보려고 보고서 형식과 검사기를 만들었습니다.

처음 만든 예시 보고서의 확인 항목 제목 「중간 개입이 있던 첫 실행」은 그 실행을 본 사람만 뜻을 알 수 있었습니다. 지금은 「실행을 멈추고 키트를 고친 횟수」입니다. 이 일 뒤에 제목과 값을 풀어 쓰는 규칙, 문체 검사기 실행, 실행을 모르는 독자에게 읽히는 순서를 추가했습니다.

## 라이선스

MIT License입니다. 전문은 `LICENSE` 에 있습니다.
