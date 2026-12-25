import asyncio
from typing import Optional
from pathlib import Path

from PIL import Image, ImageDraw

from gsuid_core.models import Event
from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.utils.image.convert import convert_img

from ..wutheringwaves_config import PREFIX

from ..utils.at_help import ruser_id
from ..utils.util import get_hide_uid_pref, hide_uid
from ..utils.image import (
    GREY,
    CHAIN_COLOR,
    add_footer,
    get_waves_bg,
    get_attribute,
    get_square_avatar,
    get_square_weapon,
    cropped_square_avatar,
)
from ..utils.api.model import (
    Role,
    RoleList,
    SkinData,
    MotorData,
    CalabashData,
    RoleDetailData,
    AccountBaseInfo,
)
from ..utils.imagetool import draw_pic_with_ring, draw_base_info_bg
from ..utils.waves_api import waves_api
from ..utils.char_info_utils import get_all_roleid_detail_info_int
from ..utils.fonts.waves_fonts import (
    waves_font_22,
    waves_font_26,
    waves_font_30,
    waves_font_40,
    waves_font_42,
)
from ..utils.resource.constant import NORMAL_LIST, SPECIAL_CHAR_INT

TEXT_PATH = Path(__file__).parent / "texture2d"
TOP_TRIM = 150


def draw_identity_header(card_img, name: str, uid_text: str, avatar, avatar_ring):
    """卡片/图鉴共用顶部身份栏: base_info_bg + 名称 + 特征码 + 头像"""
    base_info_bg = draw_base_info_bg(name, uid_text, TEXT_PATH)
    card_img.paste(base_info_bg, (35, 0), base_info_bg)
    card_img.paste(avatar, (45, 50), avatar)
    card_img.paste(avatar_ring, (55, 60), avatar_ring)


async def draw_role_img(uid: str, ck: str, ev: Event):
    user_pref = await get_hide_uid_pref(uid, ruser_id(ev), ev.bot_id)
    # succ, game_info = await waves_api.get_game_role_info(ck)
    # if not succ:
    #     return game_info
    # game_info = KuroRoleInfo(**game_info)

    role_info, account_info, calabash_data, skin_resp, motor_resp = await asyncio.gather(
        waves_api.get_role_info(uid, ck),
        waves_api.get_base_info(uid, ck),
        waves_api.get_calabash_data(uid, ck),
        waves_api.get_skin_data(uid, ck),
        waves_api.get_motor_data(uid, ck),
        return_exceptions=True,
    )
    # 共鸣者信息
    if not role_info.success:
        return role_info.throw_msg()

    try:
        role_info = RoleList.model_validate(role_info.data)
    except Exception:
        return f"用户未展示角色数据，请尝试【{PREFIX}登录】"

    role_info.roleList.sort(key=lambda i: (i.level, i.starLevel, i.roleId), reverse=True)

    # 账户数据
    if not account_info.success:
        return account_info.throw_msg()
    if not account_info.data:
        return f"用户未展示数据，请尝试【{PREFIX}登录】"
    account_info = AccountBaseInfo.model_validate(account_info.data)

    # 数据坞
    if not calabash_data.success:
        return calabash_data.throw_msg()
    calabash_data = CalabashData.model_validate(calabash_data.data)

    # five_num = sum(1 for i in role_info.roleList if i.starLevel == 5)
    up_num = sum(1 for i in role_info.roleList if i.starLevel == 5 and i.roleName not in NORMAL_LIST)

    base_info_value_list = []
    if account_info.is_full:
        # 配色不在此指定, 由绘制时按格子位置决定(见下方循环)
        base_info_value_list = [
            {"key": "活跃天数", "value": f"{account_info.activeDays}"},
            {"key": "解锁角色", "value": f"{account_info.roleNum}"},
            {"key": "UP角色", "value": f"{up_num}"},
            {"key": "数据坞等级", "value": f"{calabash_data.level if calabash_data.isUnlock else 0}"},
            {"key": "已达成成就", "value": f"{account_info.achievementCount}"},
            {"key": "成就星数", "value": f"{account_info.achievementStar}"},
            {"key": "小型信标", "value": f"{account_info.smallCount}"},
            {"key": "中型信标", "value": f"{account_info.bigCount}"},
        ]

        # 服饰数量(共鸣者服饰 quality>3) + 饰品数量, 失败不影响卡片
        try:
            if skin_resp.success:
                skin_data = SkinData.model_validate(skin_resp.data)
                costume_num = sum(1 for s in skin_data.roleSkinList if (s.quality or 0) > 3)
                base_info_value_list.append({"key": "服饰数量", "value": f"{costume_num}"})
                base_info_value_list.append({"key": "饰品数量", "value": f"{len(skin_data.roleDecorationList)}"})
        except Exception as e:
            logger.warning(f"[鸣潮·角色信息] 获取服饰数量失败: {e}")

        # 摩托等级
        try:
            if motor_resp.success:
                motor_data = MotorData.model_validate(motor_resp.data)
                base_info_value_list.append({"key": "摩托等级", "value": f"{motor_data.motorLevel}"})
        except Exception as e:
            logger.warning(f"[鸣潮·角色信息] 获取摩托等级失败: {e}")

        for b in account_info.treasureBoxList:
            base_info_value_list.append({"key": b.name, "value": f"{b.num}"})

        for b in account_info.phantomBoxList or []:
            base_info_value_list.append({"key": b.name, "value": f"{b.num}"})

    # 根据面板数据获取详细信息
    role_detail_info_map = await get_all_roleid_detail_info_int(uid)

    # 预取角色头像/属性/武器(异步IO), 留给 PIL 线程使用
    role_assets = []
    for role in role_info.roleList:
        char_attribute = await get_attribute(role.attributeName)
        raw_avatar = await get_square_avatar(role.roleId)
        role_avatar = await cropped_square_avatar(raw_avatar, 130)

        temp: Optional[RoleDetailData] = None
        weapon_icon = None
        if role_detail_info_map:
            if role.roleId in SPECIAL_CHAR_INT:
                query_list = SPECIAL_CHAR_INT.copy()
            else:
                query_list = [role.roleId]
            for char_id in query_list:
                if char_id in role_detail_info_map:
                    temp = role_detail_info_map[char_id]
                    break
            if temp:
                weapon_icon = await get_square_weapon(temp.weaponData.weapon.weaponId)

        role_assets.append(
            {
                "role": role,
                "char_attribute": char_attribute,
                "role_avatar": role_avatar,
                "detail": temp,
                "weapon_icon": weapon_icon,
            }
        )

    # 头像 头像环
    avatar, avatar_ring = await draw_pic_with_ring(ev)

    card_img = await _compose_role_img(
        account_info,
        role_info,
        calabash_data,
        base_info_value_list,
        role_assets,
        avatar,
        avatar_ring,
        user_pref,
    )
    return await convert_img(card_img)


