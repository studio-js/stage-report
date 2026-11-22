# stage-report

에이전트가 워크플로의 한 단계를 마쳤을 때 사람이 읽고 다음 단계로 갈지 정할 단계 보고서를 만드는 Claude Code 스킬입니다. 입력(JSON)을 검사한 뒤 인쇄할 수 있는 HTML 한 파일로 만듭니다. [review-gates](https://github.com/studio-js/review-gates)의 결정 선택지, 사람이 확인할 항목, 자동 검사 결과를 받아 씁니다.

## 예시

예시의 숫자는 모두 지난 실행 기록 파일에서 읽었습니다. 근거 파일의 경로는 각 프로젝트 기준입니다.

| 예시 | 주요 수치 | 근거 파일 |
|---|---|---|
| LMS 개발 에이전트 키트 첫 실행의 실행 결과(`examples/lms-kit-first-run`) | 기능 23개 통과(QA(품질 검사) 추가 9개), 배포본 수용 테스트 83건 통과(첫 검사 82건), 347분, 추정 비용 47.7달러(예산 150달러) | `runs/20261030-2130-data-bootcamp/state.json`, `REPORT.md`, `events.jsonl` |
| AI 뉴스 0917호의 선별(`examples/ai-news-0917-select`) | 수집 99건(직전 호 161건), 검증 통과 82개(대상 87개), 선정 3건, 사용자 지시로 1번 꼭지 교체 | `output/0917/02_windowed.json`, `03_verified.json`, `04_selected/lineup.json` |
| 교안 문체 검수 방식 비교의 3라운드(`examples/tone-method-round3`) | 채택 조건 9개 중 7개 통과, 남은 검사 위반 9건 → 1건, 문체 검수 에이전트의 표시 72곳 → 39곳, 글 1편 토큰 약 82만 → 약 71만 | `orchestration/tone_unify_20261014/STATUS.md`, `RESULT.md`, `design.md` |

![LMS 프로토타입 실행 결과 단계 보고서](examples/lms-kit-first-run/report.png)

다른 두 예시의 화면은 `examples/ai-news-0917-select/report.png`, `examples/tone-method-round3/report.png` 입니다. 폴더마다 입력(`input.json`), review-gates export 파일(`gate.json`), HTML, Markdown 요약이 있습니다.

## 보고서 구성

| 순서 | 구역 | 쓰는 법 |
|---|---|---|
| 1 | 결론과 사람이 정할 것 | 결론 한 줄, 정할 것 한 줄, 선택지와 그 결과, 결정 명령 |
| 2 | 결과 수치 | 값과 단위, 기준값과 기준의 뜻, 차이 |
| 3 | 바뀐 것 | 만든 것과 고친 것 |
| 4 | 자동 검사 결과 | ✓ 통과, ✗ 실패, ○ 건너뜀 |
| 5 | 사람이 확인할 것 | 체크리스트, 항목마다 근거 위치 |
| 6 | 위험과 남은 문제 | 높음, 보통, 낮음 |
| 7 | 다음 단계 | 승인하면 할 일부터 |
| 8 | 근거 파일 | 프로젝트 기준 상대 경로 |

필수 키가 빠진 입력, 근거 위치가 없는 확인 항목, review-gates 기록과 다른 자동 검사 결과가 있으면 `render_report.py` 는 보고서를 만들지 않습니다. 기준값이나 단위가 없는 수치, 60자 넘는 문장, 대시, 과장하는 말, 설명 없는 약어, 절대 경로는 경고로 알립니다.

## 설치

```
git clone https://github.com/studio-js/stage-report.git ~/.claude/skills/stage-report
```

## 쓰는 법

「중간 결과 보고서 만들어 줘」, 「단계 보고서」 같은 요청에 쓰입니다. review-gates로 진행하는 워크플로에서는 단계를 마치고 제출하기 전에 씁니다.

```
python3 ~/.claude/skills/review-gates/scripts/gate.py export select -o frag.json
python3 ~/.claude/skills/stage-report/scripts/render_report.py input.json --gate frag.json -o report.html --md report.md
python3 ~/.claude/skills/stage-report/scripts/selftest.py    # 자체 시험 20개(예시 3개 포함)
```

## 파일 구성

| 경로 | 내용 |
|---|---|
| `SKILL.md` | 스킬 본문. 보고서 순서, 만드는 순서, 글쓰기, 화면 디자인 |
| `scripts/render_report.py` | 입력 검사와 HTML, Markdown 만들기 |
| `scripts/selftest.py` | 자체 시험 |
| `schema.json` | 입력 형식(JSON Schema) |
| `examples/` | 실제 기록으로 만든 예시 3개와 1280px 폭 캡처 |

## 요구 사항

- Python 3.9 이상. 외부 패키지는 쓰지 않습니다.
- 글꼴은 Pretendard, Apple SD Gothic Neo, Noto Sans KR 순서로 쓰고 HTML 파일에 포함하지 않습니다. 세 글꼴이 모두 없는 컴퓨터에서는 시스템 글꼴로 보입니다.
- 수치가 맞는지는 검사하지 않습니다. 근거 파일의 숫자는 입력(JSON)을 만드는 에이전트가 직접 옮깁니다. 검사는 기준값과 단위가 있는지까지만 확인합니다.

## 만든 배경

단계를 마친 에이전트가 남긴 결과 파일은 작업마다 형식이 달랐습니다. LMS 키트는 `REPORT.md`, AI 뉴스는 `report.json`, 문체 방식 비교는 `STATUS.md` 였습니다. 사람이 정할 것, 기준값과 비교한 수치, 근거 위치를 같은 순서로 보이려고 보고서 형식과 검사기를 만들었습니다.
