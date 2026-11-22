#!/usr/bin/env python3
"""stage-report: 단계 보고서 입력(JSON)을 검사하고, 인쇄할 수 있는 단독 HTML 한 파일로 만든다.

사용
  python3 render_report.py <입력.json> [-o 보고서.html] [--md 요약.md] [--gate export.json] [--strict] [--check]

  -o        HTML 경로(기본: 입력 파일 이름의 .html)
  --md      Markdown 요약도 쓴다
  --gate    review-gates 의 `gate.py export` 파일. 결정 선택지, 사람이 확인할 것, 자동 검사 결과를 합친다
  --strict  경고가 하나라도 있으면 실패로 끝낸다
  --check   검사만 하고 파일은 쓰지 않는다

보고서 순서(바꾸지 않는다): 한 줄 결론과 사람이 정할 것 → 결과 수치 → 바뀐 것 → 자동 검사 결과
→ 사람이 확인할 것 → 위험과 남은 문제 → 다음 단계 → 근거 파일. 입력 형식은 ../schema.json.
종료 코드: 0 성공(경고는 보여 주기만), 1 입력 오류(또는 --strict 의 경고), 2 사용법 오류
표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import re
import sys
from pathlib import Path

STATUS = {"pass": ("✓", "통과"), "fail": ("✗", "실패"), "skip": ("○", "건너뜀")}
LEVELS = ("높음", "보통", "낮음")
KIND_LABEL = {"approve": "승인", "revise": "수정 요청", "stop": "중단"}
DASHES = ("—", "–", "―")
OVERSTATED = ("획기적", "혁신적", "압도적", "완벽", "대폭", "극적", "놀라운", "엄청난", "결정적", "최고의", "무조건",
              "반드시", "절대로", "비약적", "탁월")
KNOWN_ABBR = {"AI", "HTML", "PDF", "PNG", "JPG", "JSON", "CSV", "URL", "MB", "GB", "KB", "ID", "OK", "UTC", "KST"}
ABBR_RE = re.compile(r"(?<![A-Za-z0-9_./-])([A-Z]{2,6})(?![A-Za-z0-9_])")
CODE_RE = re.compile(r"`([^`]+)`")
PATH_RE = re.compile(r"(?<![\w`])((?:[\w.\-가-힣]+/)+[\w.\-가-힣]*|[\w\-]+\.(?:jsonl|json|md|py|mjs|js|html|toml|yaml|yml|sh|png|mp4|csv|txt))(?![\w`])")
MAX_SENTENCE = 60
ABS_PATH_RE = re.compile(r"^(/|~|[A-Za-z]:\\)|/Users/|/home/")


# ── 검사 ────────────────────────────────────────────────────────────────


class Report:
    def __init__(self):
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def text_of(x) -> str:
    return "" if x is None else str(x)


def is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def merge_gate(data: dict, frag: dict, rep: Report) -> dict:
    """gate.py export 파일을 합친다. 입력에 있는 값이 앞서고, 자동 검사 결과는 기록과 달라지지 않게 한다."""
    out = dict(data)
    for key in ("workflow", "title", "stage", "author"):
        if not out.get(key) and frag.get(key):
            out[key] = frag[key]
    dec = dict(out.get("decision") or {})
    fdec = frag.get("decision") or {}
    for key in ("question", "options", "commands"):
        if not dec.get(key) and fdec.get(key):
            dec[key] = fdec[key]
    out["decision"] = dec
    have = {text_of(h.get("item")) for h in out.get("human_checks") or []}
    merged = [h for h in frag.get("human_checks") or [] if text_of(h.get("item")) not in have]
    out["human_checks"] = merged + list(out.get("human_checks") or [])
    fchecks = frag.get("checks")
    if fchecks:
        mine = {text_of(c.get("name")): c for c in out.get("checks") or []}
        result = []
        for fc in fchecks:
            name = text_of(fc.get("name"))
            if name in mine:
                if mine[name].get("status") != fc.get("status"):
                    rep.err(f"자동 검사 「{name}」의 결과가 기록({fc.get('status')})과 다릅니다({mine[name].get('status')})")
                result.append({**fc, **{k: v for k, v in mine.pop(name).items() if k != "status"}})
            else:
                result.append(fc)
        out["checks"] = result + list(mine.values())
    return out


def validate(data: dict, rep: Report) -> None:
    for key in ("metrics", "checks", "human_checks", "risks", "evidence"):
        items = data.get(key)
        if isinstance(items, list) and any(not isinstance(x, dict) for x in items):
            rep.err(f"{key} 의 항목은 모두 객체({{…}})입니다")
            data[key] = [x for x in items if isinstance(x, dict)]
    dec0 = data.get("decision")
    if isinstance(dec0, dict) and isinstance(dec0.get("options"), list) and any(not isinstance(o, dict) for o in dec0["options"]):
        rep.err("decision.options 의 항목은 모두 객체({kind, label, effect})입니다")
        dec0["options"] = [o for o in dec0["options"] if isinstance(o, dict)]
    for key in ("title", "workflow", "conclusion"):
        if not text_of(data.get(key)).strip():
            rep.err(f"{key} 가 없습니다")
    if not text_of(data.get("date")).strip():
        rep.warn("date(기록 날짜)가 없습니다")
    if len(text_of(data.get("conclusion"))) > 120:
        rep.warn(f"한 줄 결론이 깁니다({len(text_of(data.get('conclusion')))}자). 120자 안으로 줄입니다")

    dec = data.get("decision")
    if not isinstance(dec, dict):
        rep.err("decision(사람이 정할 것)이 없습니다")
    else:
        if not text_of(dec.get("question")).strip():
            rep.err("decision.question(사람이 정할 것)이 없습니다")
        opts = dec.get("options")
        if not isinstance(opts, list) or not opts:
            rep.err("decision.options(결정 선택지)가 없습니다")
        else:
            for i, o in enumerate(opts, 1):
                if not text_of(o.get("label") or KIND_LABEL.get(o.get("kind"), "")).strip() or not text_of(o.get("effect")).strip():
                    rep.err(f"결정 선택지 {i}: label 과 effect 가 필요합니다")
        rec = dec.get("recommendation")
        if rec is not None and not isinstance(rec, dict):
            rep.err("decision.recommendation 은 {kind 또는 label, reason} 꼴입니다")

    metrics = data.get("metrics")
    if not isinstance(metrics, list):
        rep.err("metrics(결과 수치)가 목록이 아닙니다")
        metrics = []
    if not metrics:
        rep.warn("결과 수치가 없습니다")
    for i, m in enumerate(metrics, 1):
        name = text_of(m.get("name")) or f"{i}번째 수치"
        if not text_of(m.get("name")).strip():
            rep.err(f"{i}번째 수치에 name 이 없습니다")
        if "value" not in m or m.get("value") in (None, ""):
            rep.err(f"수치 「{name}」에 value 가 없습니다")
        if is_num(m.get("value")) and "unit" not in m:
            rep.warn(f"수치 「{name}」에 unit(단위)이 없습니다")
        base = m.get("baseline")
        if not base:
            rep.warn(f"수치 「{name}」에 기준값이 없습니다")
        elif not isinstance(base, dict):
            rep.err(f"수치 「{name}」의 baseline 은 {{value, unit, label}} 꼴입니다")
        elif not text_of(base.get("label")).strip():
            rep.warn(f"수치 「{name}」의 기준값에 label(무엇의 값인지)이 없습니다")

    if not isinstance(data.get("changes"), list):
        rep.err("changes(바뀐 것)가 목록이 아닙니다")
    checks = data.get("checks")
    if not isinstance(checks, list):
        rep.err("checks(자동 검사 결과)가 목록이 아닙니다")
    else:
        for i, c in enumerate(checks, 1):
            if not text_of(c.get("name")).strip():
                rep.err(f"{i}번째 자동 검사에 name 이 없습니다")
            if c.get("status") not in STATUS:
                rep.err(f"자동 검사 「{c.get('name')}」의 status 는 pass · fail · skip 가운데 하나입니다")
        if not checks:
            rep.warn("자동 검사 결과가 없습니다")
    humans = data.get("human_checks")
    if not isinstance(humans, list) or not humans:
        rep.err("human_checks(사람이 확인할 것)가 없습니다")
    else:
        for i, h in enumerate(humans, 1):
            if not text_of(h.get("item")).strip():
                rep.err(f"{i}번째 사람 확인 항목에 item 이 없습니다")
            if not text_of(h.get("where")).strip():
                rep.err(f"사람 확인 「{h.get('item')}」에 where(근거 위치)가 없습니다")
    risks = data.get("risks")
    if not isinstance(risks, list):
        rep.err("risks(위험과 남은 문제)가 목록이 아닙니다(없으면 빈 목록)")
    else:
        for r in risks:
            if r.get("level") not in LEVELS:
                rep.err(f"위험 「{text_of(r.get('text'))[:20]}」의 level 은 높음 · 보통 · 낮음 가운데 하나입니다")
            if not text_of(r.get("text")).strip():
                rep.err("위험 항목에 text 가 없습니다")
    if not isinstance(data.get("next"), list) or not data.get("next"):
        rep.warn("next(다음 단계)가 없습니다")
    ev = data.get("evidence")
    if not isinstance(ev, list) or not ev:
        rep.err("evidence(근거 파일)가 없습니다")
    else:
        for e in ev:
            path = text_of(e.get("path"))
            if not path.strip():
                rep.err("근거 파일에 path 가 없습니다")
            elif ABS_PATH_RE.search(path):
                rep.warn(f"근거 파일 경로가 절대 경로입니다: {path}. 공개할 보고서는 프로젝트 기준 상대 경로로 씁니다")
    lint_text(data, rep)


def all_texts(data: dict) -> list[tuple[str, str]]:
    """(위치, 글) 목록. 경로와 명령은 뺀다."""
    out = [("결론", text_of(data.get("conclusion")))]
    dec = data.get("decision") or {}
    out.append(("사람이 정할 것", text_of(dec.get("question"))))
    for o in dec.get("options") or []:
        out.append(("결정 선택지", text_of(o.get("effect"))))
    rec = dec.get("recommendation") or {}
    out.append(("에이전트 의견", text_of(rec.get("reason"))))
    for m in data.get("metrics") or []:
        out.append(("결과 수치", text_of(m.get("name"))))
        out.append(("결과 수치 메모", text_of(m.get("note"))))
        out.append(("기준값", text_of((m.get("baseline") or {}).get("label"))))
    for c in data.get("changes") or []:
        out.append(("바뀐 것", text_of(c)))
    for c in data.get("checks") or []:
        out.append(("자동 검사", text_of(c.get("name"))))
        out.append(("자동 검사 내용", text_of(c.get("detail"))))
    for h in data.get("human_checks") or []:
        out.append(("사람이 확인할 것", text_of(h.get("item"))))
    for r in data.get("risks") or []:
        out.append(("위험", text_of(r.get("text"))))
    for n in data.get("next") or []:
        out.append(("다음 단계", text_of(n)))
    for e in data.get("evidence") or []:
        out.append(("근거 파일 메모", text_of(e.get("note"))))
    return [(w, t) for w, t in out if t.strip()]


def sentences(text: str) -> list[str]:
    text = CODE_RE.sub("코드", text)
    text = re.sub(r"https?://\S+", "주소", text)
    parts = re.split(r"(?<=[.!?。])\s+|(?<=다\.)|(?<=요\.)|\n", text)
    return [p.strip() for p in parts if p and p.strip()]


def lint_text(data: dict, rep: Report) -> None:
    texts = all_texts(data)
    whole = "\n".join(t for _, t in texts) + "\n" + text_of(data.get("title"))
    plain = CODE_RE.sub(" ", whole)
    for where, t in texts:
        for d in DASHES:
            if d in t:
                rep.warn(f"{where}: 대시({d})를 씁니다. 쉼표나 괄호, 두 문장으로 나눕니다: {t[:40]}")
                break
        for w in OVERSTATED:
            if w in t:
                rep.warn(f"{where}: 과장한 말 「{w}」: {t[:40]}")
        for s in sentences(t):
            if len(s) > MAX_SENTENCE:
                rep.warn(f"{where}: {len(s)}자 문장(기준 {MAX_SENTENCE}자). 나눕니다: {s[:30]}…")
    for abbr in sorted(set(ABBR_RE.findall(plain))):
        if abbr in KNOWN_ABBR:
            continue
        explained = re.search(rf"{abbr}\s*\(", plain) or re.search(rf"\(\s*{abbr}\b", plain)
        if not explained:
            rep.warn(f"설명 없는 약어 「{abbr}」. 처음 나오는 곳에 「풀어 쓴 말({abbr})」이나 「{abbr}(풀어 쓴 말)」로 씁니다")


# ── 표시 ────────────────────────────────────────────────────────────────


def esc(x) -> str:
    return html.escape(text_of(x), quote=True)


def inline(x) -> str:
    """`코드` 만 서식으로 바꾼다."""
    parts = CODE_RE.split(text_of(x))
    out = []
    for i, p in enumerate(parts):
        out.append(f"<code>{esc(p)}</code>" if i % 2 else esc(p))
    return "".join(out)


def inline_paths(x) -> str:
    """근거 위치처럼 경로가 섞인 글: 경로처럼 보이는 낱말도 코드 서식으로."""
    text = text_of(x)
    if "`" in text:
        return inline(text)
    return inline(PATH_RE.sub(lambda m: f"`{m.group(1)}`", text))


def fmt_num(v) -> str:
    if isinstance(v, bool) or v is None:
        return text_of(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if v.is_integer() and abs(v) >= 1000:
            return f"{int(v):,}"
        s = f"{v:,.6f}".rstrip("0").rstrip(".")
        return s
    return text_of(v)


COUNTERS = {"개", "건", "곳", "명", "분", "초", "시간", "일", "회", "번", "줄", "쪽", "장", "편", "판", "달러", "원", "배",
            "점", "자", "행", "주", "개월", "년", "%", "%p", "회차", "차례", "글자", "단계"}


def with_unit(display: str, unit: str) -> str:
    """한국어 수 단위(개, 건, 분 …)는 붙여 쓰고, 그 밖의 단위(토큰, MB …)는 띄어 쓴다."""
    if not unit:
        return display
    if unit in COUNTERS or unit.startswith("/"):
        return f"{display}{unit}"
    return f"{display} {unit}"


def decimals(v) -> int:
    if isinstance(v, float):
        s = repr(v)
        return len(s.split(".")[1]) if "." in s and "e" not in s else 0
    return 0


def metric_cells(m: dict) -> tuple[str, str, str, str]:
    unit = text_of(m.get("unit"))
    value = text_of(m.get("display")) or fmt_num(m.get("value"))
    shown_value = with_unit(value, unit)
    base = m.get("baseline") or {}
    bunit = text_of(base.get("unit", unit))
    bvalue = text_of(base.get("display")) or (fmt_num(base.get("value")) if "value" in base else "")
    shown_base = with_unit(bvalue, bunit) if bvalue else ""
    label = text_of(base.get("label"))
    diff = text_of(m.get("compare"))
    if not diff and is_num(m.get("value")) and is_num(base.get("value")) and bunit == unit \
            and not m.get("display") and not base.get("display") and base.get("diff", True):
        d = m["value"] - base["value"]
        nd = max(decimals(m["value"]), decimals(base["value"]))
        d = round(d, nd)
        if d == 0:
            diff = "같음"
        else:
            sign = "+" if d > 0 else "−"
            diff = with_unit(sign + fmt_num(abs(d) if nd else int(abs(d))), unit)
    return shown_value, shown_base, label, diff


CSS = """
:root{--bg:#f7f6f3;--paper:#fff;--ink:#1a1918;--sub:#6f6b64;--faint:#8f8a81;--line:#e4e1da;--line2:#d3cec4;
--panel:#f7f6f3;--fail:#9a3b2a;--warn:#865a17;
--sans:"Pretendard","Apple SD Gothic Neo","Noto Sans KR",system-ui,-apple-system,"Segoe UI",sans-serif;
--mono:"SF Mono",ui-monospace,Menlo,Consolas,monospace}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.68 var(--sans);word-break:keep-all;overflow-wrap:break-word}
p,li,td{text-wrap:pretty}
.sheet{max-width:840px;margin:40px auto 56px;background:var(--paper);border:1px solid var(--line);border-radius:4px;padding:44px 56px 40px}
.meta{margin:0 0 10px;color:var(--sub);font-size:13px;line-height:1.55}
.meta .wf{color:var(--ink);font-weight:500}
.meta span{white-space:nowrap}
.meta span:not(:last-child)::after{content:"·";margin:0 7px;color:var(--faint)}
h1{margin:0;font-size:25px;line-height:1.32;font-weight:650;letter-spacing:-0.005em;text-wrap:balance}
.lead{margin-top:20px}
.conclusion{margin:0;font-size:17px;line-height:1.62;font-weight:560}
.decide{margin:20px 0 0;background:var(--panel);border-radius:6px;padding:18px 20px 16px}
.decide h2{margin:0 0 4px;font-size:13px;font-weight:650;color:var(--sub)}
.decide .q{margin:0 0 10px;font-size:15px;font-weight:600}
.opts{list-style:none;margin:0;padding:0}
.opts li{display:grid;grid-template-columns:5.2em 1fr;gap:10px;padding:4px 0}
.opts .k{font-weight:600}
.rec{margin:10px 0 0;font-size:14px}
.rec b{font-weight:600}
.cmds{margin:12px 0 0;padding:10px 12px;background:var(--paper);border:1px solid var(--line);border-radius:4px;font:12px/1.6 var(--mono);color:var(--ink);overflow-x:auto;white-space:pre}
section.part{border-top:1px solid var(--line);margin-top:30px;padding-top:20px}
h2{margin:0 0 12px;font-size:15px;font-weight:650}
.wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px;line-height:1.55}
th{font-weight:600;color:var(--sub);font-size:12.5px;text-align:left;padding:0 12px 7px 0;border-bottom:1px solid var(--line2);white-space:nowrap}
td{padding:9px 12px 9px 0;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}
th.n,td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td.n{font-weight:560}
td.b{color:var(--sub);font-weight:400}
.small{display:block;margin-top:2px;color:var(--sub);font-size:12.5px;line-height:1.5;font-weight:400}
.mono{font-family:var(--mono);font-size:12px;word-break:break-all;overflow-wrap:anywhere}
code{font-family:var(--mono);font-size:.86em;background:var(--panel);border-radius:3px;padding:0 2px}
.small code,code.path{background:none;padding:0;border-radius:0}
.small code{overflow-wrap:anywhere;word-break:break-all}
ul.checklist li>span,ul.files li>*,.opts li>span{min-width:0}
code.path{font-size:12px;word-break:break-all;overflow-wrap:anywhere}
.st{white-space:nowrap;font-weight:600}
.st.fail{color:var(--fail)}
.st.skip{color:var(--sub);font-weight:500}
ul.plain,ol.plain{margin:0;padding-left:1.2em}
ul.plain li,ol.plain li{padding:3px 0}
ul.checklist{list-style:none;margin:0;padding:0}
ul.checklist li{display:grid;grid-template-columns:1.5em 1fr;padding:7px 0;border-bottom:1px solid var(--line)}
ul.checklist li:last-child{border-bottom:0}
.box{font-size:15px;line-height:1.4;color:var(--sub)}
ul.risks{list-style:none;margin:0;padding:0}
ul.risks li{display:grid;grid-template-columns:3.4em 1fr;gap:8px;padding:5px 0}
.lv{font-weight:600;white-space:nowrap}
.lv.high{color:var(--fail)}
.lv.low{color:var(--sub);font-weight:500}
ul.files{list-style:none;margin:0;padding:0}
ul.files li{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:4px 20px;padding:7px 0;border-bottom:1px solid var(--line);align-items:baseline}
ul.files li:last-child{border-bottom:0}
ul.files .small{margin-top:0}
.none{margin:0;color:var(--sub)}
.h2note{margin-left:8px;color:var(--sub);font-size:12.5px;font-weight:500}
footer{margin-top:28px;color:var(--faint);font-size:12px}
@media (max-width:700px){
 body{font-size:15px}
 .sheet{margin:0;border:0;border-radius:0;padding:28px 16px 32px}
 h1{font-size:22px}
 .opts li{grid-template-columns:4.8em 1fr}
 ul.files li{grid-template-columns:1fr}
}
@media print{
 @page{size:A4;margin:15mm 15mm 17mm}
 body{background:#fff;font-size:10pt;line-height:1.6}
 .sheet{max-width:none;margin:0;border:0;padding:0}
 h1{font-size:18pt}
 .conclusion{font-size:12pt}
 table{font-size:9.5pt}
 th{font-size:8.5pt}
 .small,.mono,.cmds{font-size:8pt}
 .decide,code{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 tr,li,.decide{break-inside:avoid}
 h2{break-after:avoid}
 .wrap{overflow:visible}
}
"""


def render_html(data: dict) -> str:
    stage = data.get("stage") or {}
    wf_parts = [esc(part) for part in text_of(data.get("workflow")).split(" · ") if part.strip()]
    meta = []
    if stage.get("index") and stage.get("total"):
        meta.append(f"단계 {esc(stage['index'])}/{esc(stage['total'])}")
    if data.get("date"):
        meta.append(f"기록 {esc(data['date'])}")
    made = text_of(data.get("made")) or _dt.date.today().isoformat()
    if made != text_of(data.get("date")):
        meta.append(f"작성 {esc(made)}")
    if data.get("author"):
        meta.append(f"담당 {esc(data['author'])}")
    out = ["<!doctype html>", '<html lang="ko">', "<head>", '<meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<meta name="style" content="gaejo">',
           f"<title>{esc(data.get('title'))} · {esc(data.get('workflow'))}</title>",
           f"<style>{CSS}</style>", "</head>", "<body>", '<main class="sheet">',
           "<header>", '<div class="meta"><div class="wf">' + "".join(f"<span>{m}</span>" for m in wf_parts)
           + '</div><div class="info">' + "".join(f"<span>{m}</span>" for m in meta) + "</div></div>",
           f"<h1>{esc(data.get('title'))}</h1>", "</header>"]

    # 1. 결론과 사람이 정할 것
    dec = data.get("decision") or {}
    out.append('<section class="lead" aria-label="결론">')
    out.append(f'<p class="conclusion">{inline(data.get("conclusion"))}</p>')
    out.append('<div class="decide">')
    out.append("<h2>사람이 정할 것</h2>")
    out.append(f'<p class="q">{inline(dec.get("question"))}</p>')
    out.append('<ul class="opts">')
    for o in dec.get("options") or []:
        label = text_of(o.get("label")) or KIND_LABEL.get(o.get("kind"), "")
        out.append(f'<li><span class="k">{esc(label)}</span><span>{inline(o.get("effect"))}</span></li>')
    out.append("</ul>")
    rec = dec.get("recommendation")
    if rec:
        label = text_of(rec.get("label")) or KIND_LABEL.get(rec.get("kind"), "")
        out.append(f'<p class="rec"><b>에이전트 의견</b> {esc(label)}. {inline(rec.get("reason"))}</p>')
    if dec.get("commands"):
        out.append('<pre class="cmds">' + "\n".join(esc(c) for c in dec["commands"]) + "</pre>")
    out.append("</div></section>")

    # 2. 결과 수치
    out.append('<section class="part"><h2>결과 수치</h2>')
    metrics = data.get("metrics") or []
    if metrics:
        out.append('<div class="wrap"><table><thead><tr><th>항목</th><th class="n">값</th><th class="n">기준</th>'
                   '<th>기준의 뜻</th><th class="n">차이</th></tr></thead><tbody>')
        for m in metrics:
            v, b, label, diff = metric_cells(m)
            note = f'<span class="small">{inline(m.get("note"))}</span>' if m.get("note") else ""
            out.append(f"<tr><td>{inline(m.get('name'))}{note}</td><td class=\"n\">{esc(v)}</td>"
                       f"<td class=\"n b\">{esc(b)}</td><td>{inline(label)}</td><td class=\"n b\">{esc(diff)}</td></tr>")
        out.append("</tbody></table></div>")
    else:
        out.append('<p class="none">없음</p>')
    out.append("</section>")

    # 3. 바뀐 것
    out.append('<section class="part"><h2>바뀐 것</h2>')
    changes = data.get("changes") or []
    out.append('<ul class="plain">' + "".join(f"<li>{inline(c)}</li>" for c in changes) + "</ul>"
               if changes else '<p class="none">없음</p>')
    out.append("</section>")

    # 4. 자동 검사 결과
    checks = data.get("checks") or []
    counts = {k: sum(1 for c in checks if c.get("status") == k) for k in STATUS}
    summary = f"통과 {counts['pass']} · 실패 {counts['fail']}" + (f" · 건너뜀 {counts['skip']}" if counts["skip"] else "")
    out.append(f'<section class="part"><h2>자동 검사 결과 <span class="h2note">{summary}</span></h2>')
    if checks:
        out.append('<div class="wrap"><table><thead><tr><th>검사</th><th>결과</th><th>내용</th></tr></thead><tbody>')
        for c in checks:
            mark, word = STATUS.get(c.get("status"), ("?", text_of(c.get("status"))))
            src = f'<span class="small">{inline_paths(c.get("source"))}</span>' if c.get("source") else ""
            out.append(f"<tr><td>{inline(c.get('name'))}</td>"
                       f"<td><span class=\"st {esc(c.get('status'))}\">{mark} {word}</span></td>"
                       f"<td>{inline(c.get('detail'))}{src}</td></tr>")
        out.append("</tbody></table></div>")
    else:
        out.append('<p class="none">없음</p>')
    out.append("</section>")

    # 5. 사람이 확인할 것
    out.append('<section class="part"><h2>사람이 확인할 것</h2><ul class="checklist">')
    for h in data.get("human_checks") or []:
        out.append(f'<li><span class="box">☐</span><span>{inline(h.get("item"))}'
                   f'<span class="small">근거 위치: {inline_paths(h.get("where"))}</span></span></li>')
    out.append("</ul></section>")

    # 6. 위험과 남은 문제
    out.append('<section class="part"><h2>위험과 남은 문제</h2>')
    risks = data.get("risks") or []
    if risks:
        cls = {"높음": "high", "보통": "mid", "낮음": "low"}
        out.append('<ul class="risks">')
        for r in risks:
            lv = text_of(r.get("level"))
            out.append(f'<li><span class="lv {cls.get(lv, "")}">{esc(lv)}</span><span>{inline(r.get("text"))}</span></li>')
        out.append("</ul>")
    else:
        out.append('<p class="none">없음</p>')
    out.append("</section>")

    # 7. 다음 단계
    out.append('<section class="part"><h2>다음 단계</h2>')
    nxt = data.get("next") or []
    out.append('<ol class="plain">' + "".join(f"<li>{inline(n)}</li>" for n in nxt) + "</ol>"
               if nxt else '<p class="none">없음</p>')
    out.append("</section>")

    # 8. 근거 파일
    out.append('<section class="part"><h2>근거 파일</h2><ul class="files">')
    for e in data.get("evidence") or []:
        note = f'<span class="small">{inline(e.get("note"))}</span>' if e.get("note") else ""
        out.append(f'<li><code class="path">{esc(e.get("path"))}</code>{note}</li>')
    out.append("</ul></section>")

    out.append("</main>")
    out.append("</body></html>")
    return "\n".join(out) + "\n"


def render_md(data: dict) -> str:
    stage = data.get("stage") or {}
    meta = [text_of(data.get("workflow"))]
    if stage.get("index") and stage.get("total"):
        meta.append(f"단계 {stage['index']}/{stage['total']}")
    if data.get("date"):
        meta.append(f"기록 {data['date']}")
    if data.get("author"):
        meta.append(f"담당 {data['author']}")
    dec = data.get("decision") or {}
    lines = [f"# {data.get('title')}", "", " · ".join(meta), "", f"**결론** {data.get('conclusion')}", "",
             "## 사람이 정할 것", "", text_of(dec.get("question")), ""]
    for o in dec.get("options") or []:
        label = text_of(o.get("label")) or KIND_LABEL.get(o.get("kind"), "")
        lines.append(f"- {label}: {o.get('effect')}")
    rec = dec.get("recommendation")
    if rec:
        label = text_of(rec.get("label")) or KIND_LABEL.get(rec.get("kind"), "")
        lines += ["", f"에이전트 의견: {label}. {rec.get('reason', '')}"]
    if dec.get("commands"):
        lines += ["", "```", *dec["commands"], "```"]
    lines += ["", "## 결과 수치", ""]
    metrics = data.get("metrics") or []
    if metrics:
        lines += ["| 항목 | 값 | 기준 | 기준의 뜻 | 차이 |", "|---|---:|---:|---|---:|"]
        for m in metrics:
            v, b, label, diff = metric_cells(m)
            lines.append(f"| {m.get('name')} | {v} | {b} | {label} | {diff} |")
    else:
        lines.append("없음")
    lines += ["", "## 바뀐 것", ""] + ([f"- {c}" for c in data.get("changes") or []] or ["없음"])
    lines += ["", "## 자동 검사 결과", ""]
    for c in data.get("checks") or []:
        mark, word = STATUS.get(c.get("status"), ("?", ""))
        lines.append(f"- {mark} {word} · {c.get('name')} · {c.get('detail', '')}")
    lines += ["", "## 사람이 확인할 것", ""]
    for h in data.get("human_checks") or []:
        lines.append(f"- [ ] {h.get('item')} (근거 위치: {h.get('where')})")
    lines += ["", "## 위험과 남은 문제", ""]
    risks = data.get("risks") or []
    lines += [f"- {r.get('level')} · {r.get('text')}" for r in risks] if risks else ["없음"]
    lines += ["", "## 다음 단계", ""] + [f"{i}. {n}" for i, n in enumerate(data.get("next") or [], 1)]
    lines += ["", "## 근거 파일", ""]
    for e in data.get("evidence") or []:
        lines.append(f"- `{e.get('path')}`" + (f" · {e.get('note')}" if e.get("note") else ""))
    return "\n".join(lines) + "\n"


# ── 입구 ────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="render_report.py", description="단계 보고서를 검사하고 HTML 로 만든다(stage-report)")
    ap.add_argument("input")
    ap.add_argument("-o", "--output")
    ap.add_argument("--md")
    ap.add_argument("--gate")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    src = Path(a.input)
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"입력 파일이 없습니다: {src}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as e:
        print(f"입력 JSON 을 읽지 못했습니다: {e}", file=sys.stderr)
        return 1
    rep = Report()
    if a.gate:
        try:
            frag = json.loads(Path(a.gate).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"--gate 파일을 읽지 못했습니다: {e}", file=sys.stderr)
            return 2
        data = merge_gate(data, frag, rep)
    validate(data, rep)
    for e in rep.errors:
        print(f"오류: {e}", file=sys.stderr)
    for w in rep.warnings:
        print(f"경고: {w}", file=sys.stderr)
    if rep.errors or (a.strict and rep.warnings):
        print(f"만들지 않았습니다(오류 {len(rep.errors)}, 경고 {len(rep.warnings)})", file=sys.stderr)
        return 1
    if a.check:
        print(f"검사 통과(경고 {len(rep.warnings)})")
        return 0
    out = Path(a.output) if a.output else src.with_suffix(".html")
    out.write_text(render_html(data), encoding="utf-8")
    msg = f"보고서: {out}"
    if a.md:
        Path(a.md).write_text(render_md(data), encoding="utf-8")
        msg += f" · 요약: {a.md}"
    print(msg + f" · 경고 {len(rep.warnings)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