@to_thread
def _compose_role_img(
    account_info: AccountBaseInfo,
    role_info: RoleList,
    calabash_data: CalabashData,
    base_info_value_list,
    role_assets,
    avatar,
    avatar_ring,
    user_pref,
) -> Image.Image:
    # 初始化基础信息栏位
    bs = Image.open(TEXT_PATH / "bs.png")

    # 角色信息
    roleTotalNum = account_info.roleNum if account_info.is_full else len(role_info.roleList)
    xset = 50
    yset = 470
    if account_info.is_full:
        yset += bs.size[1]
    yset -= TOP_TRIM

    w = 1000
    h = 100 + yset + 200 * int(roleTotalNum / 4 + (1 if roleTotalNum % 4 else 0))
    card_img = get_waves_bg(w, h)

    def calc_info_block(_x: int, _y: int, key: str, value: str, color_path: str = ""):
        if not color_path:
            color_path = "info_block.png"
        info_block = Image.open(TEXT_PATH / f"{color_path}")
        info_block_draw = ImageDraw.Draw(info_block)
        key_font = waves_font_26 if len(key) <= 5 else waves_font_22
        info_block_draw.text((66, 90), key, "white", key_font, "mm")
        info_block_draw.text((66, 43), value, "white", waves_font_40, "mm")
        bs.paste(info_block, (_x, _y), info_block)

    # 基本信息: 配色按格子位置棋盘交错(奇偶行错开), 绘制时决定, 与哪些项请求成功无关, 避免缺项错位
    _hl_colors = ["color_y.png", "color_g.png", "color_p.png"]
    x = 66
    y = 75
    for i in range(3):
        for j in range(6):
            _x = x + 145 * j
            _y = y + 140 * i
            _len = i * 6 + j
            if _len >= len(base_info_value_list):
                break
            color_path = _hl_colors[(_len // 2) % 3] if (i + j) % 2 == 1 else ""
            calc_info_block(
                _x,
                _y,
                base_info_value_list[_len]["key"],
                base_info_value_list[_len]["value"],
                color_path,
            )

    def calc_role_info(_x: int, _y: int, asset):
        roleInfo: Role = asset["role"]
        char_bg = Image.open(TEXT_PATH / "char_bg.png")
        char_attribute = asset["char_attribute"].resize((40, 40)).convert("RGBA")
        role_avatar = asset["role_avatar"]
        char_bg.paste(role_avatar, (10, 25), role_avatar)
        char_bg.paste(char_attribute, (155, 13), char_attribute)

        char_bg_draw = ImageDraw.Draw(char_bg)
        char_bg_draw.text((90, 173), f"LV.{roleInfo.level}", "white", waves_font_26, "lm")

        temp = asset["detail"]
        weapon_icon_src = asset["weapon_icon"]
        if temp and weapon_icon_src is not None:
            weapon_bg = Image.open(TEXT_PATH / "weapon_bg.png")
            weapon_icon = weapon_icon_src.resize((75, 75)).convert("RGBA")
            weapon_bg.paste(weapon_icon, (123, 73), weapon_icon)
            char_bg.paste(weapon_bg, (0, 5), weapon_bg)

            reson = temp.weaponData.resonLevel or 1
            if reson > 1:
                reson_name = f"{['零', '一', '二', '三', '四', '五'][reson]}阶"
                reson_block = Image.new("RGBA", (60, 30), color=(255, 255, 255, 0))
                reson_block_draw = ImageDraw.Draw(reson_block)
                reson_block_draw.rounded_rectangle([0, 0, 60, 30], radius=7, fill=(212, 177, 99, int(0.9 * 255)))
                reson_block_draw.text((30, 15), reson_name, "white", waves_font_26, "mm")
                reson_block = reson_block.resize((30, 15))
                char_bg.paste(reson_block, (165, 138), reson_block)

            info_block = Image.new("RGBA", (60, 30), color=(255, 255, 255, 0))
            info_block_draw = ImageDraw.Draw(info_block)
            info_block_draw.rounded_rectangle([0, 0, 60, 30], radius=7, fill=CHAIN_COLOR[temp.get_chain_num()] + (int(0.9 * 255),))
            info_block_draw.text((5, 15), f"{temp.get_chain_name()}", "white", waves_font_26, "lm")
            char_bg.paste(info_block, (18, 158), info_block)

        card_img.paste(char_bg, (_x, _y), char_bg)

    # 角色信息
    for index, asset in enumerate(role_assets):
        _x = xset + 210 * int(index % 4)
        _y = yset + 200 * int(index / 4)
        calc_role_info(_x, _y, asset)

    # 基础信息 名字 特征码 + 头像 头像环
    draw_identity_header(
        card_img,
        account_info.name[:10],
        f"特征码:  {hide_uid(account_info.id, user_pref=user_pref)}",
        avatar,
        avatar_ring,
    )

    # 右侧装饰
    char = Image.open(TEXT_PATH / "char.png")
    card_img.paste(char, (910, 0), char)

    # 账号基本信息，由于可能会没有，放在一起
    if account_info.is_full:
        line = Image.open(TEXT_PATH / "line.png")
        line_draw = ImageDraw.Draw(line)
        line_draw.text((475, 30), "基本信息", "white", waves_font_30, "mm")

        title_bar = Image.open(TEXT_PATH / "title_bar.png")
        title_bar_draw = ImageDraw.Draw(title_bar)
        title_bar_draw.text((660, 125), "账号等级", GREY, waves_font_26, "mm")
        title_bar_draw.text((660, 78), f"Lv.{account_info.level}", "white", waves_font_42, "mm")

        title_bar_draw.text((810, 125), "世界等级", GREY, waves_font_26, "mm")
        title_bar_draw.text((810, 78), f"Lv.{account_info.worldLevel}", "white", waves_font_42, "mm")
        card_img.paste(line, (0, yset - bs.size[1] - 70), line)
        card_img.paste(bs, (-10, yset - bs.size[1] - 70), bs)
        card_img.paste(title_bar, (0, 50), title_bar)

    line2 = Image.open(TEXT_PATH / "line.png")
    line2_draw = ImageDraw.Draw(line2)
    line2_draw.text((475, 30), "角色信息", "white", waves_font_30, "mm")
    card_img.paste(line2, (0, yset - 70), line2)

    card_img = add_footer(card_img, 600, 20)
    return card_img
