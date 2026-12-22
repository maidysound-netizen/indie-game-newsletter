#!/usr/bin/env python3
"""
인디 게임 개발자 뉴스레터 에이전트

나는 인디 게임 개발자에게 엔진 업데이트·게임잼·플랫폼 정책 소식을
매일 아침 보낸다. 독자는 이 소식을 보고 오늘 작업에 반영할지 정할 수 있다.

LangGraph 노드 그래프:
  collect -> select -> (뽑힌 기사 없으면 publish) -> report -> verify
  -> (불합격 있으면 rewrite -> verify, 1회) -> publish

- collect : 공식 RSS 3곳(itch.io / Godot / GameFromScratch)에서 수집
- select  : 항목별 점수 + 소스 다양성으로 3~5건 선별, 탈락 이유 기록
- report  : headline / summary / why 세 칸 작성 (OpenAI 키가 있으면 LLM, 없으면 추출식)
- verify  : 숫자·버전은 코드로 원문 대조, 실패 시 1회 재작성 후에도 실패하면 건너뜀
- publish : Discord 카드 전송 + Threads에 바로 올릴 수 있는 글(500자 이내 체인) 생성

사용법:
  DRY_RUN=1 python newsletter.py          # 보내지 않고 결과만 확인 (짝 리뷰용)
  python newsletter.py --dry-run --days 14   # 하루 창 대신 최근 14일로 확인
  DISCORD_WEBHOOK_URL=... python newsletter.py   # 실제 발행
  python newsletter.py --self-test-verify        # 검수가 틀린 요약을 잡는지 테스트

키는 환경변수로만 받는다. 코드와 저장소에 키/웹훅을 적지 않는다.
"""

import argparse
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TypedDict
from xml.etree import ElementTree as ET

import requests
from langgraph.graph import END, START, StateGraph

# ---------------------------------------------------------------- 설정

SOURCES = [
    ("itch.io", "https://itch.io/blog.rss"),
    ("Godot Engine", "https://godotengine.org/rss.xml"),
    ("GameFromScratch", "https://gamefromscratch.com/feed/"),
]

# 선별 기준: 독자(인디 게임 개발자)가 오늘 작업에 반영할 만한 소식인가
# 카테고리별 키워드와 가중치. 점수와 탈락 이유를 기록으로 남긴다.
CATEGORIES = [
    ("릴리스/업데이트", 3, ["release", "released", "update", "version", "beta", "stable", "patch", "launch"]),
    ("게임잼/공모", 3, ["game jam", "jam", "contest", "competition", "submission", "deadline"]),
    ("플랫폼 정책/수익", 3, ["policy", "fee", "revenue", "payout", "store", "steam", "pricing", "tax"]),
    ("엔진/도구", 2, ["engine", "editor", "tool", "plugin", "sdk", "api", "godot", "unity", "unreal", "blender"]),
    ("튜토리얼/사례", 1, ["tutorial", "guide", "how to", "devlog", "postmortem", "case study"]),
]
PENALTY = [("세일/번들 홍보", -2, ["sale", "bundle", "discount", "% off", "giveaway"])]

MIN_SUMMARY = 60          # 이보다 짧은 요약은 브리핑 근거로 쓰지 않는다
THREADS_LIMIT = 500       # Threads 게시물 글자 수 제한
DEFAULT_MODEL = "gpt-4.1-mini"   # OPENAI_MODEL 환경변수로 바꿀 수 있다
KST = timezone(timedelta(hours=9))


# ---------------------------------------------------------------- 유틸

