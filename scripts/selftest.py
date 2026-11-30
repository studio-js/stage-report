#!/usr/bin/env python3
"""stage-report 자체 시험. 예시 입력이 경고 없이 만들어지는지, 검사가 오류와 경고를 제대로 내는지,
보고서의 구역 순서와 단계 표시줄, 결정 선택지, 결과 수치의 표시가 맞는지 본다.
사용: python3 selftest.py
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RENDER = HERE / "render_report.py"
EXAMPLES = HERE.parent / "examples"
# review-gates 가 같은 폴더(~/.claude/skills, 저장소를 내려받은 폴더)에 있으면 그 정의 파일로 단계 표시줄을 그린다
WORKFLOWS = HERE.parent.parent / "review-gates" / "workflows"
# korean-ai-tone 이 같은 폴더에 있으면 예시 3개를 그 검사기로도 검사한다. 없으면 문체 검사를 끄고 만든다
TONE_SCAN = HERE.parent.parent / "korean-ai-tone" / "scripts" / "tone_scan.py"
sys.path.insert(0, str(HERE))
import render_report as rr  # noqa: E402

results: list[tuple[str, bool, str]] = []


def expect(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'✓' if ok else '✗'} {name}{'' if ok else ' · ' + detail}")


def check(data: dict, frag: dict | None = None) -> rr.Report:
    rep = rr.Report()
    data = copy.deepcopy(data)
    if frag:
        data = rr.merge_gate(data, frag, rep)
    rr.validate(data, rep)
    return rep


def plain(html: str) -> str:
    """태그와 줄바꿈 조정 글자를 뺀 글."""
    text = re.sub(r"<[^>]+>", " ", html).replace(rr.WJ, "").replace("\u00a0", " ")
    return rr.html.unescape(text)


def find_definition(gate: dict) -> Path | None:
    try:
        import tomllib
    except ModuleNotFoundError:
        return None
    if not WORKFLOWS.is_dir():
        return None
    for path in sorted(WORKFLOWS.glob("*.toml")):
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        if (raw.get("workflow") or {}).get("name") == gate.get("workflow"):
            return path
    return None


def section(html: str, hid: str) -> str:
    start = html.find(f'id="{hid}"')
    end = html.find("</section>", start)
    return html[start:end]


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="stage-report-selftest-"))

    # 1. 예시 3개
    for ex in sorted(p for p in EXAMPLES.iterdir() if (p / "input.json").exists()):
        args = [sys.executable, str(RENDER), str(ex / "input.json"), "-o", str(tmp / f"{ex.name}.html"), "--strict",
                "--tone-scan", str(TONE_SCAN) if TONE_SCAN.is_file() else "off"]
        note = ""
        if (ex / "gate.json").exists():
            args += ["--gate", str(ex / "gate.json")]
            definition = find_definition(json.loads((ex / "gate.json").read_text(encoding="utf-8")))
            if definition:
                args += ["--workflow", str(definition)]
                note = f"(정의 {definition.name})"
            else:
                note = "(정의 파일 없이)"
        proc = subprocess.run(args, capture_output=True, text=True)
        expect(f"예시 {ex.name}: 오류와 경고 없이 만들어짐{note}", proc.returncode == 0, proc.stderr.strip()[:300])

    base = json.loads((EXAMPLES / "tone-method-round3" / "input.json").read_text(encoding="utf-8"))
    lms = json.loads((EXAMPLES / "lms-kit-first-run" / "input.json").read_text(encoding="utf-8"))
    lms_gate = json.loads((EXAMPLES / "lms-kit-first-run" / "gate.json").read_text(encoding="utf-8"))
    rep = check(base)
    expect("기준 입력: 오류 0, 경고 0", not rep.errors and not rep.warnings, str(rep.errors + rep.warnings)[:200])

    # 2. 오류
    bad = copy.deepcopy(base)
    del bad["conclusion"]
    expect("결론이 없으면 오류", any("conclusion" in e for e in check(bad).errors))
    bad = copy.deepcopy(base)
    bad["human_checks"][0].pop("where", None)
    bad["human_checks"][0].pop("refs", None)
    expect("근거(refs 또는 where)가 없는 확인 항목은 오류", any("근거" in e for e in check(bad).errors))
    bad = copy.deepcopy(base)
    bad["human_checks"][0]["status"] = "보류"
    expect("확인 항목의 status 가 확인 필요 · 이상 없음이 아니면 오류", any("status" in e for e in check(bad).errors))
    bad = copy.deepcopy(base)
    bad["checks"][0]["status"] = "ok"
    expect("자동 검사 상태가 pass · fail · skip 이 아니면 오류", any("status" in e for e in check(bad).errors))
    bad = copy.deepcopy(base)
    bad["evidence"] = []
    expect("근거 파일이 없으면 오류", any("evidence" in e for e in check(bad).errors))
    other = "pass" if base["checks"][5]["status"] == "fail" else "fail"
    frag = {"checks": [{"name": base["checks"][5]["name"], "status": other}]}
    expect("export 파일의 자동 검사 결과와 다르면 오류", any("기록" in e for e in check(base, frag).errors))
    frag = {"checks": [{"name": "숨긴 검사", "status": "fail", "detail": "실패"}]}
    merged = rr.merge_gate(copy.deepcopy(base), frag, rr.Report())
    expect("입력에 없는 export 파일의 실패 검사도 보고서에 들어감", any(c["name"] == "숨긴 검사" for c in merged["checks"]))
    bad = copy.deepcopy(base)
    bad["metrics"][0]["baseline"]["kind"] = "ratio"
    expect("수치의 kind 가 part · compare · reference 가 아니면 오류", any("kind" in e for e in check(bad).errors))
    bad = copy.deepcopy(base)
    bad["metrics"][0]["baseline"].update({"kind": "part", "unit": "곳"})
    expect("part 인데 값과 기준값의 단위가 다르면 오류", any("part" in e for e in check(bad).errors))

    # 3. 경고
    warn = copy.deepcopy(base)
    del warn["metrics"][0]["baseline"]
    expect("기준값이 없는 수치는 경고", any("기준값이 없" in w for w in check(warn).warnings))
    warn = copy.deepcopy(base)
    del warn["metrics"][0]["baseline"]["kind"]
    expect("숫자 기준값에 kind 가 없으면 경고", any("kind 가 없" in w for w in check(warn).warnings))
    warn = copy.deepcopy(base)
    warn["conclusion"] = "조건 9개 가운데 7개 통과. 2개 미달. 전환은 사람이 결정."
    expect("결론이 세 문장이면 경고", any("두 문장" in w for w in check(warn).warnings))
    warn = copy.deepcopy(base)
    warn["changes"].append("CI 결과가 획기적으로 좋아짐 — 끝")
    ws = check(warn).warnings
    expect("설명 없는 약어는 경고", any("「CI」" in w for w in ws), str(ws))
    expect("과장하는 말은 경고", any("획기적" in w for w in ws), str(ws))
    expect("대시는 경고", any("대시" in w for w in ws), str(ws))
    warn = copy.deepcopy(base)
    warn["evidence"][0]["path"] = "/Users/someone/project/STATUS.md"
    expect("근거 파일의 절대 경로는 경고", any("절대 경로" in w for w in check(warn).warnings))
    warn = copy.deepcopy(base)
    warn["human_checks"][0]["where"] = "/home/someone/run/STATUS.md"
    warn["risks"][0]["text"] += ". 담당 someone@example.com"
    warn["checks"][0]["detail"] = "ghp_" + "a1B2" * 9
    ws = check(warn).warnings
    expect("이 컴퓨터의 경로, 메일 주소, 토큰은 경고",
           all(any(k in w for w in ws) for k in ("이 컴퓨터의 절대 경로", "메일 주소", "토큰")), str(ws)[:300])
    warn2 = copy.deepcopy(base)
    for key in ("finding", "criterion", "status"):
        warn2["human_checks"][0].pop(key, None)
    ws = check(warn2).warnings
    expect("확인 항목에 finding · criterion · status 가 없으면 경고",
           all(any(f"{k}(" in w for w in ws) for k in ("finding", "criterion", "status")), str(ws)[:300])
    warn2 = copy.deepcopy(base)
    warn2["human_checks"][0]["title"] = "뜻 변화로 표시된 곳이 받아들일 만한 정도인지"
    ws = check(warn2).warnings
    expect("제목이 20자를 넘거나 「~인지」 같은 문장으로 끝나면 경고", any("제목이 깁니다" in w for w in ws)
           and any("문장으로 끝내지 않고" in w for w in ws), str(ws)[:300])
    warn2["human_checks"][0]["title"] = "QA에서 찾은 결함"
    ws = check(warn2).warnings
    expect("「~함」으로 끝나는 이름(결함)은 문장 제목으로 보지 않음", not any("문장으로 끝내지 않고" in w for w in ws), str(ws)[:300])
    warn2 = copy.deepcopy(base)
    warn2["human_checks"][0]["finding"] += ". 자세한 것은 ab2/m6_class_v34.jsonl 참고"
    warn2["changes"].append("시연 영상(video/demo.mp4)과 SETUP.md 생성")
    ws = check(warn2).warnings
    expect("확인 항목과 다른 구역의 글에 파일 경로가 있으면 경고",
           any("finding에 파일 경로" in w for w in ws) and any("바뀐 것에 파일 경로" in w for w in ws), str(ws)[:300])
    warn2 = copy.deepcopy(base)
    warn2["human_checks"][0]["refs"] = ["없는/파일.md", 99]
    ws = check(warn2).warnings
    expect("근거 파일 목록에 없는 refs 는 경고", sum("근거 파일 목록에 없습니다" in w for w in ws) == 2, str(ws)[:300])
    expect("경로 찾기: 경로와 파일 이름은 잡고 명령(./lms)과 「A/B」, 「3/3건」은 잡지 않음",
           rr.find_paths("memory/learnings.md 와 SETUP.md, 제출자료/data-bootcamp/ 생성") ==
           ["memory/learnings.md", "SETUP.md", "제출자료/data-bootcamp/"]
           and rr.find_paths("./lms resume 이나 A/B 비교, 1차 출처 3/3건") == [])
    path = tmp / "warn.json"
    path.write_text(json.dumps(warn, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(RENDER), str(path), "--strict", "--check"], capture_output=True, text=True)
    expect("--strict 는 경고가 있으면 종료 코드 1", proc.returncode == 1, proc.stderr[-200:])

    # 4. 구역과 단계 표시줄
    shown = copy.deepcopy(base)
    shown["changes"].append("<script>alert(1)</script>")
    html = rr.render_html(shown)
    expect("글은 HTML 이스케이프", "<script>alert" not in html and "&lt;script&gt;" in html)
    gated = rr.merge_gate(copy.deepcopy(lms), lms_gate, rr.Report())
    html = rr.render_html(gated)
    order = ["h-lead", "h-decide", "h-human", "h-metrics", "h-changes", "h-auto", "h-risks", "h-next", "h-files", "h-cmds"]
    pos = [html.find(f'id="{h}"') for h in order]
    expect("구역 순서 고정(결론, 사람이 정할 것, 사람이 확인할 것, 결과 수치 … 결정을 기록하는 명령)",
           all(p > 0 for p in pos) and pos == sorted(pos), str(pos))
    cmds_at = html.find('id="h-cmds"')
    expect("결정 명령은 맨 아래 구역에만", "gate.py approve" in html and html.find("gate.py") > cmds_at)
    expect("선택지는 「승인하면 · 수정 요청하면 · 중단하면」과 그 결과",
           all(f"<dt>{w}</dt>" in html for w in ("승인하면", "수정 요청하면", "중단하면")))
    expect("머리의 「이 게이트에서 정하는 것」에 decision.question", "이 게이트에서 정하는 것" in html
           and lms_gate["decision"]["question"] in plain(html))
    expect("정의 파일이 없으면 단계 표시줄 없이 「게이트 2/4」로 만들어짐", 'class="flow"' not in html and "게이트 2/4" in html)
    expect("게이트 없는 보고서는 「이 단계에서 정하는 것」", "이 단계에서 정하는 것" in rr.render_html(base))
    try:
        import tomllib  # noqa: F401
        has_toml = True
    except ModuleNotFoundError:
        has_toml = False
    if has_toml:
        toml = tmp / "flow.toml"
        toml.write_text('[workflow]\nid = "t"\nname = "LMS 프로토타입 만들기"\n'
                        '[[stages]]\nid = "request"\nname = "첫 게이트"\n'
                        '[[stages]]\nid = "result"\nname = "둘째 게이트"\n'
                        '[[stages]]\nid = "share"\nname = "셋째 게이트"\n', encoding="utf-8")
        rep = rr.Report()
        flowed = rr.apply_workflow(gated, rr.load_workflow(toml, rep), rep)
        fhtml = rr.render_html(flowed)
        names = re.findall(r'<span class="nm">([^<]+)</span>', fhtml)
        expect("단계 표시줄: 정의의 게이트가 차례대로, 현재 게이트 표시는 하나",
               names == ["첫 게이트", "둘째 게이트", "셋째 게이트"] and fhtml.count('aria-current="step"') == 1
               and re.search(r'class="now"[^>]*>.*?둘째 게이트', fhtml) is not None and not rep.errors, str(names))
        rep = rr.Report()
        rr.apply_workflow({**gated, "stage": {"id": "nowhere"}}, rr.load_workflow(toml, rep), rep)
        expect("정의 파일에 없는 단계 id 는 오류", any("nowhere" in e for e in rep.errors), str(rep.errors))
    else:
        print("○ 단계 표시줄 시험 2개 건너뜀(Python 3.11 이상 필요)")

    # 5. 사람이 확인할 것
    first = next(h for h in gated["human_checks"] if h.get("basis"))
    expect("정의의 확인 항목에 입력의 같은 항목(제목 · 값 · 기준 · 상태)이 합쳐짐",
           len(gated["human_checks"]) == 5 and first.get("title") and first.get("where") and first["basis"] == "운영")
    human = section(html, "h-human")
    states = re.findall(r'<span class="state">([^<]+)</span>', human)
    expect("확인 필요가 먼저, 머리에 상태별 개수(확인 필요 2개 · 이상 없음 3개)",
           states == ["확인 필요", "확인 필요", "이상 없음", "이상 없음", "이상 없음"]
           and "확인 필요 2개 · 이상 없음 3개" in human, str(states))
    expect("항목마다 제목 · 이번 실행 · 기준", human.count('<p class="q">') == 5
           and human.count("<dt>이번 실행</dt>") == 5 and human.count("<dt>기준</dt>") == 5)
    expect("정의의 item 글과 원래 · 새로 · 이번 표시는 보이지 않음",
           "막힌 기능, 예산과 반복 상한" not in plain(human) and not re.search(r"원래|이번 실행에서 더한", plain(human)))
    expect("확인 항목 본문에 파일 경로가 없음", rr.find_paths(plain(human)) == [], str(rr.find_paths(plain(human))))
    expect("근거는 근거 파일의 번호로(개입 항목: 근거 1, 5)", "근거 1, 5" in human
           and '<span class="n">5</span>' in section(html, "h-files"))
    auto = section(html, "h-auto")
    expect("자동 검사의 명령과 경로는 보이지 않고 근거 번호만", "근거 1" in auto and "state.json" not in plain(auto))

    # 6. 결과 수치
    v = rr.metric_view({"name": "추정 비용", "value": 47.7, "unit": "달러",
                        "baseline": {"value": 150, "label": "실행 예산", "kind": "part"}})
    expect("part: 「47.7 / 150달러」와 「실행 예산의 32%」",
           v["figure"] == "47.7 / 150달러" and v["basis"] == "실행 예산의 32%" and abs(v["ratio"] - 0.318) < 1e-9, str(v))
    metrics = section(html, "h-metrics")
    expect("part 의 막대 폭은 비율대로(31.8%)", 'style="width:31.8%"' in metrics)
    v = rr.metric_view({"name": "검사 위반", "value": 1, "unit": "건",
                        "baseline": {"value": 9, "label": "옛 방식", "kind": "compare"}})
    expect("compare: 「9건 → 1건」과 「옛 방식과 비교」",
           (v["before"], v["figure"], v["basis"]) == ("9건", "1건", "옛 방식과 비교"), str(v))
    thtml = rr.render_html(base)
    expect("같은 비교 기준이 둘 이상이면 구역 머리에 한 번", "화살표 앞: 옛 방식" in thtml
           and "옛 방식과 비교" not in thtml)
    v = rr.metric_view({"name": "걸린 시간", "value": 347, "unit": "분",
                        "baseline": {"label": "첫 실행이라 비교할 실행 없음"}})
    expect("reference: 「347분」과 기준의 뜻", (v["figure"], v["basis"]) == ("347분", "첫 실행이라 비교할 실행 없음"))
    negatives = [ex.name for ex in EXAMPLES.iterdir() if (ex / "report.html").exists()
                 and re.search(r"(?<!\w)[−-]\s?\d", plain(section((ex / "report.html").read_text(encoding="utf-8"), "h-metrics")))]
    expect("결과 수치에 음수 차이가 없음(예시 보고서)", not negatives, str(negatives))
    expect("백분율 반올림(31.8% → 32%, 99.6% → 99.6%)",
           rr.pct_text(47.7, 150) == "32%" and rr.pct_text(249, 250) == "99.6%" and rr.pct_text(83, 83) == "100%")
    expect("조사 「과 · 와」(옛 방식과, 직전 호(0908호)와, 교체 전(연구·사회 3건)과)",
           [rr.gwa(w) for w in ("옛 방식", "직전 호(0908호)", "1번 꼭지 교체 전(연구·사회 3건)")] == ["과", "와", "과"])
    expect("수 단위 띄어쓰기(47.7달러, 71만 토큰)", rr.with_unit("47.7", "달러") == "47.7달러" and rr.with_unit("71만", "토큰") == "71만 토큰")
    expect("줄바꿈: 영문 뒤 조사와 한글 뒤 여는 괄호는 앞말과 같은 줄",
           rr.keep_lines("Netlify 의 Git") == "Netlify\u00a0의 Git" and rr.keep_lines("표(구분)") == f"표{rr.WJ}(구분)")

    # 7. 문체 검사(korean-ai-tone 의 검사기를 흉내 낸 스크립트로 확인한다)
    fake = tmp / "fake_tone_scan.py"
    fake.write_text('import json\nprint(json.dumps({"patterns": [{"id": "A2", "name": "「~를 통해」", "count": 4, '
                    '"flagged": True, "fix": "조사로 바로 잇는다", "examples": [{"text": "시험을 통해 확인"}]}, '
                    '{"id": "B1", "name": "「다양한」", "count": 1, "flagged": False}]}, ensure_ascii=False))\n',
                    encoding="utf-8")
    rep = rr.Report()
    note = rr.lint_tone(base, rep, str(fake))
    expect("문체 검사기에 걸린 패턴은 경고(기준 아래는 넘어감)", note == "문체 검사 1종 걸림" and len(rep.warnings) == 1
           and "A2" in rep.warnings[0] and "4번" in rep.warnings[0], f"{note} {rep.warnings}")
    rep = rr.Report()
    note = rr.lint_tone(base, rep, str(tmp / "없는_검사기.py"))
    expect("문체 검사기가 없으면 건너뛰고 경고를 내지 않음", "건너뜀" in note and not rep.warnings, f"{note} {rep.warnings}")

    # 8. Markdown 요약
    md = rr.render_md(gated)
    heads = re.findall(r"^## (.+)$", md, flags=re.M)
    expect("Markdown 요약도 같은 순서", heads == ["결론", "사람이 정할 것", "사람이 확인할 것", "결과 수치", "바뀐 것",
                                           "자동 검사 결과", "위험과 남은 문제", "다음 단계", "근거 파일", "결정을 기록하는 명령"], str(heads))

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results)}개 확인 · 실패 {len(failed)}개")
    assert not failed, ", ".join(r[0] for r in failed)
    print("selftest 통과")


if __name__ == "__main__":
    main()
