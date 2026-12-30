from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from gsuid_core.pool import to_thread

from ..utils.image import TEXT_PATH as SHARED_PATH, GREY as BAR_GREY, get_footer, get_small_logo, get_square_avatar_path
from ..utils.imagetool import draw_base_info_bg
from ..utils.fonts.waves_fonts import FONT_BACK_PATH, waves_font_26, waves_font_42
from ..utils.resource.RESOURCE_PATH import PHANTOM_PATH, ROLE_PILE_PATH

TEXT_PATH = Path(__file__).parent / "texture2d"
FONTS = FONT_BACK_PATH.parent

WIDTH, PAD, SIDE = 1200, 48, 380
INK, GREY, LINE, PAPER, GOLD, AMBER = "#14161b", "#6b717c", "#d3d6dc", "#f5f6f7", "#ffc94d", "#9a6500"
UP, DOWN, MARK = "#2f7a57", "#b04a3a", "#f0ddd8"
SOFT, MUTE, DIM, SEAM = "#4c515b", "#969ca8", "#a9aeb8", "#474c57"


@lru_cache(maxsize=None)
def cjk(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / "SourceHanSansCN-Bold.ttc"), size, index=2)


@lru_cache(maxsize=None)
def num(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / ("Oswald-Bold.ttf" if bold else "Oswald-Medium.ttf")), size)


def stand(lineup: list) -> list:
    """封面分格：每人一格，官方立绘构图统一，按比例取脸就能对齐"""
    count = len(lineup)
    if count < 2:
        return []
    width, art = (WIDTH - 6 * (count - 1)) / count, {2: 880, 3: 760, 4: 660}.get(count, 600)
    return [
        {"row": r, "x": round((width + 6) * k), "width": round(width), "art": art, "left": round(width / 2 - art * 0.48), "top": round(170 - art * 0.415)}
        for k, r in enumerate(lineup)
    ]


def image_path(kind: str, key) -> Path:
    if kind == "head":
        return get_square_avatar_path(key)
    path = {
        "pile": ROLE_PILE_PATH / f"role_pile_{key}.png",
        "echo": PHANTOM_PATH / f"phantom_{key}.png",
        "set": SHARED_PATH / "attribute_effect" / f"attr_{key}.png",
    }[kind]
    if path.exists():
        return path
    return {"pile": ROLE_PILE_PATH / "role_pile_1503.png", "echo": PHANTOM_PATH / "phantom_390070051.png", "set": SHARED_PATH / "attribute_effect" / "attr.png"}[kind]


class Page:
    def __init__(self, fields: dict):
        self.fields = fields
        self.cache = {}

    def open(self, kind: str, key, width: int) -> Image.Image:
        if (kind, key, width) not in self.cache:
            image = Image.open(image_path(kind, key)).convert("RGBA")
            self.cache[kind, key, width] = image.resize((width, round(image.height * width / image.width)), Image.Resampling.LANCZOS)
        return self.cache[kind, key, width]

    def head(self, sheet: Image.Image, key, x: int, y: int, size: int, field: str) -> None:
        image = self.open("head", key, size)
        sheet.paste(field, (x, y, x + size, y + size))
        sheet.paste(image, (x, y), image)

    def portrait(self, key, ground: str, art: int, left: int, top: int, width: int, height: int) -> Image.Image:
        image = Image.new("RGB", (width, height), ground)
        pile = self.open("pile", key, art)
        image.paste(pile, (left, top), pile)
        return image


def write(draw: ImageDraw.ImageDraw, x: float, y: float, parts: list, align: str = "l") -> float:
    """一行里混排：parts 是 [(文字, 字体, 颜色)]，y 是基线"""
    width = sum(font.getlength(text) for text, font, _ in parts)
    at = x - {"l": 0, "m": width / 2, "r": width}[align]
    for text, font, color in parts:
        draw.text((at, y), text, color, font, anchor="ls")
        at += font.getlength(text)
    return at


