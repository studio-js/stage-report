#!/usr/bin/env python3
"""stage-report 자체 시험. 예시 입력이 경고 없이 만들어지는지, 검사가 오류와 경고를 제대로 내는지 본다.
사용: python3 selftest.py
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RENDER = HERE / "render_report.py"
EXAMPLES = HERE.parent / "examples"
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


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="stage-report-selftest-"))
    # 1. 예시 3개
    for ex in sorted(p for p in EXAMPLES.iterdir() if (p / "input.json").exists()):
        args = [sys.executable, str(RENDER), str(ex / "input.json"), "-o", str(tmp / f"{ex.name}.html"), "--strict"]
        if (ex / "gate.json").exists():
            args += ["--gate", str(ex / "gate.json")]
        proc = subprocess.run(args, capture_output=True, text=True)
        expect(f"예시 {ex.name}: 오류와 경고 없이 만들어짐", proc.returncode == 0, proc.stderr.strip()[:300])

    base = json.loads((EXAMPLES / "tone-method-round3" / "input.json").read_text(encoding="utf-8"))
    rep = check(base)
    expect("기준 입력: 오류 0, 경고 0", not rep.errors and not rep.warnings, str(rep.errors + rep.warnings)[:200])

    # 2. 오류
    bad = copy.deepcopy(base)
    del bad["conclusion"]
    expect("결론이 없으면 오류", any("conclusion" in e for e in check(bad).errors))
    bad = copy.deepcopy(base)
    bad["human_checks"][0]["where"] = ""
    expect("근거 위치가 없는 확인 항목은 오류", any("where" in e for e in check(bad).errors))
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

    # 3. 경고
    warn = copy.deepcopy(base)
    del warn["metrics"][0]["baseline"]
    expect("기준값이 없는 수치는 경고", any("기준값" in w for w in check(warn).warnings))
    warn = copy.deepcopy(base)
    warn["changes"].append("CI 결과가 획기적으로 좋아짐 — 끝")
    ws = check(warn).warnings
    expect("설명 없는 약어는 경고", any("「CI」" in w for w in ws), str(ws))
    expect("과장하는 말은 경고", any("획기적" in w for w in ws), str(ws))
    expect("대시는 경고", any("대시" in w for w in ws), str(ws))
    warn = copy.deepcopy(base)
    warn["evidence"][0]["path"] = "/Users/someone/project/STATUS.md"
    expect("절대 경로는 경고", any("절대 경로" in w for w in check(warn).warnings))
    path = tmp / "warn.json"
    path.write_text(json.dumps(warn, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(RENDER), str(path), "--strict", "--check"], capture_output=True, text=True)
    expect("--strict 는 경고가 있으면 종료 코드 1", proc.returncode == 1, proc.stderr[-200:])

    # 4. 표시
    shown = copy.deepcopy(base)
    shown["changes"].append("<script>alert(1)</script>")
    html = rr.render_html(shown)
    expect("글은 HTML 이스케이프", "<script>alert" not in html and "&lt;script&gt;" in html)
    order = ["사람이 정할 것", "결과 수치", "바뀐 것", "자동 검사 결과", "사람이 확인할 것", "위험과 남은 문제", "다음 단계", "근거 파일"]
    pos = [html.find(f">{h}") for h in order]
    expect("구역 순서 고정", all(p > 0 for p in pos) and pos == sorted(pos), str(pos))
    cells = rr.metric_cells({"value": 1, "unit": "건", "baseline": {"value": 9, "label": "옛 방식"}})
    expect("같은 단위의 차이 계산(1건, 기준 9건 → −8건)", cells[3] == "−8건", str(cells))
    expect("수 단위 띄어쓰기(47.7달러, 71만 토큰)", rr.with_unit("47.7", "달러") == "47.7달러" and rr.with_unit("71만", "토큰") == "71만 토큰")

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results)}개 확인 · 실패 {len(failed)}개")
    assert not failed, ", ".join(r[0] for r in failed)
    print("selftest 통과")


if __name__ == "__main__":
    main()
