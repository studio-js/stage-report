# 선별

AI 뉴스 발행 · 0917호 · 단계 2/4 · 기록 2026-09-17 · 담당 curator 에이전트, 메인 세션

**결론** 수집 99건, 검증을 통과한 주제 82개에서 3건 선정. 1번 꼭지는 사용자 지시에 따라 고용 규모 실측 보도로 교체.

## 사람이 정할 것

이 라인업으로 작성 단계를 시작할지

- 승인: writer 가 05_draft.md 작성
- 수정 요청: 후보 보드의 id 로 꼭지를 바꿔 다시 선정
- 중단: 이번 호를 내지 않음

```
! python3 ~/.claude/skills/review-gates/scripts/gate.py approve select --note "확인한 내용"
! python3 ~/.claude/skills/review-gates/scripts/gate.py revise select --note "고칠 것"
! python3 ~/.claude/skills/review-gates/scripts/gate.py stop select --note "멈추는 이유"
```

## 결과 수치

| 항목 | 값 | 기준 | 기준의 뜻 | 차이 |
|---|---:|---:|---|---:|
| 수집한 후보 | 99건 | 161건 | 직전 호(0908호) | −62건 |
| 검증을 통과한 주제 | 82개 | 87개 | 검증 대상(기간 안의 주제) | −5개 |
| 확인한 수치 주장 | 265개 | 307개 | 검증에서 대조한 수치 주장 | −42개 |
| 선정 꼭지 | 3건 | 3건 | 기본 꼭지 수(심층 3건) | 같음 |
| 1차 출처가 있는 선정 꼭지 | 3건 | 3건 | 선정 꼭지 | 같음 |
| 선정 꼭지의 분야 | 2개 | 1개 | 1번 꼭지 교체 전(연구·사회 3건) | +1개 |

## 바뀐 것

- 사용자 지시로 1번 꼭지 교체. 1차 선정 꼭지는 발언과 정치 반응뿐이었음. 새 1번은 공개 자료로 고용 규모를 실측한 보도
- 내린 꼭지는 배경 항목으로 옮김. 2번과 3번 꼭지는 순서와 관점 그대로
- 사용자 지시로 3건 모두 저자 신뢰도, 데이터 기간, 이해 상충 확인. 작성 지시에 공개 조건 추가(표본과 지역 한정, 관찰 기간, 자사 발표 여부)
- 과거 호 12개와 대조해 헤드라인 후보 11건 제외(같은 사건 4건 포함)

## 자동 검사 결과

- ✓ 통과 · 기간 필터(window_filter.py) · 기간 밖 4건 분리, 기간 안 95건. 날짜만 보는 코드(모델을 쓰지 않음)
- ✓ 통과 · 중복 제거(dedup.py) · 주소가 같은 8쌍을 합쳐 주제 91개
- ✓ 통과 · 검증 에이전트(verifier, 3개로 나눠 실행) · 87개 가운데 통과 82개. 출처가 1개뿐인 주제 2개, 같은 사건 병합 3개, 재수집 요청 0건
- ✓ 통과 · 과거 호 대조(knowledge.py match) · 후보 84개를 과거 호 항목 530건과 대조. 같은 사건 34개, 관련 43개, 새 주제 7개
- ○ 건너뜀 · 내용 다양성 검사(knowledge.py diversity) · 결과 파일이 없어 curator 가 꼭지 3건의 주제를 직접 비교해 대신함

## 사람이 확인할 것

- [ ] 라인업 3건과 예비 후보, 바꿀 꼭지(후보 보드의 id 로 지정) (근거 위치: output/0917/04_selected/candidates_board.md, lineup.json)
- [ ] 이번 호의 테마와 꼭지 수 (근거 위치: output/0917/04_selected/rationale.md)
- [ ] 선정한 자료의 저자 신뢰도, 데이터 기간, 이해 상충 (근거 위치: output/0917/03_verified.json 의 author_check, lineup.json 의 warnings)
- [ ] 과거 호와 같은 사건으로 나온 꼭지와 직전 호와 테마가 가까운 꼭지 (근거 위치: output/0917/07_prior_coverage.json, report.json 의 notes)
- [ ] 주소가 같은 조사 보고서 2건이 검증 결과에 함께 남은 것 (근거 위치: `output/0917/04_selected/lineup.json` 의 `dedup_residual_duplicate` 경고)

## 위험과 남은 문제

- 보통 · 선정 3건에 논문(arXiv) 0건, 도구·핸즈온 0건. 논문 0건은 0908호에 이어 2호 연속
- 보통 · 2번 꼭지가 과거 호 대조에서 같은 사건으로 나왔지만 같은 사건으로 나온 과거 항목은 주제가 다름. curator 는 유사도 오탐으로 보고 선정을 유지
- 낮음 · 3번 꼭지는 직전 0908호 2번 꼭지와 테마가 가까움. 사건, 주체, 관점은 다름

## 다음 단계

1. 승인하면 writer 가 `05_draft.md` 작성. 꼭지마다 작성 지시의 공개 조건 반영
2. 꼭지를 바꾸려면 후보 보드의 id 로 수정 요청. 교체는 `decisions.json` 의 force_include, force_exclude 로 반영

## 근거 파일

- `output/0917/01_raw/` · 소스군 6개의 수집 기록 99줄
- `output/0917/02_windowed.json` · 기간 안 95건, 기간 밖 4건
- `output/0917/02_clusters.json` · 주제 91개(주소가 같은 8쌍 합침)
- `output/0917/verify_shards.json` · 검증 대상 87개(29개씩 3개)
- `output/0917/03_verified.json` · 통과 82개, 출처가 1개뿐인 주제 2개, 병합 3개, 수치 주장 307개(확인 265개)
- `output/0917/07_prior_coverage.json` · 과거 호 대조 84개
- `output/0917/04_selected/lineup.json` · 선정 3건, 분야 구성, 경고, 1번 꼭지 교체 메모
- `output/0917/04_selected/rationale.md` · 선정 이유와 공개 조건(9번)
- `output/0917/report.json` · 단계별 건수와 메모
- `output/0908/report.json` · 직전 호 수집 161건
