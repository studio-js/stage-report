#!/usr/bin/env python3
"""stage-report: 단계 보고서 입력(JSON)을 검사하고, 인쇄할 수 있는 단독 HTML 한 파일로 만든다.

사용
  python3 render_report.py <입력.json> [-o 보고서.html] [--md 요약.md] [--gate export.json]
                           [--workflow 정의.toml] [--tone-scan 검사기.py] [--strict] [--check]

  -o          HTML 경로(기본: 입력 파일 이름의 .html)
  --md        Markdown 요약도 쓴다
  --gate      review-gates 의 `gate.py export` 파일. 결정 선택지, 사람이 확인할 것, 자동 검사 결과, 결정 명령을 합친다
  --workflow  review-gates 의 정의 파일(.toml). 머리에 단계 표시줄(그 워크플로의 게이트와 현재 게이트)을 그린다(Python 3.11 이상)
  --tone-scan korean-ai-tone 스킬의 검사기(tone_scan.py) 경로. 생략하면 환경 변수 STAGE_REPORT_TONE_SCAN,
              그다음에는 이 스킬 폴더 옆의 korean-ai-tone/scripts/tone_scan.py 를 쓴다. 검사기가 없으면 건너뛴다. off 를 주면 끈다
  --strict    경고가 하나라도 있으면 실패로 끝낸다
  --check     검사만 하고 파일은 쓰지 않는다

보고서 순서(바꾸지 않는다): 머리(단계 표시줄, 이 게이트에서 정하는 것) → 결론 → 사람이 정할 것
→ 사람이 확인할 것 → 결과 수치 → 바뀐 것 → 자동 검사 결과 → 위험과 남은 문제 → 다음 단계 → 근거 파일
→ 결정을 기록하는 명령. 입력 형식은 ../schema.json.
종료 코드: 0 성공(경고는 보여 주기만), 1 입력 오류(또는 --strict 의 경고), 2 사용법 오류
표준 라이브러리만 쓴다. 문체 검사는 korean-ai-tone 스킬이 있을 때만 그 검사기를 실행한다.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import os
import re
import subprocess
import sys
import tempfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

STATUS = {"pass": ("✓", "통과"), "fail": ("✗", "실패"), "skip": ("○", "건너뜀")}
LEVELS = ("높음", "보통", "낮음")
KIND_LABEL = {"approve": "승인", "revise": "수정 요청", "stop": "중단"}
KIND_IF = {"approve": "승인하면", "revise": "수정 요청하면", "stop": "중단하면"}
CHECK_STATES = ("확인 필요", "이상 없음")  # 사람이 확인할 것의 상태. 확인 필요가 먼저 보인다
MAX_TITLE = 20
METRIC_KINDS = ("part", "compare", "reference")
DASHES = ("—", "–", "―")
OVERSTATED = ("획기적", "혁신적", "압도적", "완벽", "대폭", "극적", "놀라운", "엄청난", "결정적", "최고의", "무조건",
              "반드시", "절대로", "비약적", "탁월")
KNOWN_ABBR = {"AI", "HTML", "PDF", "PNG", "JPG", "JSON", "CSV", "URL", "MB", "GB", "KB", "ID", "OK", "UTC", "KST"}
ABBR_RE = re.compile(r"(?<![A-Za-z0-9_./-])([A-Z]{2,6})(?![A-Za-z0-9_])")
CODE_RE = re.compile(r"`([^`]+)`")
MAX_SENTENCE = 60
MAX_CONCLUSION_SENTENCES = 2
ABS_PATH_RE = re.compile(r"^(/|~|[A-Za-z]:\\)|/Users/|/home/")
# 공개할 보고서에 보이면 안 되는 값: 이 컴퓨터의 절대 경로, 메일 주소, 토큰처럼 생긴 값
LOCAL_PATH_RE = re.compile(r"/Users/|/home/|/private/|/var/folders/|[A-Za-z]:\\")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TOKEN_RE = re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[A-Za-z0-9_-]{20,}|xox[abposr]-[\w-]{10,}"
                      r"|AKIA[0-9A-Z]{16}|eyJ[\w-]{10,}\.[\w-]{10,}")
WJ = "\u2060"  # 줄바꿈을 막는 보이지 않는 글자(word joiner)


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
    for key in ("workflow", "title", "stage", "author", "flow"):
        if not out.get(key) and frag.get(key):
            out[key] = frag[key]
    dec = dict(out.get("decision") or {})
    fdec = frag.get("decision") or {}
    for key in ("question", "options", "commands"):
        if not dec.get(key) and fdec.get(key):
            dec[key] = fdec[key]
    out["decision"] = dec
    # 정의에서 온 확인 항목에 입력의 같은 항목(item 글이 같은 것)의 제목 · 값 · 기준 · 상태를 합친다
    mine = [dict(h) for h in out.get("human_checks") or [] if isinstance(h, dict)]
    by_item = {text_of(h.get("item")): h for h in mine if text_of(h.get("item")).strip()}
    merged, used = [], set()
    for g in frag.get("human_checks") or []:
        key = text_of(g.get("item"))
        if key in by_item:
            merged.append({**g, **by_item[key]})
            used.add(key)
        else:
            merged.append(dict(g))
    out["human_checks"] = merged + [h for h in mine if text_of(h.get("item")) not in used]
    fchecks = frag.get("checks")
    if fchecks:
        mine = {text_of(c.get("name")): c for c in out.get("checks") or [] if isinstance(c, dict)}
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


def load_workflow(path: Path, rep: Report) -> dict | None:
    """review-gates 정의 파일에서 워크플로 이름과 게이트(단계) 목록을 읽는다."""
    try:
        import tomllib
    except ModuleNotFoundError:
        rep.err("--workflow 정의 파일을 읽으려면 Python 3.11 이상이 필요합니다")
        return None
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        rep.err(f"정의 파일을 읽지 못했습니다: {e}")
        return None
    except tomllib.TOMLDecodeError as e:
        rep.err(f"정의 파일의 TOML 형식 오류: {e}")
        return None
    wf = raw.get("workflow") if isinstance(raw.get("workflow"), dict) else {}
    stages = [{"id": text_of(st.get("id")), "name": text_of(st.get("name")) or text_of(st.get("id"))}
              for st in raw.get("stages") or [] if isinstance(st, dict) and text_of(st.get("id")).strip()]
    if not stages:
        rep.err(f"정의 파일에 단계([[stages]])가 없습니다: {path.name}")
        return None
    return {"name": text_of(wf.get("name")), "stages": stages}


def apply_workflow(data: dict, wf: dict, rep: Report) -> dict:
    """정의 파일의 게이트 목록을 보고서의 단계 표시줄(flow)로 쓴다. 현재 게이트는 stage.id 로 찾는다."""
    stage = data.get("stage") if isinstance(data.get("stage"), dict) else {}
    sid = text_of(stage.get("id"))
    if not sid:
        rep.err("단계 표시줄을 그리려면 현재 단계의 id(stage.id)가 필요합니다. --gate 파일이나 입력의 stage.id 로 줍니다")
        return data
    ids = [st["id"] for st in wf["stages"]]
    if sid not in ids:
        rep.err(f"단계 {sid} 이(가) 정의 파일에 없습니다(정의의 단계: {', '.join(ids)})")
        return data
    name = text_of(data.get("workflow")).split(" · ")[0].strip()
    if wf["name"] and name and name != wf["name"]:
        rep.warn(f"정의 파일의 워크플로({wf['name']})와 보고서의 워크플로({name})가 다릅니다")
    out = dict(data)
    out["stage"] = {**stage, "index": ids.index(sid) + 1, "total": len(ids)}
    out["flow"] = [dict(st) for st in wf["stages"]]
    return out


def metric_kind(m: dict) -> str:
    """결과 수치를 보이는 방식. part: 전체나 상한 가운데 몫, compare: 이전 값과 비교, reference: 참고 값."""
    base = m.get("baseline") if isinstance(m.get("baseline"), dict) else {}
    kind = base.get("kind")
    if kind == "part" and part_ready(m):
        return "part"
    if kind == "compare" and has_base_value(base):
        return "compare"
    return "reference"


def has_base_value(base: dict) -> bool:
    return "value" in base and base.get("value") not in (None, "")


def part_ready(m: dict) -> bool:
    base = m.get("baseline") if isinstance(m.get("baseline"), dict) else {}
    unit = text_of(m.get("unit"))
    return (is_num(m.get("value")) and is_num(base.get("value")) and base["value"] > 0
            and text_of(base.get("unit", unit)) == unit)


FILE_EXT = r"(?:jsonl|json|md|py|mjs|js|ts|tsx|html|toml|yaml|yml|sh|csv|txt|png|mp4|webm|env|log)"


def find_paths(text: str) -> list[str]:
    """글 속의 파일 경로와 파일 이름. 「a/b.md」, 「a/b/」, 「a/b/c」, 「SETUP.md」는 잡고 「./lms」 같은 명령과 「A/B」는 잡지 않는다."""
    hits = []
    for tok in re.findall(r"[\w\-가-힣./~]+", text_of(text)):
        t = tok.strip(".,")
        if "/" in t:
            segs = [s for s in t.split("/") if s]
            if not segs:
                continue
            has_ext = re.search(r"\.[A-Za-z][A-Za-z0-9]{0,4}$", segs[-1]) is not None
            if t.startswith(("./", "~/", "/")):
                if has_ext or len(segs) >= 2:
                    hits.append(t)
            elif re.match(r"[A-Za-z_가-힣]", segs[0]) and (has_ext or t.endswith("/") or len(segs) >= 3):
                hits.append(t)
        elif re.fullmatch(rf"[\w\-가-힣]+\.{FILE_EXT}", t):
            hits.append(t)
    return hits


def evidence_index(data: dict) -> dict:
    """근거 파일의 경로 → 번호(1부터)."""
    out = {}
    for i, e in enumerate(data.get("evidence") or [], 1):
        if isinstance(e, dict) and text_of(e.get("path")).strip():
            out.setdefault(text_of(e["path"]).strip(), i)
    return out


def match_evidence(token: str, index: dict) -> int | None:
    """경로나 파일 이름을 근거 파일 번호로. 끝부분이 같은 경로가 하나뿐일 때만 맞춘다(state.json → runs/…/state.json)."""
    t = token.strip()
    if t in index:
        return index[t]
    tail = t.rstrip("/")
    cands = {n for p, n in index.items() if p.rstrip("/").endswith("/" + tail)}
    return cands.pop() if len(cands) == 1 else None


def ref_numbers(obj: dict, index: dict, keys: tuple = ("where", "source")) -> list[int]:
    """항목의 근거 번호. refs 가 있으면 그것을, 없으면 where · source 글 속의 경로를 근거 파일과 맞춰 쓴다."""
    out: list[int] = []
    raw = obj.get("refs")
    if isinstance(raw, list) and raw:
        for r in raw:
            n = r if is_num(r) and int(r) == r and 1 <= r <= max(index.values(), default=0) else match_evidence(text_of(r), index)
            if n and n not in out:
                out.append(int(n))
        return out
    for key in keys:
        for tok in find_paths(text_of(obj.get(key))):
            n = match_evidence(tok, index)
            if n and n not in out:
                out.append(n)
    return out


def unresolved_refs(raw, index: dict) -> list[str]:
    if not isinstance(raw, list):
        return []
    top = max(index.values(), default=0)
    return [text_of(r) for r in raw
            if not ((is_num(r) and int(r) == r and 1 <= r <= top) or match_evidence(text_of(r), index))]


def lint_paths(data: dict, rep: Report) -> None:
    """읽는 사람이 열 수 없는 파일 경로가 본문에 있는지 본다. 경로는 근거 파일 목록에만 둔다.
    결정 선택지(정의에서 옴), 결정 명령, 근거 파일, where · source · refs 는 보지 않는다."""
    dec = data.get("decision") or {}
    texts = [("결론", data.get("conclusion")), ("사람이 정할 것", dec.get("question")),
             ("에이전트 의견", (dec.get("recommendation") or {}).get("reason"))]
    for m in data.get("metrics") or []:
        texts += [("결과 수치", m.get("name")), ("결과 수치 메모", m.get("note")), ("결과 수치 설명", m.get("compare")),
                  ("기준값", (m.get("baseline") or {}).get("label"))]
    texts += [("바뀐 것", c) for c in data.get("changes") or []]
    for c in data.get("checks") or []:
        texts += [("자동 검사", c.get("name")), ("자동 검사 내용", c.get("detail"))]
    texts += [("위험", r.get("text")) for r in data.get("risks") or []]
    texts += [("다음 단계", n) for n in data.get("next") or []]
    for where, t in texts:
        hits = find_paths(text_of(t))
        if hits:
            rep.warn(f"{where}에 파일 경로가 있습니다({', '.join(hits[:2])}). 무엇인지 말로 쓰고 경로는 근거 파일에 둡니다")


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
    conclusion = text_of(data.get("conclusion"))
    if len(conclusion) > 120:
        rep.warn(f"결론이 깁니다({len(conclusion)}자). 120자 안으로 줄입니다")
    n_sent = len(sentences(conclusion))
    if n_sent > MAX_CONCLUSION_SENTENCES:
        rep.warn(f"결론이 {n_sent}문장입니다. 무슨 일이 있었는지 두 문장 이내로 씁니다")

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
            continue
        if not isinstance(base, dict):
            rep.err(f"수치 「{name}」의 baseline 은 {{value, unit, label, kind}} 꼴입니다")
            continue
        if not text_of(base.get("label")).strip():
            rep.warn(f"수치 「{name}」의 기준값에 label(무엇의 값인지)이 없습니다")
        kind = base.get("kind")
        if kind is not None and kind not in METRIC_KINDS:
            rep.err(f"수치 「{name}」의 baseline.kind 는 part · compare · reference 가운데 하나입니다")
        elif kind == "part" and not part_ready(m):
            rep.err(f"수치 「{name}」: part 는 값과 기준값이 같은 단위의 수이고 기준값이 0보다 커야 합니다")
        elif kind == "compare" and not has_base_value(base):
            rep.err(f"수치 「{name}」: compare 는 비교할 기준값(baseline.value)이 필요합니다")
        elif kind is None and has_base_value(base) and base.get("diff", True) is not False:
            rep.warn(f"수치 「{name}」의 기준값에 kind 가 없습니다. 전체나 상한이면 part, "
                     "이전 실행이나 옛 방식이면 compare, 참고 값이면 reference 로 씁니다")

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
        index = evidence_index(data)
        for i, h in enumerate(humans, 1):
            name = text_of(h.get("title") or h.get("item")).strip()
            label = f"사람 확인 「{name[:24]}」" if name else f"{i}번째 사람 확인 항목"
            if not name:
                rep.err(f"{label}에 title(확인할 대상의 이름)과 item 이 모두 없습니다")
            if not text_of(h.get("where")).strip() and not h.get("refs"):
                rep.err(f"{label}에 근거(refs 또는 where)가 없습니다")
            status = h.get("status")
            if status is not None and status not in CHECK_STATES:
                rep.err(f"{label}의 status 는 「확인 필요」 · 「이상 없음」 가운데 하나입니다")
            for key, what in (("title", "확인할 대상의 이름"), ("finding", "이번 실행의 값. 기록에 없으면 「기록 없음」"),
                              ("criterion", "판단 기준과 할 일"), ("status", "확인 필요 · 이상 없음")):
                if not text_of(h.get(key)).strip():
                    rep.warn(f"{label}에 {key}({what})가 없습니다")
            t = text_of(h.get("title")).strip()
            if t and len(t) > MAX_TITLE:
                rep.warn(f"{label}: 제목이 깁니다({len(t)}자). {MAX_TITLE}자 안의 이름으로 줄입니다")
            # ponytail: 끝말로만 가른다. 「단지」처럼 ㄴ 받침 + 지로 끝나는 명사는 잘못 걸릴 수 있다
            if t and re.search(r"(는지|은지|인지|한지|던지|을지|할지|될지|는가|인가|은가|한가|다|요|까|[?.])$", t):
                rep.warn(f"{label}: 제목은 확인할 대상의 이름으로 씁니다. 「~인지」 「~습니다」 같은 문장으로 끝내지 않고 판단은 criterion 에 씁니다: {t}")
            for key in ("title", "finding", "criterion"):
                hits = find_paths(text_of(h.get(key)))
                if hits:
                    rep.warn(f"{label}의 {key}에 파일 경로가 있습니다({', '.join(hits[:2])}). "
                             "경로는 근거 파일로 옮기고 항목에는 refs 로 근거 번호만 줍니다")
            for ref in unresolved_refs(h.get("refs"), index):
                rep.warn(f"{label}의 refs 「{ref}」가 근거 파일 목록에 없습니다")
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
    lint_paths(data, rep)
    lint_private(data, rep)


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
        out.append(("결과 수치 설명", text_of(m.get("compare"))))
        out.append(("기준값", text_of((m.get("baseline") or {}).get("label"))))
    for c in data.get("changes") or []:
        out.append(("바뀐 것", text_of(c)))
    for c in data.get("checks") or []:
        out.append(("자동 검사", text_of(c.get("name"))))
        out.append(("자동 검사 내용", text_of(c.get("detail"))))
    for h in data.get("human_checks") or []:
        # 질문이 있으면 정의의 item 글은 보이지 않으므로 질문 · 값 · 기준만 본다
        out.append(("사람이 확인할 것", text_of(h.get("title") or h.get("item"))))
        out.append(("사람이 확인할 것의 값", text_of(h.get("finding"))))
        out.append(("사람이 확인할 것의 기준", text_of(h.get("criterion"))))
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


# 같은 폴더(~/.claude/skills, 저장소를 내려받은 폴더)에 있는 korean-ai-tone 스킬의 검사기
TONE_SCAN = Path(__file__).resolve().parent.parent.parent / "korean-ai-tone" / "scripts" / "tone_scan.py"


def lint_tone(data: dict, rep: Report, scanner: str | None = None) -> str:
    """보고서의 글을 korean-ai-tone 의 검사기로 검사한다. 걸린 패턴은 경고로 올리고 한 일을 한 줄로 돌려준다.
    검사기가 없으면 건너뛴다(이 스킬만 설치한 곳에서도 보고서는 만들어져야 한다)."""
    if scanner == "off":
        return "문체 검사 끔"
    path = Path(scanner or os.environ.get("STAGE_REPORT_TONE_SCAN") or TONE_SCAN).expanduser()
    if not path.is_file():
        return "문체 검사 건너뜀(korean-ai-tone 없음)"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "report.txt"
        src.write_text("\n\n".join(t for _, t in all_texts(data)), encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, str(path), str(src), "--json"],
                                  capture_output=True, text=True, timeout=60)
            found = [p for p in json.loads(proc.stdout)["patterns"] if p.get("flagged")]
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
            rep.warn(f"문체 검사기를 실행하지 못했습니다({type(e).__name__}): {path.name}")
            return "문체 검사 실패"
    for p in found:
        example = text_of(((p.get("examples") or [{}])[0]).get("text"))
        rep.warn(f"문체 검사 {p.get('id')} {p.get('name')} {p.get('count')}번. {p.get('fix', '')}: {example[:40]}")
    return f"문체 검사 {len(found)}종 걸림"


def walk_strings(x, where: str = ""):
    if isinstance(x, str):
        yield where, x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from walk_strings(v, f"{where}.{k}" if where else str(k))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from walk_strings(v, f"{where}[{i}]")


def lint_private(data: dict, rep: Report) -> None:
    """보고서에 보이는 모든 글(명령, 볼 곳, 근거 경로 포함)에서 이 컴퓨터의 경로, 메일 주소, 토큰을 찾는다."""
    for where, s in walk_strings(data):
        if LOCAL_PATH_RE.search(s):
            rep.warn(f"{where}: 이 컴퓨터의 절대 경로가 보입니다. 프로젝트 기준 상대 경로로 씁니다: {s[:50]}")
        if EMAIL_RE.search(s):
            rep.warn(f"{where}: 메일 주소가 보입니다: {s[:50]}")
        if TOKEN_RE.search(s):
            rep.warn(f"{where}: 토큰처럼 보이는 값이 있습니다. 보고서에 옮기지 않습니다")


# ── 표시할 값 ────────────────────────────────────────────────────────────


def esc(x) -> str:
    return html.escape(text_of(x), quote=True)


PARTICLE = r"(?:의|은|는|이|가|을|를|와|과|로|으로|에|에서|이나|나|도|만|까지|부터|보다|처럼)"


def keep_lines(s: str, after_code: bool = False) -> str:
    """줄이 어색하게 바뀌지 않게 한다. 한글 뒤의 여는 괄호 앞, 닫는 괄호 · % · 」 뒤의 조사 앞에는
    보이지 않는 글자를 넣고, 영문 · 숫자 · 코드 뒤에 띄어 쓴 조사(「Netlify 의」)는 앞말과 같은 줄에 남긴다."""
    s = re.sub(r"(?<=[^\s(])\(", WJ + "(", s)
    s = re.sub(r"(?<=[)%」』])(?=[가-힣])", WJ, s)
    s = re.sub(r"(?<=\d)([-~])(?=\d)", WJ + r"\1" + WJ, s)  # 날짜와 범위(2022-09~2025-06)는 끊지 않는다
    s = re.sub(rf"(?<=[A-Za-z0-9.)\]」』]) (?={PARTICLE}(?![가-힣]))", "\u00a0", s)
    if after_code:
        s = re.sub(rf"^ (?={PARTICLE}(?![가-힣]))", "\u00a0", s)
    return s


def code_text(x) -> str:
    """코드 서식 안의 글. 경로가 길면 / 뒤에서 줄을 바꾼다(파일 이름 중간에서 끊지 않는다)."""
    return esc(x).replace("/", "/<wbr>")


def inline(x) -> str:
    """`코드` 만 서식으로 바꾼다."""
    parts = CODE_RE.split(text_of(x))
    out = []
    for i, p in enumerate(parts):
        out.append(f"<code>{code_text(p)}</code>" if i % 2 else keep_lines(esc(p), after_code=i > 0))
    return "".join(out)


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
    """한국어 수 단위(개, 건, 분 …)는 숫자 바로 뒤에, 그 밖의 단위(토큰, MB …)는 한 칸 띄워 쓴다."""
    if not unit:
        return display
    if unit in COUNTERS or unit.startswith("/"):
        return f"{display}{unit}"
    return f"{display} {unit}"


def pct_text(value, base) -> str:
    """기준값에 대한 비율. 100%나 0%로 반올림되지만 같지 않은 값은 소수 한 자리까지."""
    r = Decimal(str(value)) / Decimal(str(base)) * 100
    whole = r.quantize(Decimal("1"), ROUND_HALF_UP)
    if (whole == 100 and r != 100) or (whole == 0 and r != 0):
        return f"{r.quantize(Decimal('0.1'), ROUND_HALF_UP)}%"
    return f"{whole}%"


def gwa(word: str) -> str:
    """앞말에 맞는 조사 「과」 · 「와」. 끝의 괄호 설명은 빼고 앞말의 마지막 글자로 정한다."""
    core = re.sub(r"\s*\([^()]*\)\s*$", "", word).strip() or word
    for ch in reversed(core):
        if "가" <= ch <= "힣":
            return "과" if (ord(ch) - 0xAC00) % 28 else "와"
        if ch.isdigit():
            return "과" if ch in "013678" else "와"
        if ch.isascii() and ch.isalpha():
            return "과" if ch.lower() in "lmnr" else "와"
    return "과"


def metric_view(m: dict) -> dict:
    """결과 수치 한 줄에 보일 것.

    figure: 오른쪽 끝을 맞추는 값(part 는 「47.7 / 150달러」), before: compare 의 기준값(화살표 앞),
    ratio · pct: part 의 막대 비율과 백분율, basis: 기준의 뜻(「실행 예산의 32%」 「옛 방식과 비교」),
    extra: 입력의 compare(기준의 뜻 뒤에 이어 쓰는 말), note: 입력의 note.
    """
    unit = text_of(m.get("unit"))
    vshow = text_of(m.get("display")) or fmt_num(m.get("value"))
    base = m.get("baseline") if isinstance(m.get("baseline"), dict) else {}
    bunit = text_of(base.get("unit", unit))
    bshow = (text_of(base.get("display")) or fmt_num(base.get("value"))) if has_base_value(base) else ""
    label = text_of(base.get("label"))
    kind = metric_kind(m)
    view = {"kind": kind, "label": label, "figure": with_unit(vshow, unit), "before": "", "ratio": None, "pct": "",
            "basis": "", "extra": text_of(m.get("compare")), "note": text_of(m.get("note"))}
    if kind == "part":
        view["ratio"] = m["value"] / base["value"]
        view["pct"] = pct_text(m["value"], base["value"])
        view["figure"] = f"{vshow} / {with_unit(bshow, unit)}"
        view["basis"] = f"{label or '기준값'}의 {view['pct']}"
    elif kind == "compare":
        spaced = bunit == unit and unit and unit not in COUNTERS and not unit.startswith("/")
        view["before"] = bshow if spaced else with_unit(bshow, bunit)
        view["basis"] = f"{label}{gwa(label)} 비교" if label else ""
    elif label and bshow:
        view["basis"] = f"{label} {with_unit(bshow, bunit)}"
    elif label:
        view["basis"] = label
    elif bshow:
        view["basis"] = f"기준값 {with_unit(bshow, bunit)}"
    return view


def view_subs(v: dict, shared: str = "") -> list[str]:
    """수치 이름 아래 작은 글: 기준의 뜻, 입력의 compare, 메모. 구역 머리에 보인 공통 비교 기준은 줄마다 되풀이하지 않는다."""
    basis = "" if (shared and v["kind"] == "compare" and v["label"] == shared) else v["basis"]
    return [x for x in (basis, v["extra"], v["note"]) if x]


def shared_compare_label(views: list[dict]) -> str:
    """비교 줄이 둘 이상이고 기준이 모두 같으면 그 기준(구역 머리에 한 번만 보인다)."""
    labels = [v["label"] for v in views if v["kind"] == "compare"]
    if len(labels) >= 2 and labels[0] and all(x == labels[0] for x in labels):
        return labels[0]
    return ""


def check_views(data: dict) -> list[dict]:
    """사람이 확인할 것을 보일 차례로: 확인 필요가 먼저, 같은 상태 안에서는 입력 차례.
    상태가 없는 항목은 확인 필요로 본다. 정의의 item · where · basis 는 추적용이라 보이지 않는다."""
    index = evidence_index(data)
    views = []
    for i, h in enumerate(data.get("human_checks") or []):
        status = h.get("status") if h.get("status") in CHECK_STATES else CHECK_STATES[0]
        views.append({"status": status, "title": text_of(h.get("title") or h.get("item")),
                      "finding": text_of(h.get("finding")), "criterion": text_of(h.get("criterion")),
                      "refs": ref_numbers(h, index, ("where",)), "order": i})
    return sorted(views, key=lambda v: (CHECK_STATES.index(v["status"]), v["order"]))


def check_summary(views: list[dict]) -> str:
    return " · ".join(f"{s} {sum(1 for v in views if v['status'] == s)}개" for s in CHECK_STATES)


def refs_text(nums: list[int]) -> str:
    return "근거 " + ", ".join(str(n) for n in sorted(nums)) if nums else ""


def option_label(o: dict) -> str:
    kind = o.get("kind")
    label = text_of(o.get("label"))
    if kind in KIND_IF and (not label or label == KIND_LABEL[kind]):
        return KIND_IF[kind]
    return label or KIND_LABEL.get(kind, "")


def unit_word(data: dict) -> str:
    """보고서가 review-gates 의 게이트에서 나왔으면 「게이트」, 아니면 「단계」."""
    stage = data.get("stage") if isinstance(data.get("stage"), dict) else {}
    return "게이트" if data.get("flow") or stage.get("id") else "단계"


def meta_parts(data: dict) -> list[str]:
    stage = data.get("stage") if isinstance(data.get("stage"), dict) else {}
    meta = []
    if not data.get("flow") and stage.get("index") and stage.get("total"):
        meta.append(f"{unit_word(data)} {stage['index']}/{stage['total']}")
    if data.get("date"):
        meta.append(f"실행 {data['date']}")
    made = text_of(data.get("made")) or _dt.date.today().isoformat()
    if made != text_of(data.get("date")):
        meta.append(f"보고서 작성 {made}")
    if data.get("author"):
        meta.append(f"담당 {data['author']}")
    return meta


# ── HTML ────────────────────────────────────────────────────────────────


CSS = """
:root{--bg:#f7f6f3;--paper:#fff;--ink:#1a1918;--body:#3a3835;--muted:#58554f;--sub:#6f6b64;--faint:#8f8a81;
--line:#e4e1da;--line2:#d3cec4;--panel:#f7f6f3;--track:#e7e4de;--bar:#a29d95;--fail:#9a3326;
--sans:"Pretendard","Pretendard Variable","Apple SD Gothic Neo","Noto Sans KR",system-ui,-apple-system,"Segoe UI",sans-serif;
--mono:"SF Mono",ui-monospace,Menlo,Consolas,monospace;color-scheme:light dark}
@media screen and (prefers-color-scheme:dark){:root{--bg:#131211;--paper:#1c1b19;--ink:#f0ede8;--body:#d6d2ca;
--muted:#b3aea5;--sub:#9a958c;--faint:#7f7a72;--line:#34322e;--line2:#4a4741;--panel:#262421;--track:#2c2a27;
--bar:#7f7a72;--fail:#f08a7b}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--body);font:15px/1.68 var(--sans);word-break:keep-all;overflow-wrap:break-word}
p,li,dd,td,h1,h2,.msub,.small{text-wrap:balance}
b,strong,h1,h2{color:var(--ink)}
a{color:inherit;text-decoration:underline;text-decoration-color:var(--line2);text-underline-offset:3px}
.sheet{max-width:840px;margin:40px auto 56px;background:var(--paper);border:1px solid var(--line);border-radius:4px;padding:40px 56px 40px}
.wf{margin:0;font-size:13px;line-height:1.55;color:var(--sub)}
.wf span:first-child{color:var(--ink);font-weight:550}
.wf span:not(:last-child)::after,.meta span:not(:last-child)::after{content:"·";margin:0 7px;color:var(--faint);font-weight:400}
.flow{list-style:none;margin:12px 0 0;padding:0;display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));gap:0 10px}
.flow li{border-top:2px solid var(--line);padding-top:6px;font-size:13px;line-height:1.45;color:var(--sub);min-width:0}
.flow .no{display:block;font-size:12px;color:var(--faint);font-variant-numeric:tabular-nums}
.flow .now{border-top-color:var(--ink);color:var(--ink)}
.flow .now .nm{font-weight:600}
.flow .now .no{color:var(--ink)}
.flow .here{margin-left:6px;font-weight:600}
h1{margin:18px 0 0;font-size:25px;line-height:1.32;font-weight:650;letter-spacing:-0.005em}
.ask{margin:6px 0 0;font-size:16px;line-height:1.55;color:var(--ink)}
.ask .lbl{margin-right:8px;color:var(--sub);font-size:13px;font-weight:500}
.ask .q{font-weight:600}
.meta{margin:8px 0 0;color:var(--sub);font-size:13px;line-height:1.55}
.meta span{white-space:nowrap}
h2{margin:0 0 12px;font-size:15px;font-weight:650;line-height:1.45}
h2.kicker{margin:0 0 4px;font-size:13px;color:var(--sub)}
.h2note{margin-left:8px;color:var(--sub);font-size:12.5px;font-weight:500}
.lead{margin-top:26px}
.conclusion{margin:0;font-size:17px;line-height:1.62;font-weight:560;color:var(--ink)}
.conclusion .s{display:block;text-wrap:balance}
.decide{margin:20px 0 0;background:var(--panel);border-radius:6px;padding:16px 20px 14px}
.opts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:5px 18px;margin:6px 0 0}
.opts dt{font-weight:600;color:var(--ink)}
.opts dd{margin:0}
.rec{margin:10px 0 0;font-size:14px}
.rec b{margin-right:8px;font-weight:600}
section.part{border-top:1px solid var(--line);margin-top:28px;padding-top:18px}
.wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px;line-height:1.55}
th{font-weight:600;color:var(--sub);font-size:12.5px;text-align:left;padding:0 12px 7px 0;border-bottom:1px solid var(--line2);white-space:nowrap}
td{padding:8px 12px 8px 0;vertical-align:top}
tr+tr td{border-top:1px solid var(--line)}
.small{display:block;margin-top:2px;color:var(--sub);font-size:12.5px;line-height:1.5;font-weight:400}
code{font-family:var(--mono);font-size:.86em;background:var(--panel);border-radius:3px;padding:0 2px}
.small code,.kv code,code.path{background:none;padding:0;border-radius:0;overflow-wrap:anywhere;word-break:normal}
code.path{font-size:12px}
.st{white-space:nowrap;font-weight:600;color:var(--ink)}
.st.fail{color:var(--fail)}
.st.skip{color:var(--sub);font-weight:500}
ul.plain,ol.plain{margin:0;padding-left:1.2em}
ul.plain li,ol.plain li{padding:2px 0}
ul.checks{list-style:none;margin:0;padding:0}
ul.checks li{display:grid;grid-template-columns:4.6em minmax(0,1fr);gap:0 14px;padding:10px 0}
ul.checks li+li{border-top:1px solid var(--line)}
.state{font-size:13px;line-height:1.7;font-weight:650;color:var(--ink);white-space:nowrap}
.ok .state{color:var(--sub);font-weight:500}
.q{margin:0;font-weight:600;color:var(--ink)}
.kv{display:grid;grid-template-columns:auto minmax(0,1fr);gap:1px 10px;margin:3px 0 0;font-size:13.5px;line-height:1.55}
.kv dt{color:var(--sub);font-size:12.5px;line-height:1.7;white-space:nowrap}
.kv dd{margin:0}
.refs{margin-left:6px;color:var(--faint);font-size:12px;white-space:nowrap}
ul.metrics{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:18px}
ul.metrics.bars{grid-template-columns:minmax(0,1fr) 8.5rem auto}
ul.metrics li{grid-column:1/-1;display:grid;grid-template-columns:subgrid;align-items:center;padding:8px 0}
ul.metrics li+li{border-top:1px solid var(--line)}
.mn{min-width:0;color:var(--ink)}
.mn.wide{grid-column:1/3}
.msub{display:block;font-size:12.5px;line-height:1.5;color:var(--sub)}
.msub .mean{color:var(--muted)}
.bar{display:block;height:8px;border-radius:4px;background:var(--track);overflow:hidden}
.bar span{display:block;height:100%;border-radius:4px;background:var(--bar)}
.fig{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums;font-weight:600;color:var(--ink)}
.fig .from{color:var(--sub);font-weight:400}
ul.risks{list-style:none;margin:0;padding:0}
ul.risks li{display:grid;grid-template-columns:3.4em minmax(0,1fr);gap:8px;padding:4px 0}
.lv{font-weight:600;white-space:nowrap;color:var(--ink)}
.lv.high{color:var(--fail)}
.lv.low{color:var(--sub);font-weight:500}
ol.files{list-style:none;margin:0;padding:0}
ol.files li{display:grid;grid-template-columns:1.6em minmax(0,1fr) minmax(0,1fr);gap:2px 14px;padding:6px 0;align-items:baseline}
ol.files li+li{border-top:1px solid var(--line)}
ol.files .n{color:var(--sub);font-size:12.5px;font-variant-numeric:tabular-nums}
ol.files .small{margin-top:0}
.none{margin:0;color:var(--sub)}
section.cmds h2{font-size:13px;color:var(--sub);margin-bottom:4px}
.cmds p{margin:0 0 8px;color:var(--sub);font-size:12.5px}
.cmds pre{margin:0;padding:8px 10px;border:1px solid var(--line);border-radius:4px;font:11.5px/1.7 var(--mono);color:var(--body);overflow-x:auto;white-space:pre}
@media screen and (max-width:760px){
 .sheet{margin:0;border:0;border-radius:0;padding:28px 24px 36px}
}
@media screen and (max-width:560px){
 .sheet{padding:24px 16px 32px}
 h1{font-size:22px}
 .ask{font-size:15px}
 .ask .lbl{display:block}
 .wf,.meta{display:flex;flex-wrap:wrap;gap:0 12px}
 .wf span:not(:last-child)::after,.meta span:not(:last-child)::after{content:none}
 .flow{grid-template-columns:repeat(auto-fill,minmax(72px,1fr));gap:10px 6px}
 .flow li{font-size:12px}
 .opts{grid-template-columns:1fr;gap:0}
 .opts dd{margin-bottom:6px}
 ul.checks li{grid-template-columns:1fr;gap:0}
 ul.metrics,ul.metrics.bars{grid-template-columns:minmax(0,1fr) auto}
 ul.metrics .barcell{grid-column:1/-1;order:3;margin-top:6px}
 .mn.wide{grid-column:auto}
 ol.files li{grid-template-columns:1.6em minmax(0,1fr)}
 ol.files .small{grid-column:2}
}
@media print{
 @page{size:A4;margin:14mm 15mm 16mm}
 body{background:#fff;font-size:10pt;line-height:1.58}
 .sheet{max-width:none;margin:0;border:0;padding:0}
 h1{font-size:17pt}
 .conclusion{font-size:12pt}
 .ask{font-size:11pt}
 table{font-size:9.5pt}
 th{font-size:8.5pt}
 .small,.msub,.kv,.kv dt,.refs,.state,.cmds p{font-size:8.5pt}
 .q{font-size:9.5pt;line-height:1.5}
 .cmds pre{font-size:7.5pt}
 h1{margin-top:12px}
 .flow{margin-top:8px}
 .meta{margin-top:5px}
 .lead{margin-top:14px}
 .decide{margin-top:12px;padding:12px 16px 10px}
 section.part{margin-top:16px;padding-top:12px}
 h2{margin-bottom:8px}
 ul.checks li{padding:5px 0}
 ul.metrics li{padding:4px 0}
 .kv{line-height:1.4;margin-top:1px}
 .msub{line-height:1.4}
 .decide,.bar,.bar span,code{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 tr,li,.decide{break-inside:avoid}
 h2{break-after:avoid}
 .wrap{overflow:visible}
 a{text-decoration:none}
}
"""


def flow_html(flow: list[dict], sid: str, wf_name: str) -> str:
    label = f"{wf_name}의 게이트 {len(flow)}곳" if wf_name else f"게이트 {len(flow)}곳"
    items = []
    for i, st in enumerate(flow, 1):
        if st.get("id") == sid:
            items.append(f'<li class="now" aria-current="step"><span class="no">{i}<span class="here">지금</span></span>'
                         f'<span class="nm">{esc(st.get("name"))}</span></li>')
        else:
            items.append(f'<li><span class="no">{i}</span><span class="nm">{esc(st.get("name"))}</span></li>')
    return f'<ol class="flow" style="--n:{len(flow)}" aria-label="{esc(label)}">' + "".join(items) + "</ol>"


def render_html(data: dict) -> str:
    stage = data.get("stage") if isinstance(data.get("stage"), dict) else {}
    flow = data.get("flow") or []
    word = unit_word(data)
    wf_parts = [p for p in text_of(data.get("workflow")).split(" · ") if p.strip()]
    dec = data.get("decision") or {}
    title_bits = [text_of(data.get("title"))] + wf_parts
    out = ["<!doctype html>", '<html lang="ko">', "<head>", '<meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<meta name="style" content="gaejo">',
           f"<title>{esc(' · '.join(b for b in title_bits if b))}</title>",
           f"<style>{CSS}</style>", "</head>", "<body>", '<main class="sheet">', '<header class="head">',
           '<p class="wf">' + "".join(f"<span>{esc(p)}</span>" for p in wf_parts) + "</p>"]
    if flow:
        out.append(flow_html(flow, text_of(stage.get("id")), wf_parts[0] if wf_parts else ""))
    out.append(f"<h1>{esc(data.get('title'))}</h1>")
    if text_of(dec.get("question")).strip():
        out.append(f'<p class="ask"><span class="lbl">이 {word}에서 정하는 것</span><span class="q">{inline(dec.get("question"))}</span></p>')
    out.append('<p class="meta">' + "".join(f"<span>{esc(m)}</span>" for m in meta_parts(data)) + "</p>")
    out.append("</header>")

    # 결론: 문장마다 줄을 바꾼다
    out.append('<section class="lead" aria-labelledby="h-lead"><h2 id="h-lead" class="kicker">결론</h2>')
    parts = [s for s in re.split(r"(?<=[.!?。])\s+", text_of(data.get("conclusion")).strip()) if s]
    out.append('<p class="conclusion">' + " ".join(f'<span class="s">{inline(s)}</span>' for s in parts) + "</p></section>")

    # 사람이 정할 것
    out.append('<section class="decide" aria-labelledby="h-decide"><h2 id="h-decide" class="kicker">사람이 정할 것</h2>')
    out.append('<dl class="opts">')
    for o in dec.get("options") or []:
        out.append(f"<dt>{esc(option_label(o))}</dt><dd>{inline(o.get('effect'))}</dd>")
    out.append("</dl>")
    rec = dec.get("recommendation")
    if rec:
        label = text_of(rec.get("label")) or KIND_LABEL.get(rec.get("kind"), "")
        out.append(f'<p class="rec"><b>에이전트 의견</b>{esc(label)}. {inline(rec.get("reason"))}</p>')
    out.append("</section>")

    # 사람이 확인할 것: 상태, 확인할 대상의 이름, 이번 실행의 값, 판단 기준과 할 일. 확인 필요가 먼저
    views_h = check_views(data)
    out.append(f'<section class="part" aria-labelledby="h-human"><h2 id="h-human">사람이 확인할 것'
               f'<span class="h2note">{check_summary(views_h)}</span></h2><ul class="checks">')
    for v in views_h:
        refs = f'<span class="refs">{refs_text(v["refs"])}</span>' if v["refs"] else ""
        rows = []
        if v["finding"]:
            rows.append(f"<dt>이번 실행</dt><dd>{inline(v['finding'])}{refs}</dd>")
            refs = ""
        if v["criterion"]:
            rows.append(f"<dt>기준</dt><dd>{inline(v['criterion'])}{refs}</dd>")
            refs = ""
        kv = f'<dl class="kv">{"".join(rows)}</dl>' if rows else ""
        cls = "need" if v["status"] == CHECK_STATES[0] else "ok"
        out.append(f'<li class="{cls}"><span class="state">{esc(v["status"])}</span>'
                   f'<div><p class="q">{inline(v["title"])}{refs}</p>{kv}</div></li>')
    out.append("</ul></section>")

    # 결과 수치
    metrics = data.get("metrics") or []
    views = [metric_view(m) for m in metrics]
    shared = shared_compare_label(views)
    note = f'<span class="h2note">화살표 앞: {esc(shared)}</span>' if shared else ""
    out.append(f'<section class="part" aria-labelledby="h-metrics"><h2 id="h-metrics">결과 수치{note}</h2>')
    if metrics:
        bars = any(v["kind"] == "part" for v in views)
        out.append(f'<ul class="metrics{" bars" if bars else ""}">')
        for m, v in zip(metrics, views):
            subs = view_subs(v, shared)
            parts = [f'<span class="mean">{inline(subs[0])}</span>'] if subs and subs[0] == v["basis"] else []
            parts += [inline(x) for x in subs[len(parts):]]
            sub = f'<span class="msub">{" · ".join(parts)}</span>' if parts else ""
            # 막대가 없는 줄은 이름과 설명이 막대 칸까지 쓴다
            wide = " wide" if bars and v["kind"] != "part" else ""
            cells = [f'<span class="mn{wide}">{inline(m.get("name"))}{sub}</span>']
            if v["kind"] == "part":
                width = f"{min(max(v['ratio'], 0), 1) * 100:.1f}%"
                cells.append(f'<span class="barcell" role="img" aria-label="{esc(v["basis"])}">'
                             f'<span class="bar"><span style="width:{width}"></span></span></span>')
            fig = esc(v["figure"])
            if v["kind"] == "compare":
                fig = f'<span class="from">{esc(v["before"])} →</span> {fig}'
            cells.append(f'<span class="fig">{fig}</span>')
            out.append("<li>" + "".join(cells) + "</li>")
        out.append("</ul>")
    else:
        out.append('<p class="none">없음</p>')
    out.append("</section>")

    # 바뀐 것
    out.append('<section class="part" aria-labelledby="h-changes"><h2 id="h-changes">바뀐 것</h2>')
    changes = data.get("changes") or []
    out.append('<ul class="plain">' + "".join(f"<li>{inline(c)}</li>" for c in changes) + "</ul>"
               if changes else '<p class="none">없음</p>')
    out.append("</section>")

    # 자동 검사 결과
    checks = data.get("checks") or []
    counts = {k: sum(1 for c in checks if c.get("status") == k) for k in STATUS}
    summary = f"통과 {counts['pass']} · 실패 {counts['fail']}" + (f" · 건너뜀 {counts['skip']}" if counts["skip"] else "")
    out.append(f'<section class="part" aria-labelledby="h-auto"><h2 id="h-auto">자동 검사 결과<span class="h2note">{summary}</span></h2>')
    if checks:
        index = evidence_index(data)
        out.append('<div class="wrap"><table><thead><tr><th>결과</th><th>검사</th><th>내용</th></tr></thead><tbody>')
        for c in checks:
            mark, w = STATUS.get(c.get("status"), ("?", text_of(c.get("status"))))
            # 명령과 경로는 보이지 않고 근거 파일 번호만 보인다
            nums = ref_numbers(c, index, ("source",))
            src = f'<span class="small">{refs_text(nums)}</span>' if nums else ""
            out.append(f"<tr><td><span class=\"st {esc(c.get('status'))}\">{mark} {w}</span></td>"
                       f"<td>{inline(c.get('name'))}</td><td>{inline(c.get('detail'))}{src}</td></tr>")
        out.append("</tbody></table></div>")
    else:
        out.append('<p class="none">없음</p>')
    out.append("</section>")

    # 위험과 남은 문제
    out.append('<section class="part" aria-labelledby="h-risks"><h2 id="h-risks">위험과 남은 문제</h2>')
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

    # 다음 단계
    out.append('<section class="part" aria-labelledby="h-next"><h2 id="h-next">다음 단계</h2>')
    nxt = data.get("next") or []
    out.append('<ol class="plain">' + "".join(f"<li>{inline(n)}</li>" for n in nxt) + "</ol>"
               if nxt else '<p class="none">없음</p>')
    out.append("</section>")

    # 근거 파일
    out.append('<section class="part" aria-labelledby="h-files"><h2 id="h-files">근거 파일</h2><ol class="files">')
    for i, e in enumerate(data.get("evidence") or [], 1):
        note = f'<span class="small">{inline(e.get("note"))}</span>' if e.get("note") else ""
        out.append(f'<li><span class="n">{i}</span><code class="path">{code_text(e.get("path"))}</code>{note}</li>')
    out.append("</ol></section>")

    # 결정을 기록하는 명령
    if dec.get("commands"):
        out.append('<section class="part cmds" aria-labelledby="h-cmds"><h2 id="h-cmds">결정을 기록하는 명령</h2>')
        out.append("<p>사람이 Claude Code 입력 창에서 직접 실행. 에이전트는 실행하지 않음</p>")
        out.append("<pre>" + "\n".join(esc(c) for c in dec["commands"]) + "</pre></section>")

    out.append("</main>")
    out.append("</body></html>")
    return "\n".join(out) + "\n"


# ── Markdown ────────────────────────────────────────────────────────────


def render_md(data: dict) -> str:
    stage = data.get("stage") if isinstance(data.get("stage"), dict) else {}
    flow = data.get("flow") or []
    word = unit_word(data)
    dec = data.get("decision") or {}
    lines = [f"# {data.get('title')}", "", text_of(data.get("workflow")), ""]
    if flow:
        steps = []
        for i, st in enumerate(flow, 1):
            name = f"{i} {st.get('name')}"
            steps.append(f"**{name}(지금)**" if st.get("id") == stage.get("id") else name)
        lines += [f"게이트: {' · '.join(steps)}", ""]
    if text_of(dec.get("question")).strip():
        lines += [f"이 {word}에서 정하는 것: **{dec.get('question')}**", ""]
    lines += [" · ".join(meta_parts(data)), "", "## 결론", "", text_of(data.get("conclusion")), "",
              "## 사람이 정할 것", ""]
    for o in dec.get("options") or []:
        lines.append(f"- {option_label(o)}: {o.get('effect')}")
    rec = dec.get("recommendation")
    if rec:
        label = text_of(rec.get("label")) or KIND_LABEL.get(rec.get("kind"), "")
        lines += ["", f"에이전트 의견: {label}. {rec.get('reason', '')}"]
    views_h = check_views(data)
    lines += ["", "## 사람이 확인할 것", "", check_summary(views_h), ""]
    for v in views_h:
        lines.append(f"- **{v['status']}** · {v['title']}" + (f" ({refs_text(v['refs'])})" if v["refs"] else ""))
        if v["finding"]:
            lines.append(f"  - 이번 실행: {v['finding']}")
        if v["criterion"]:
            lines.append(f"  - 기준: {v['criterion']}")
    metrics = data.get("metrics") or []
    views = [metric_view(m) for m in metrics]
    shared = shared_compare_label(views)
    lines += ["", "## 결과 수치", ""]
    if shared:
        lines += [f"화살표 앞: {shared}", ""]
    if metrics:
        lines += ["| 항목 | 값 | 뜻 |", "|---|---:|---|"]
        for m, v in zip(metrics, views):
            fig = f"{v['before']} → {v['figure']}" if v["kind"] == "compare" else v["figure"]
            lines.append(f"| {m.get('name')} | {fig} | {' · '.join(view_subs(v, shared))} |")
    else:
        lines.append("없음")
    lines += ["", "## 바뀐 것", ""] + ([f"- {c}" for c in data.get("changes") or []] or ["없음"])
    checks = data.get("checks") or []
    index = evidence_index(data)
    lines += ["", "## 자동 검사 결과", ""]
    for c in checks:
        mark, w = STATUS.get(c.get("status"), ("?", ""))
        nums = ref_numbers(c, index, ("source",))
        lines.append(f"- {mark} {w} · {c.get('name')} · {c.get('detail', '')}" + (f" ({refs_text(nums)})" if nums else ""))
    if not checks:
        lines.append("없음")
    lines += ["", "## 위험과 남은 문제", ""]
    risks = data.get("risks") or []
    lines += [f"- {r.get('level')} · {r.get('text')}" for r in risks] if risks else ["없음"]
    lines += ["", "## 다음 단계", ""] + ([f"{i}. {n}" for i, n in enumerate(data.get("next") or [], 1)] or ["없음"])
    lines += ["", "## 근거 파일", ""]
    for i, e in enumerate(data.get("evidence") or [], 1):
        lines.append(f"{i}. `{e.get('path')}`" + (f" · {e.get('note')}" if e.get("note") else ""))
    if dec.get("commands"):
        lines += ["", "## 결정을 기록하는 명령", "", "사람이 Claude Code 입력 창에서 직접 실행. 에이전트는 실행하지 않음",
                  "", "```", *dec["commands"], "```"]
    return "\n".join(lines) + "\n"


# ── 입구 ────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="render_report.py", description="단계 보고서를 검사하고 HTML 로 만든다(stage-report)")
    ap.add_argument("input")
    ap.add_argument("-o", "--output")
    ap.add_argument("--md")
    ap.add_argument("--gate")
    ap.add_argument("--workflow")
    ap.add_argument("--tone-scan")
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
    if not isinstance(data, dict):
        print("입력 JSON 은 객체({…})여야 합니다", file=sys.stderr)
        return 1
    rep = Report()
    if a.gate:
        try:
            frag = json.loads(Path(a.gate).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"--gate 파일을 읽지 못했습니다: {e}", file=sys.stderr)
            return 2
        data = merge_gate(data, frag, rep)
    if a.workflow:
        path = Path(a.workflow).expanduser()
        if not path.is_file():
            print(f"--workflow 정의 파일이 없습니다: {a.workflow}", file=sys.stderr)
            return 2
        wf = load_workflow(path, rep)
        if wf:
            data = apply_workflow(data, wf, rep)
    validate(data, rep)
    tone = lint_tone(data, rep, a.tone_scan)
    for e in rep.errors:
        print(f"오류: {e}", file=sys.stderr)
    for w in rep.warnings:
        print(f"경고: {w}", file=sys.stderr)
    if rep.errors or (a.strict and rep.warnings):
        print(f"만들지 않았습니다(오류 {len(rep.errors)}, 경고 {len(rep.warnings)})", file=sys.stderr)
        return 1
    if a.check:
        print(f"검사 통과(경고 {len(rep.warnings)}) · {tone}")
        return 0
    out = Path(a.output) if a.output else src.with_suffix(".html")
    out.write_text(render_html(data), encoding="utf-8")
    msg = f"보고서: {out}"
    if a.md:
        Path(a.md).write_text(render_md(data), encoding="utf-8")
        msg += f" · 요약: {a.md}"
    print(msg + f" · 경고 {len(rep.warnings)} · {tone}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