def load_dotenv(path=Path(__file__).with_name(".env")):
    """같은 폴더의 .env를 읽어 환경변수로 넣는다 (이미 있는 환경변수가 우선)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        if value.strip():
            os.environ.setdefault(name, value)


def env(name):
    """환경변수를 읽되, 복사할 때 딸려 온 공백·줄바꿈(\\r 포함)·따옴표를 벗겨낸다.
    키 앞뒤에 이런 글자가 붙으면 OpenAI/Discord가 401을 돌려준다."""
    value = (os.environ.get(name) or "").strip().strip("\"'").strip()
    return value or None


def strip_tags(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse_date(value):
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except Exception:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def link_key(url):
    return re.sub(r"utm_\w+=[^&]*&?", "", url or "").rstrip("?&/")


MONTHS = {  # 영어 달 이름 → 숫자 ("may"는 조동사와 겹쳐서 뺀다)
    "jan": "1", "january": "1", "feb": "2", "february": "2", "mar": "3", "march": "3",
    "apr": "4", "april": "4", "jun": "6", "june": "6", "jul": "7", "july": "7",
    "aug": "8", "august": "8", "sep": "9", "sept": "9", "september": "9",
    "oct": "10", "october": "10", "nov": "11", "november": "11", "dec": "12", "december": "12",
}


def numbers_in(text):
    """버전·금액·날짜처럼 틀리면 안 되는 숫자 토큰을 뽑는다."""
    return set(re.findall(r"\d+(?:[.,]\d+)*%?", text or ""))


def source_numbers(text):
    """원문 숫자 + 영어 달 이름을 숫자로 바꾼 것 (Dec 15th → '12월 15일'은 번역이지 새 사실이 아니다)."""
    words = set(re.findall(r"[a-z]+", (text or "").lower()))
    return numbers_in(text) | {MONTHS[w] for w in words if w in MONTHS}


# ---------------------------------------------------------------- 1. collect

def load_feed(name, url, timeout=20):
    resp = requests.get(url, timeout=timeout, headers={"User-Agent": "indie-game-newsletter/1.0"})
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    items = []
    # RSS 2.0 (channel/item)과 Atom (entry) 모두 처리
    nodes = root.findall(".//item")
    if not nodes:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        nodes = root.findall(".//a:entry", ns)
    for node in nodes:
        def text_of(*tags):
            for tag in tags:
                el = node.find(tag)
                if el is not None and el.text:
                    return el.text.strip()
                el = node.find(f"a:{tag}", {"a": "http://www.w3.org/2005/Atom"})
                if el is not None and el.text:
                    return el.text.strip()
            return ""
        link = text_of("link")
        if not link:  # Atom은 link href 속성
            el = node.find("a:link", {"a": "http://www.w3.org/2005/Atom"})
            link = el.get("href", "") if el is not None else ""
        summary = strip_tags(text_of("description", "summary", "content"))
        title = strip_tags(text_of("title"))
        # 일부 피드는 요약 앞에 "사이트명 + 제목"을 반복한다. 앞부분 중복 제거
        for prefix in (f"GameFromScratch.com {title} ", f"{title} "):
            if summary.startswith(prefix):
                summary = summary[len(prefix):]
                break
        items.append({
            "title": title,
            "url": link,
            "source": name,
            "at": parse_date(text_of("pubDate", "published", "updated")),
            "summary": summary,
        })
    return items


PUBLISH_HOUR, PUBLISH_MINUTE = 7, 30   # 매일 발행 시각 (KST)


def daily_window(now=None):
    """어제 07:30 ~ 오늘 07:30 (KST). 예약 실행이 몇 분 늦게 돌아도 창은 그대로라
    같은 기사가 이틀 연속 실리거나 사이에 빠지는 일이 없다."""
    now = (now or datetime.now(timezone.utc)).astimezone(KST)
    end = now.replace(hour=PUBLISH_HOUR, minute=PUBLISH_MINUTE, second=0, microsecond=0)
    if now < end:
        end -= timedelta(days=1)
    return end - timedelta(days=1), end


def collect(state):
    days = state["days"]
    if days:  # --days N: 지금부터 N일 전까지 (수동 확인용)
        start, end = datetime.now(timezone.utc) - timedelta(days=days), None
        label = f"최근 {days}일"
    else:     # 기본: 하루 창. 매일 새로 나온 기사만
        start, end = daily_window()
        label = f"{start:%m/%d %H:%M}~{end:%m/%d %H:%M} KST"
    items, dead = [], []
    for name, url in SOURCES:
        try:
            feed_items = load_feed(name, url)
        except Exception as exc:  # 한 소스가 죽어도 전체는 멈추지 않는다
            dead.append(name)
            state["log"].append(f"[collect] {name} 응답 없음 ({type(exc).__name__}) - 건너뜀")
            continue
        # 날짜 없는 글은 매일 다시 잡히므로 빼고, 창 안에 나온 글만 쓴다
        fresh = [it for it in feed_items
                 if it["at"] is not None and it["at"] >= start and (end is None or it["at"] < end)]
        state["log"].append(f"[collect] {name}: 피드 {len(feed_items)}건 중 {label} {len(fresh)}건")
        items += fresh
    # 중복 제거 (같은 주소는 한 번만)
    seen, unique = set(), []
    for it in items:
        key = link_key(it["url"])
        if key and key not in seen:
            seen.add(key)
            unique.append(it)
    state["collected"] = unique
    state["dead_sources"] = list(dead)
    state["log"].append(
        f"[collect] 총 {len(unique)}건 수집" + (f", 응답 없음 {dead}" if dead else ", 응답 없음 없음"))
    return state


# ---------------------------------------------------------------- 2. select

def score_item(item, now):
    text = f"{item['title']} {item['summary']}".lower()
    score, reasons = 0, []
    for label, weight, keywords in CATEGORIES + PENALTY:
        hit = [kw for kw in keywords if kw in text]
        if hit:
            score += weight
            reasons.append(f"{label}({weight:+d}: {', '.join(hit[:2])})")
    if item["at"]:
        age_days = (now - item["at"]).days
        if age_days <= 2:
            score += 2
            reasons.append("최근 2일(+2)")
        elif age_days <= 7:
            score += 1
            reasons.append("최근 7일(+1)")
    if len(item["summary"]) < MIN_SUMMARY:
        score -= 2
        reasons.append(f"요약 짧음({len(item['summary'])}자, -2)")
    return score, reasons


def select(state):
    now = datetime.now(timezone.utc)
    scored = []
    for item in state["collected"]:
        score, reasons = score_item(item, now)
        scored.append({**item, "score": score, "score_reasons": reasons})
    scored.sort(key=lambda x: x["score"], reverse=True)

    # 같은 사건 중복 방지: 같은 엔진+버전(예: Godot 4.8 RC와 Godot 4.8 출시)은 하나만
    def event_key(item):
        m = re.search(r"(godot|unity|unreal|phaser|gamemaker)\D{0,12}(\d+\.\d+)",
                      item["title"].lower())
        return m.groups() if m else None

    # 소스 다양성: 한 소스에서 최대 2건까지만 뽑아 3개 소스가 골고루 들어가게
    picked, per_source, rejected = [], {}, []
    for item in scored:
        if event_key(item) and event_key(item) in {event_key(p) for p in picked}:
            rejected.append({**item, "reject_reason": "같은 사건 중복 (엔진+버전 동일)"})
        elif len(picked) >= state["limit"]:
            rejected.append({**item, "reject_reason": "상위 건수 초과"})
        elif per_source.get(item["source"], 0) >= 2:
            rejected.append({**item, "reject_reason": f"{item['source']}에서 이미 2건 선별"})
        elif item["score"] <= 0:
            rejected.append({**item, "reject_reason": "기준 점수 미달"})
        else:
            picked.append(item)
            per_source[item["source"]] = per_source.get(item["source"], 0) + 1
    # 2차 보충: 상한 때문에 limit에 못 미치면 소스당 3건까지 풀어 채운다
    # (기준 점수 미달은 끝까지 제외. 보충된 건은 기록에 표시)
    if len(picked) < state["limit"]:
        for item in list(rejected):
            if len(picked) >= state["limit"]:
                break
            if item["reject_reason"] in ("기준 점수 미달",) or "같은 사건" in item["reject_reason"]:
                continue
            if per_source.get(item["source"], 0) >= 3:
                continue
            item = {**item, "score_reasons": item["score_reasons"] + ["2차 보충(소스 상한 완화)"]}
            picked.append(item)
            per_source[item["source"]] = per_source.get(item["source"], 0) + 1
            rejected.remove(next(r for r in rejected if r["url"] == item["url"]))

    state["picked"] = picked
    state["selection_record"] = [
        {"title": p["title"], "source": p["source"], "score": p["score"],
         "reasons": p["score_reasons"], "result": "선별"}
        for p in picked
    ] + [
        {"title": r["title"], "source": r["source"], "score": r["score"],
         "reasons": r["score_reasons"], "result": f"탈락: {r['reject_reason']}"}
        for r in rejected
    ]
    state["log"].append(f"[select] 후보 {len(scored)}건 중 {len(picked)}건 선별 "
                         f"(점수 {sorted([p['score'] for p in picked], reverse=True)})")
    for r in rejected[:5]:
        state["log"].append(f"[select] 탈락 예: {r['title'][:50]} (점수 {r['score']}, {r['reject_reason']})")
    return state


# ---------------------------------------------------------------- LLM (선택)

# LLM 호출이 실패하면(키 거부 401 등) 이번 실행 동안은 다시 부르지 않고 추출식으로 간다.
LLM_STATUS = {"disabled": False, "reason": ""}


def llm_json(system, user):
    """OpenAI 키가 있을 때만 호출. 없거나 호출이 실패하면 None을 돌려 추출식 경로로 간다."""
    key = env("OPENAI_API_KEY")
    if not key or LLM_STATUS["disabled"]:
        return None
    try:
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": env("OPENAI_MODEL") or DEFAULT_MODEL, "temperature": 0,
                  "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": user}]},
            timeout=60)
        if resp.status_code == 401:
            # 키가 틀렸거나, 폐기됐거나, 다른 조직/프로젝트 키일 때. 뉴스레터는 멈추지 않는다.
            raise RuntimeError("OpenAI가 키를 거부함 (401 Unauthorized) - "
                               f"OPENAI_API_KEY 확인 필요 (sk-…{key[-4:]}, {len(key)}자)")
        resp.raise_for_status()
        return json.loads(resp.json()["choices"][0]["message"]["content"])
    except Exception as exc:
        LLM_STATUS["disabled"] = True
        LLM_STATUS["reason"] = str(exc)[:200]
        print(f"[llm] 호출 실패 → 이번 실행은 추출식으로 진행: {LLM_STATUS['reason']}",
              file=sys.stderr)
        return None


# ---------------------------------------------------------------- 3. report

WHY_BY_CATEGORY = {
    "릴리스/업데이트": "쓰는 도구/엔진의 새 버전이면 업그레이드 시점과 깨지는 변경을 미리 확인할 수 있어요.",
    "게임잼/공모": "마감이 있는 기회라, 참가할지 지금 정해야 준비 시간을 확보할 수 있어요.",
    "플랫폼 정책/수익": "수수료·정책 변화는 출시 계획과 수익 계산에 바로 영향을 줘요.",
    "엔진/도구": "작업 흐름을 줄여줄 도구인지, 지금 프로젝트에 붙일 가치가 있는지 판단할 재료예요.",
    "튜토리얼/사례": "다른 개발자의 시행착오를 빌려 같은 실수를 피할 수 있어요.",
}


def draft(item, feedback=None):
    given = item["summary"]
    fix = f"\n\n[이전 답이 검수에서 걸린 이유 - 이 부분을 고쳐서 다시 쓰세요]\n{feedback}" if feedback else ""
    out = llm_json(
        "당신은 인디 게임 개발자를 위한 뉴스레터 편집자입니다. "
        "받은 요약에 있는 내용만으로 한국어 브리핑을 씁니다. "
        "headline, summary, why 세 칸을 JSON으로 답하세요. "
        "why는 독자에게 어떤 의미인지 한 문장, 새 숫자나 사실을 만들지 마세요.",
        f"[제목]\n{item['title']}\n\n[받은 요약]\n{given}{fix}")
    if out and out.get("headline") and out.get("summary"):
        return {"headline": out["headline"], "summary": out["summary"],
                "why": out.get("why", ""), "given": given, "item": item, "writer": "llm"}
    # 추출식 폴백: 요약 앞 두 문장 + 카테고리 기반 why
    sentences = re.split(r"(?<=[.!?])\s+", given)
    summary = " ".join(sentences[:2])[:300]
    category = next((label for label, _, _ in CATEGORIES
                     if any(label in r for r in item["score_reasons"])), None)
    return {"headline": item["title"], "summary": summary,
            "why": WHY_BY_CATEGORY.get(category, "인디 개발 작업에 참고할 소식이에요."),
            "given": given, "item": item, "writer": "extractive"}


def report(state):
    drafted = []
    for item in state["picked"]:
        if len(item["summary"]) < MIN_SUMMARY:
            state["log"].append(f"[report] 요약이 짧아 제외: {item['title'][:50]}")
            continue
        drafted.append(draft(item))
    state["drafted"] = drafted
    state["pending"], state["verified"], state["failed"], state["attempt"] = list(drafted), [], [], 0
    if LLM_STATUS["disabled"]:
        state["log"].append(f"[report] LLM 사용 못 함, 추출식으로 대체: {LLM_STATUS['reason']}")
    state["log"].append(f"[report] 브리핑 {len(drafted)}건 작성 "
                         f"(작성 방식: {sorted({d['writer'] for d in drafted}) or '없음'})")
    return state


# ---------------------------------------------------------------- 4. verify

def check(d):
    """근거(받은 요약)와 대조. (통과 여부, 실패 이유 목록)"""
    problems = []
    given_numbers = source_numbers(d["given"] + " " + d["item"]["title"])
    for field in ("headline", "summary"):
        extra = numbers_in(d[field]) - given_numbers
        if extra:
            problems.append(f"{field}에 근거에 없는 숫자 {sorted(extra)}")
    why_extra = numbers_in(d["why"]) - given_numbers
    if why_extra:
        problems.append(f"why에 새 사실로 보이는 숫자 {sorted(why_extra)}")
    if not d["item"]["url"]:
        problems.append("원문 링크 없음")
    if len(d["summary"]) < 20:
        problems.append("요약이 너무 짧음")
    # LLM 판정 (키가 있을 때): 과장/잘못된 해석 검사
    verdict = llm_json(
        "브리핑이 받은 요약으로 뒷받침되는지 검사하세요. "
        "headline과 summary는 받은 요약에 근거해야 합니다. 번역, 날짜·단위 표기 바꾸기는 문제가 아닙니다. "
        "why는 독자(인디 게임 개발자)에게 어떤 의미인지 말하는 해석·조언 칸이라, "
        "해석이나 권유가 들어가는 것은 합격입니다. "
        "why가 받은 요약에 없는 새 숫자·회사/사람 이름·날짜·출시 여부를 사실처럼 주장할 때만 불합격입니다. "
        '{"pass": true/false, "reason": "이유"} JSON으로 답하세요.',
        f"[받은 요약]\n{d['given']}\n\n[headline]\n{d['headline']}\n"
        f"[summary]\n{d['summary']}\n[why]\n{d['why']}")
    if verdict is not None and not verdict.get("pass", True):
        problems.append(f"LLM 검수 불합격: {verdict.get('reason', '')}")
    return (not problems), problems


MAX_REWRITE = 1   # 검수에 떨어진 건을 다시 쓰는 횟수


def verify(state):
    """검수 노드: 대기 중인 초안을 근거와 대조해 통과/불합격으로 나눈다."""
    failed = []
    for d in state["pending"]:
        ok, problems = check(d)
        if ok:
            state["verified"].append(d)
            if state["attempt"]:
                state["log"].append(f"[verify] 재작성 후 통과: {d['headline'][:40]}")
        elif state["attempt"] < MAX_REWRITE:
            state["log"].append(f"[verify] 불합격: {d['headline'][:40]} - {problems} → rewrite 노드로")
            failed.append((d, problems))
        else:
            state["log"].append(f"[verify] 재작성 후에도 불합격 {problems} → 건너뜀 (발행은 계속)")
    state["pending"], state["failed"] = [], failed
    if not failed:
        state["log"].append(f"[verify] {len(state['drafted'])}건 중 {len(state['verified'])}건 통과")
    return state


def rewrite(state):
    """재작성 노드: 걸린 이유를 알려 주고 다시 쓴다 (키가 없으면 추출식). 다시 verify로 간다."""
    state["attempt"] += 1
    for d, problems in state["failed"]:
        retry = draft({**d["item"], "summary": d["given"]}, feedback="; ".join(problems))
        retry["writer"] = retry["writer"] + "-retry"
        state["pending"].append(retry)
    state["log"].append(f"[rewrite] {len(state['pending'])}건 재작성 ({state['attempt']}회차) → verify로")
    state["failed"] = []
    return state


# ---------------------------------------------------------------- 5. publish

def build_embeds(day, articles):
    embeds = [{"title": f"🎮 인디 게임 브리핑 {day}",
               "description": "엔진 업데이트·게임잼·플랫폼 정책 중 오늘 볼 만한 소식이에요.",
               "color": 0x7C5CFF}]
    for i, d in enumerate(articles, 1):
        embeds.append({
            "title": f"{i}. {d['headline']}"[:256],
            "url": d["item"]["url"],
            "description": (d["summary"] + (f"\n\n💡 {d['why']}" if d["why"] else ""))[:4096],
            "footer": {"text": f"{d['item']['source']} · 선별 점수 {d['item']['score']}"},
            "color": 0x2B2D42,
        })
    return embeds


def build_threads_posts(day, articles):
    """Threads에 그대로 올릴 수 있는 글 체인. 각 글 500자 이내."""
    posts = [f"🎮 인디 게임 브리핑 {day}\n\n"
             f"엔진 업데이트·게임잼·플랫폼 정책 중 오늘 볼 만한 {len(articles)}건 골랐어요. "
             f"아래 스레드로 이어집니다 👇\n\n#인디게임 #게임개발"]
    for i, d in enumerate(articles, 1):
        text = (f"{i}/{len(articles)} {d['headline']}\n\n"
                f"{d['summary']}\n\n" + (f"💡 {d['why']}\n\n" if d["why"] else "") +
                f"출처: {d['item']['source']}\n{d['item']['url']}")
        if len(text) > THREADS_LIMIT:  # 요약부터 줄여서 제한 안에 맞춘다
            overflow = len(text) - THREADS_LIMIT
            cut = max(40, len(d["summary"]) - overflow - 1)
            text = (f"{i}/{len(articles)} {d['headline']}\n\n"
                    f"{d['summary'][:cut]}…\n\n" + (f"💡 {d['why']}\n\n" if d["why"] else "") +
                    f"출처: {d['item']['source']}\n{d['item']['url']}")
        posts.append(text[:THREADS_LIMIT])
    return posts


def drop_repeated_why(articles):
    """추출식 경로는 같은 분류면 why 문장이 똑같다. 같은 문장은 처음 한 번만 남긴다."""
    seen, out = set(), []
    for d in articles:
        if d["why"] in seen:
            d = {**d, "why": ""}
        else:
            seen.add(d["why"])
        out.append(d)
    return out


def build_caption(day, articles):
    """카드 이미지와 함께 보낼 짧은 글: 제목과 원문 링크 (카드는 그림이라 링크를 못 누르므로)."""
    lines = [f"🎮 **인디 게임 브리핑 {day}**", ""]
    for i, d in enumerate(articles, 1):
        lines.append(f"{i}. {d['headline']}\n<{d['item']['url']}>")
    return "\n".join(lines)[:2000]


def build_cards(day, articles, out_dir):
    """카드뉴스 이미지(표지 + 기사별)를 out/cards에 만들고 경로 목록을 돌려준다."""
    from make_cards import render
    cards_dir = Path(out_dir) / "cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    for old in cards_dir.glob("card-*.png"):
        old.unlink()
    items = [(d["headline"], d["summary"], d["why"], d["item"]["source"]) for d in articles]
    paths = []
    for i, img in enumerate(render(items, day)):
        path = cards_dir / f"card-{i:02d}.png"
        img.save(path, optimize=True)
        paths.append(path)
    return paths


def publish(state):
    day = datetime.now(KST).strftime("%Y-%m-%d")
    articles = drop_repeated_why(state.get("verified", []))
    out_dir = Path(state["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    # Threads용 글은 항상 파일로 남긴다 (그대로 복사해 올릴 수 있게)
    threads_posts = build_threads_posts(day, articles) if articles else \
        [f"🎮 인디 게임 브리핑 {day}\n\n오늘은 새로 볼 만한 소식이 없어요. 내일 다시 골라올게요."]
    (out_dir / "threads_post.txt").write_text(
        "\n\n--- (다음 글) ---\n\n".join(threads_posts), encoding="utf-8")
    state["threads_posts"] = threads_posts
    state["log"].append(f"[publish] Threads용 글 {len(threads_posts)}개 생성 "
                         f"(최대 {max(len(p) for p in threads_posts)}자) → out/threads_post.txt")

    if not articles:
        return publish_empty(state, day, out_dir)

    # 카드뉴스 이미지. 만들지 못하면(글꼴 없음 등) 글 카드(embed)로 대신 보낸다
    try:
        cards = build_cards(day, articles, out_dir)
        state["log"].append(f"[publish] 카드뉴스 {len(cards)}장 생성 → {out_dir}/cards/")
    except Exception as exc:
        cards = []
        state["log"].append(f"[publish] 카드 생성 실패 ({exc}) → 글 카드로 대신 보냄")

    webhook = env("DISCORD_WEBHOOK_URL")
    if state["dry_run"] or not webhook:
        state["log"].append("[publish] dry-run: Discord로 보내지 않음")
        return state
    if cards:
        files = {f"files[{i}]": (p.name, p.read_bytes(), "image/png") for i, p in enumerate(cards)}
        payload = {"content": build_caption(day, articles), "flags": 4}  # 4 = 링크 미리보기 끄기
        resp = requests.post(webhook, data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                             files=files, timeout=60)
    else:
        resp = requests.post(webhook, json={"embeds": build_embeds(day, articles)}, timeout=20)
    if resp.status_code == 401:
        raise SystemExit("[publish] Discord가 웹훅을 거부함 (401) - 웹훅이 삭제됐거나 주소의 토큰 부분이 "
                         "잘렸어요. Discord 채널 설정 > 연동 > 웹후크에서 주소를 다시 복사하세요.")
    resp.raise_for_status()
    state["log"].append(f"[publish] Discord 발행 완료 (응답 {resp.status_code}, "
                         f"{'카드 ' + str(len(cards)) + '장' if cards else '글 카드'}, {len(articles)}건)")
    return state


def publish_empty(state, day, out_dir):
    """새 기사가 없는 날: '오늘은 새 소식이 없어요' 카드 1장을 보낸다."""
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from make_cards import empty_card
        card_dir = out_dir / "cards"
        card_dir.mkdir(parents=True, exist_ok=True)
        card = card_dir / "card-00.png"
        dead = set(state.get("dead_sources", []))
        alive = [name for name, _ in SOURCES if name not in dead] or [name for name, _ in SOURCES]
        empty_card(day, " · ".join(alive)).save(card)
        state["log"].append(f"[publish] 새로 실을 기사가 없어 '오늘은 새 소식이 없어요' 카드 1장 생성 → {card}")
    except Exception as exc:
        state["log"].append(f"[publish] 새 소식 없음 카드 생성 실패 ({exc}) → Discord에는 보내지 않음")
        return state
    webhook = env("DISCORD_WEBHOOK_URL")
    if state["dry_run"] or not webhook:
        state["log"].append("[publish] dry-run: Discord로 보내지 않음")
        return state
    payload = {"content": f"🎮 인디 게임 브리핑 {day} · 오늘은 새 소식이 없어요"}
    resp = requests.post(webhook, data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                         files={"files[0]": (card.name, card.read_bytes(), "image/png")}, timeout=60)
    if resp.status_code == 401:
        raise SystemExit("[publish] Discord가 웹훅을 거부함 (401) - 웹후크 주소를 다시 복사하세요.")
    resp.raise_for_status()
    state["log"].append(f"[publish] Discord 발행 완료 (응답 {resp.status_code}, 새 소식 없음 안내 카드 1장)")
    return state


# ---------------------------------------------------------------- 실행

# ---------------------------------------------------------------- LangGraph 그래프

class State(TypedDict, total=False):
    days: int
    limit: int
    dry_run: bool
    out_dir: str
    log: list
    collected: list
    dead_sources: list
    picked: list
    selection_record: list
    drafted: list
    pending: list
    verified: list
    failed: list
    attempt: int
    threads_posts: list


def after_select(state):
    """뽑힌 기사가 없으면 작성·검수를 건너뛰고 바로 발행 노드로 (발행 노드가 '보낼 게 없음' 처리)."""
    return "report" if state.get("picked") else "publish"


def after_verify(state):
    """불합격이 있으면 rewrite 노드로 한 번 돌아가고, 없으면 발행으로."""
    return "rewrite" if state.get("failed") else "publish"


def build_graph():
    g = StateGraph(State)
    for name, node in (("collect", collect), ("select", select), ("report", report),
                       ("verify", verify), ("rewrite", rewrite), ("publish", publish)):
        g.add_node(name, node)
    g.add_edge(START, "collect")
    g.add_edge("collect", "select")
    g.add_conditional_edges("select", after_select, {"report": "report", "publish": "publish"})
    g.add_edge("report", "verify")
    g.add_conditional_edges("verify", after_verify, {"rewrite": "rewrite", "publish": "publish"})
    g.add_edge("rewrite", "verify")
    g.add_edge("publish", END)
    return g.compile()


def run(days=0, limit=5, dry_run=True, out_dir="out"):
    state = build_graph().invoke({"days": days, "limit": limit, "dry_run": dry_run,
                                  "out_dir": out_dir, "log": []})
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    Path(out_dir, "run_log.json").write_text(json.dumps(
        {"log": state["log"], "selection_record": state.get("selection_record", [])},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def self_test_verify():
    """일부러 틀린 요약을 넣어 검수가 잡는지 확인한다."""
    item = {"title": "Godot 4.5 released", "url": "https://example.com",
            "source": "Godot Engine", "score": 5, "score_reasons": []}
    wrong = {"headline": "Godot 9.9 출시, 다운로드 300만 돌파",
             "summary": "Godot 9.9가 출시됐고 300만 다운로드를 기록했다.",
             "why": "내년에 유료화될 예정이라 지금 받아두세요.",
             "given": "Godot 4.5 is now available with new editor features.",
             "item": item, "writer": "test"}
    ok, problems = check(wrong)
    print(f"틀린 요약 검수 결과: {'통과(문제!)' if ok else '불합격(정상)'} {problems}")
    return 0 if not ok else 1


def main():
    parser = argparse.ArgumentParser(description="인디 게임 뉴스레터 에이전트")
    parser.add_argument("--days", type=int, default=0,
                        help="최근 며칠치 수집할지 (기본 0 = 어제 07:30~오늘 07:30 KST만)")
    parser.add_argument("--limit", type=int, default=5, help="선별할 최대 건수 (3~5)")
    parser.add_argument("--dry-run", action="store_true", help="보내지 않고 결과만 확인")
    parser.add_argument("--out-dir", default="out")
    parser.add_argument("--self-test-verify", action="store_true")
    parser.add_argument("--graph", action="store_true", help="LangGraph 구조도(mermaid)만 출력")
    args = parser.parse_args()
    load_dotenv()

    if args.graph:
        print(build_graph().get_graph().draw_mermaid())
        return 0

    if args.self_test_verify:
        return self_test_verify()

    dry_run = args.dry_run or env("DRY_RUN") == "1" or not env("DISCORD_WEBHOOK_URL")
    state = run(days=args.days, limit=max(3, min(5, args.limit)),
                dry_run=dry_run, out_dir=args.out_dir)
    for line in state["log"]:
        print(line)
    print("\n--- Threads용 글 미리보기 ---")
    for post in state["threads_posts"]:
        print(post)
        print("---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