def account(avatar: Image.Image, ring: Image.Image, user: dict) -> Image.Image:
    image = Image.new("RGB", (WIDTH, 226), INK)
    info = draw_base_info_bg(user["name"], f"特征码:  {user['uid']}", TEXT_PATH)
    for piece, at in ((avatar, (35, 15)), (ring, (45, 25)), (info, (25, -35))):
        image.paste(piece, at, piece)
    if user["level"]:
        bar = Image.open(TEXT_PATH / "title_bar.png")
        draw = ImageDraw.Draw(bar)
        for x, label, value in ((510, "账号等级", user["level"]), (660, "世界等级", user["world"])):
            draw.text((x, 125), label, BAR_GREY, waves_font_26, "mm")
            draw.text((x, 78), f"Lv.{value}", "white", waves_font_42, "mm")
        bar.alpha_composite(get_small_logo(2), dest=(780, 65))
        image.paste(bar, (180, 10), bar)
    return image


def fit(text: str, limit: float, size: int, face=None) -> ImageFont.FreeTypeFont:
    """放不下就缩小字号，不换行"""
    face = face or cjk
    return next((f for f in map(face, range(size, 10, -1)) if f.getlength(text) <= limit), face(10))


def cover(page: Page, data: dict) -> Image.Image:
    places = stand(data["lineup"])
    image = Image.new("RGB", (WIDTH, 155 + (516 if places else 0)), PAPER)
    draw = ImageDraw.Draw(image)
    write(draw, PAD, 103, [("声骸优化", cjk(76), INK)])
    write(draw, WIDTH - PAD, 103, [(data["day"], cjk(26), GREY)], "r")
    for place in places:
        row, x, width = place["row"], place["x"], place["width"]
        image.paste(page.portrait(row["id"], row["tone"]["ground"], place["art"], place["left"], place["top"], width, 360), (x, 155))
        draw.rectangle((x, 515, x + width - 1, 670), INK)
        write(draw, x + width / 2, 586, [(row["delta"], num(60), GOLD)], "m")
        write(draw, x + width / 2, 636, [(row["name"], cjk(28), "#ffffff")], "m")
    return image


def charts(page: Page, data: dict) -> Image.Image:
    height = 150 + sum(66 + 92 * len(c["rows"]) + 2 for c in data["charts"])
    image = Image.new("RGB", (WIDTH, height), PAPER)
    draw = ImageDraw.Draw(image)
    write(draw, PAD, 110, [("评分变化", cjk(46), INK)])
    y, left, size = 124, 378, WIDTH - 2 * PAD - 660
    for chart in data["charts"]:
        y += 26
        write(draw, PAD, y + 28, [(chart["label"], cjk(26), GREY)])
        for value, at in chart["ticks"]:
            write(draw, left + size * at / 100, y + 25, [(str(value), num(22, False), GREY)], "m")
        y += 40
        for row in chart["rows"]:
            draw.line((PAD, y, WIDTH - PAD, y), LINE, 2)
            for _, at in chart["ticks"]:
                draw.line((left + size * at / 100, y + 2, left + size * at / 100, y + 92), "#e4e6ea", 2)
            page.head(image, row["id"], PAD, y + 9, 76, row["tone"]["field"])
            write(draw, 140, y + 44, [(row["name"], cjk(30), INK)])
            drop = f"   声骸评分 {row['echo_drop']}" if row.get("echo_drop") else ""
            write(draw, 140, y + 74, [(row["kind"], cjk(21), GREY), (drop, cjk(21), DOWN)])
            before, after = (left + size * at / 100 for at in row["at"])
            color, middle = INK if row["up"] else DOWN, y + 47
            draw.rectangle((min(before, after), middle - 4, max(before, after), middle + 3), color)
            draw.ellipse((before - 11, middle - 11, before + 11, middle + 11), PAPER, DIM, 4)
            draw.ellipse((after - 11, middle - 11, after + 11, middle + 11), color)
            write(draw, WIDTH - PAD, y + 60, [(row["delta"], num(34), UP if row["up"] else DOWN)], "r")
            write(draw, WIDTH - PAD - 108, y + 60, [(row["before"], num(27, False), GREY), ("  ", cjk(22), GREY), (row["after"], num(42), INK)], "r")
            y += 92
        draw.line((PAD, y, WIDTH - PAD, y), LINE, 2)
        y += 2
    return image


def headline(group: dict) -> Image.Image:
    image = Image.new("RGB", (WIDTH, 160), PAPER)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 56, WIDTH, 160), INK)
    parts = [(group["action"], cjk(32), GOLD)] + ([("   " + group["note"], cjk(26), "#b9bec8")] if group["note"] else [])
    free = WIDTH - 2 * PAD - sum(f.getlength(t) for t, f, _ in parts) - 30
    write(draw, PAD, 122, [(group["names"], fit(group["names"], free, 40), "#ffffff")])
    write(draw, WIDTH - PAD, 119, parts, "r")
    return image


