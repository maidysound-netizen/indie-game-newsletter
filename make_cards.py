#!/usr/bin/env python3
"""브리핑을 카드뉴스 이미지(1080x1350)로 만든다.

Threads/Instagram 캐러셀로 한 번에 올릴 수 있는 형태.
사용법: python make_cards.py  -> out/cards/card-00.png ... card-05.png
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1350
BG = (18, 18, 32)
CARD = (32, 32, 54)
ACCENT = (124, 92, 255)
PINK = (255, 110, 180)
TEXT = (245, 245, 250)
MUTED = (175, 178, 200)

SANS = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
SANS_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


def font(size, bold=False):
    return ImageFont.truetype(SANS_BOLD if bold else SANS, size)


def wrap(draw, text, fnt, max_width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=fnt) <= max_width:
            line = trial
        else:
            if line:
                lines.append(line)
            # 한 단어가 너무 길면 글자 단위로 자른다
            while draw.textlength(word, font=fnt) > max_width:
                cut = max(1, int(len(word) * max_width / draw.textlength(word, font=fnt)))
                lines.append(word[:cut])
                word = word[cut:]
            line = word
    if line:
        lines.append(line)
    return lines


def draw_text(draw, text, x, y, fnt, fill, max_width, line_gap=14):
    for line in wrap(draw, text, fnt, max_width):
        draw.text((x, y), line, font=fnt, fill=fill)
        y += fnt.size + line_gap
    return y


def base(number_label):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    # 상단 액센트 바와 장식 원
    d.rectangle([0, 0, W, 18], fill=ACCENT)
    d.ellipse([W - 260, -140, W + 120, 240], fill=(44, 36, 84))
    d.ellipse([-160, H - 220, 180, H + 120], fill=(52, 30, 64))
    d.text((72, 64), "인디 게임 브리핑", font=font(40, bold=True), fill=PINK)
    from datetime import date
    d.text((72, 122), date.today().isoformat(), font=font(34), fill=MUTED)
    label_w = d.textlength(number_label, font=font(40, bold=True))
    d.rounded_rectangle([W - 72 - label_w - 44, 56, W - 72, 132], radius=38, fill=ACCENT)
    d.text((W - 72 - label_w - 22, 70), number_label, font=font(40, bold=True), fill=TEXT)
    return img, d


ITEMS = [
    ("Godot 4.8 RC 3\n릴리스 후보",
     "Godot 4.8의 세 번째 릴리스 후보가 나왔어요. RC 단계 테스트 덕분에 치명적인 회귀 몇 건을 놓치지 않고 잡았다고 해요.",
     "정식 출시가 가까우니, 쓰는 프로젝트는 RC로 미리 깨지는 변경이 없는지 확인해볼 때예요.",
     "Godot Engine"),
    ("Unity 7\n베타/프리뷰 공개",
     "Unity 7 프리뷰가 Unity Hub에 베타로 올라왔어요. 에디터에 CoreCLR이 드디어 올라가는 버전이라 전반적인 성능 향상이 기대돼요.",
     "메인 프로젝트를 바로 올리기보다, 복사본으로 열어보고 깨지는 곳부터 확인하는 게 안전해요.",
     "GameFromScratch"),
    ("Godot Wild Jam\n#100",
     "Godot 게임잼 Godot Wild Jam이 100회를 맞았어요. 작은 질문에서 시작해 8년이 됐다고 해요.",
     "짧은 게임잼은 프로토타입 검증용으로 좋아요. 다음 회차 일정이 뜨면 참가 여부를 미리 정해두세요.",
     "Godot Engine"),
    ("s&box 무료 전환\n새 C# 렌더러",
     "s&box 엔진이 12월 15일부터 무료로 풀렸어요. 2025년 2월 출시 당시엔 평가가 갈렸던 엔진이에요.",
     "무료로 풀린 엔진은 실험용 프로젝트로 만져보기 좋아요. 생태계 성숙도는 확인하고 들어가세요.",
     "GameFromScratch"),
    ("Unreal Engine 5.9\n출시, EULA 변경",
     "Epic이 Unreal Engine 5.9를 출시하면서 EULA에도 큰 변경을 했어요. 긍정적인 방향이라고 해요.",
     "라이선스 조건 변경은 수익 계산에 바로 닿아요. 출시 계획이 있으면 원문에서 변경점을 확인하세요.",
     "GameFromScratch"),
]


def cover(items=None):
    items = items or ITEMS
    img, d = base(f"오늘의 {len(items)}건")
    y = draw_text(d, "오늘 볼 만한\n인디 게임 소식 5건", 72, 300, font(92, bold=True), TEXT, W - 144, 20)
    y += 50
    for i, (title, *_rest) in enumerate(items, 1):
        one_line = title.replace("\n", " ")
        d.rounded_rectangle([72, y, W - 72, y + 104], radius=24, fill=CARD)
        d.text((108, y + 26), f"{i}", font=font(44, bold=True), fill=PINK)
        d.text((176, y + 28), one_line, font=font(40, bold=True), fill=TEXT)
        y += 128
    return img


def item_card(i, title, summary, why, source):
    img, d = base(f"{i} / 5")
    y = 280
    for line in title.split("\n"):
        d.text((72, y), line, font=font(84, bold=True), fill=TEXT)
        y += 112
    y += 36
    y = draw_text(d, summary, 72, y, font(46), (222, 224, 238), W - 144, 18)
    y += 48
    # why 박스
    why_lines = wrap(d, why, font(42), W - 144 - 72)
    box_h = 84 + len(why_lines) * 60 + 36
    d.rounded_rectangle([72, y, W - 72, y + box_h], radius=28, fill=CARD)
    d.rectangle([72, y, 88, y + box_h], fill=PINK)
    d.text((124, y + 32), "왜 중요한가", font=font(40, bold=True), fill=PINK)
    draw_text(d, why, 124, y + 100, font(42), TEXT, W - 144 - 72, 18)
    d.text((72, H - 160), f"출처: {source}", font=font(34), fill=MUTED)
    return img


def main():
    import argparse, json
    parser = argparse.ArgumentParser()
    parser.add_argument("--items-json", help="[{title, summary, why, source}] JSON 파일")
    args = parser.parse_args()
    items = ITEMS
    if args.items_json:
        data = json.loads(Path(args.items_json).read_text())
        items = [(d["title"], d["summary"], d["why"], d["source"]) for d in data]
    out = Path(__file__).parent / "out" / "cards"
    out.mkdir(parents=True, exist_ok=True)
    images = [cover(items)] + [item_card(i, *item) for i, item in enumerate(items, 1)]
    for i, img in enumerate(images):
        path = out / f"card-{i:02d}.png"
        img.save(path)
        print(path)
    # 미리보기용 연락 시트
    sheet = Image.new("RGB", (W // 2 * 3, H // 2 * 2), BG)
    for i, img in enumerate(images):
        sheet.paste(img.resize((W // 2, H // 2)), ((i % 3) * W // 2, (i // 3) * H // 2))
    sheet.save(out / "contact-sheet.png")
    print(out / "contact-sheet.png")


if __name__ == "__main__":
    main()
