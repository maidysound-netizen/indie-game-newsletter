#!/usr/bin/env python3
"""디스코드 웹후크로 카드뉴스를 게시한다. 웹후크 URL은 stdin 첫 줄로 받는다(파일/인자에 남기지 않음)."""
import json
import sys
from pathlib import Path

import requests

CAPTION = """🎮 인디 게임 브리핑 2026-12-21

엔진 업데이트·게임잼·플랫폼 정책 중 오늘 볼 만한 5건을 카드로 정리했어요.
1. Godot 4.8 RC 3 릴리스 후보
2. Unity 7 베타/프리뷰 공개
3. Godot Wild Jam #100
4. s&box 무료 전환, 새 C# 렌더러
5. Unreal Engine 5.9 출시, EULA 변경

이 브리핑은 제가 만든 뉴스레터 에이전트가 수집·선별·검수한 결과예요.
https://github.com/maidysound-netizen/indie-game-newsletter"""


def main():
    webhook = sys.stdin.readline().strip()
    if not webhook.startswith("https://discord.com/api/webhooks/"):
        print("invalid webhook url")
        return 1
    cards = sorted((Path(__file__).parent / "out" / "cards").glob("card-0*.png"))
    files = {f"files[{i}]": (p.name, p.read_bytes(), "image/png") for i, p in enumerate(cards)}
    payload = {"content": CAPTION, "username": "인디 게임 브리핑"}
    resp = requests.post(
        webhook,
        params={"wait": "true"},
        data={"payload_json": json.dumps(payload, ensure_ascii=False)},
        files=files,
        timeout=60,
    )
    print("status", resp.status_code)
    if resp.ok:
        data = resp.json()
        print("message_id", data.get("id"))
        print("channel_id", data.get("channel_id"))
        print("attachments", len(data.get("attachments", [])))
        return 0
    print(resp.text[:500])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