def echo(page: Page, sheet: Image.Image, item: dict, y: int, seam: bool) -> int:
    draw, new = ImageDraw.Draw(sheet), bool(item["from"])
    height, left, right = 164 if new else 112, SIDE + 140, WIDTH - 32
    draw.rectangle((SIDE, y, WIDTH, y + height - 1), INK if new else "#ffffff")
    if not new or seam:
        draw.rectangle((SIDE, y, WIDTH, y + 1), SEAM if new else LINE)
    ink, grey = ("#ffffff", MUTE) if new else (INK, GREY)
    art = page.open("echo", item["id"], 116 if new else 92)
    sheet.paste(art, (SIDE + (12 if new else 24), y + (14 if new else 8)), art)
    icon = page.open("set", item["sonata"], 32)
    sheet.paste(icon, (left, y + 18), icon)
    write(draw, right, y + 49, [(item["score"], num(40), GOLD if new else INK)], "r")
    main = [(item["main"][0] + " ", cjk(23), ink), (item["main"][1], num(27), ink)]
    note = f"{item['cost']}C" + ("　首位" if item["first"] else "")
    free = right - 92 - 14 - sum(f.getlength(t) for t, f, _ in main) - (left + 42) - 14 - cjk(21).getlength(note)
    write(draw, right - 92, y + 44, main, "r")
    end = write(draw, left + 42, y + 44, [(item["name"], fit(item["name"], free, 26), ink)])
    write(draw, end + 14, y + 44, [(note, cjk(21), grey)])
    for k, (name, value, level) in enumerate(item["sub"]):
        color = (GOLD if new else AMBER) if level == 3 else ink if level else (MUTE if new else "#a5aab4")
        write(draw, left + (right - left) * k / 5, y + 89, [(name + " ", cjk(22), color), (value, num(23, level == 3), color)])
    if new:
        page.head(sheet, item["from"]["id"], left, y + 108, 44, page.fields.get(item["from"]["id"], "#dfe2e7"))
        end = write(draw, left + 56, y + 139, [("互换" if item["swap"] else "取自", cjk(22), MUTE), ("  ", cjk(20), MUTE), (item["from"]["name"], cjk(25), ink)])
        if old := item["old"]:
            text, score = f"换下{old['name']}", (" " + old["score"], num(24, False), MUTE)
            write(draw, right, y + 139, [(text, fit(text, right - end - 24 - score[1].getlength(score[0]), 22), MUTE), score], "r")
    return height


def role(page: Page, row: dict) -> Image.Image:
    lines = -(-len(row["stats"]) // 3)
    top = 146 + 36 * (lines + bool(row["damage"]))
    height = top + 112 * 5 + 52 * row["count"]
    image = Image.new("RGB", (WIDTH, height + 24), PAPER)
    art = round(max(760, (height + 110) / 1.38))
    image.paste(page.portrait(row["id"], row["tone"]["ground"], art, round(SIDE / 2 - art * 0.48), -110, SIDE, height), (0, 0))
    draw = ImageDraw.Draw(image)
    x, right = SIDE + 32, WIDTH - 32
    write(draw, x, 70, [(row["name"], cjk(50), INK)])
    write(draw, x, 111, [(row["kind"], cjk(24), SOFT)] + ([("  " + row["tip"], cjk(24), AMBER)] if row["tip"] else []))
    write(draw, right, 100, [(row["label"], cjk(24), SOFT), (" ", cjk(40), SOFT), (row["before"], num(34, False), SOFT), (" ", cjk(40), SOFT),
                             (row["after"], num(84), INK), (" ", cjk(40), SOFT), (row["delta"], num(40), UP if row["up"] else DOWN)], "r")
    for size in range(22, 10, -1):
        cells = [[(n + " ", cjk(size), SOFT), (a, num(size + 2, False), SOFT), (" → ", cjk(size - 3), SOFT), (b, num(size + 2), UP if up else DOWN)] for n, a, b, up in row["stats"]]
        wide = [max((sum(f.getlength(t) for t, f, _ in cell) for cell in cells[k::3]), default=0) for k in range(3)]
        if sum(wide) + 44 <= right - x:
            break
    for k, cell in enumerate(cells):
        if k == 0 and row.get("echo_drop"):
            draw.rectangle((x - 8, 124, x + 8 + sum(f.getlength(t) for t, f, _ in cell), 157), MARK)
        write(draw, x + sum(wide[: k % 3]) + 22 * (k % 3), 149 + 36 * (k // 3), cell)
    if damage := row["damage"]:
        note = "优先补足共效" if damage["energy"] else f"队友{damage['mates']}"
        write(draw, x, 149 + 36 * lines, [("队伍总伤 ", cjk(22), SOFT), (damage["before"], num(24, False), SOFT), (" → ", cjk(19), SOFT),
                                          (f"{damage['after']} {damage['rate']}", num(24), UP if damage["up"] else DOWN), (f"　{note}", cjk(22), SOFT)])
    y = top
    for k, item in enumerate(row["items"]):
        y += echo(page, image, item, y, k > 0 and bool(row["items"][k - 1]["from"]))
    return image


def pool(page: Page, title: str, parts: list) -> Image.Image:
    """parts: [(小标题, [(角色id, [(文字, 字体, 颜色)])])]"""
    line = [104 + 24 + 32 * max(len(texts) for _, texts in rows) for _, rows in parts]
    height = 122 + sum((58 if cap else 0) + h * -(-len(rows) // 9) for h, (cap, rows) in zip(line, parts))
    image = Image.new("RGB", (WIDTH, height), PAPER)
    draw = ImageDraw.Draw(image)
    write(draw, PAD, 86, [(title, cjk(46), INK)])
    y = 122
    for h, (cap, rows) in zip(line, parts):
        if cap:
            write(draw, PAD, y + 34, [(cap, cjk(26), GREY)])
            y += 58
        for k, (key, texts) in enumerate(rows):
            x, at = PAD + 125 * (k % 9), y + h * (k // 9)
            page.head(image, key, x, at, 104, "#dfe2e7")
            for n, (text, font, color) in enumerate(texts):
                write(draw, x + 52, at + 134 + 30 * n, [(text, font, color)], "m")
        y += h * -(-len(rows) // 9)
    return image


@to_thread
def compose_assembly(data: dict, avatar: Image.Image, ring: Image.Image, user: dict) -> Image.Image:
    page = Page({r["id"]: r["tone"]["field"] for g in data["groups"] for r in g["rows"]})
    sheets = [account(avatar, ring, user), cover(page, data), charts(page, data)]
    for group in data["groups"]:
        sheets.append(headline(group))
        sheets += [role(page, row) for row in group["rows"]]
    if data["free"]:
        rows = [(r["id"], [(r["name"], cjk(22), INK), (f"取走 {r['taken']} 件" if r["taken"] else f"{r['count']} 件未动用", cjk(22), GREY)]) for r in data["free"]]
        sheets.append(pool(page, "未组成套装，视为备用声骸", [("", rows)]))
    if rest := data["new"] + data["idle"]:
        sheets.append(pool(page, "养成未完成，不参与优化", [("", [(r["id"], [(r["name"], cjk(22), INK)] + ([(f"{r['have']}/5", cjk(22), GREY)] if "have" in r else [])) for r in rest])]))
    parts = [(cap, [(r["id"], [(str(r["score"]), num(28), INK)]) for r in rows]) for cap, rows in data["keep"]]
    if parts:
        sheets.append(pool(page, "无需调整", parts))
    end = Image.new("RGB", (WIDTH, 220), PAPER)
    end.paste(INK, (0, 50, WIDTH, 220))
    write(ImageDraw.Draw(end), PAD, 114, [("可将备选声骸装备至非主力角色，参与建议生成", cjk(28), "#ffffff")])
    footer = get_footer().convert("RGBA")
    footer = footer.resize((round(footer.width * 32 / footer.height), 32), Image.Resampling.LANCZOS)
    end.paste(footer, ((WIDTH - footer.width) // 2, 156), footer)
    sheets.append(end)
    image = Image.new("RGB", (WIDTH, sum(s.height for s in sheets)))
    y = 0
    for sheet in sheets:
        image.paste(sheet, (0, y))
        y += sheet.height
    return image
