from gsuid_core.sv import SV
from gsuid_core.bot import Bot
from gsuid_core.models import Event

from ..utils.hint import error_reply
from ..utils.custom_weight import prepare_plan, using
from ..utils.at_help import ruser_id, is_intl_uid, intl_unavailable_msg
from .draw_assembly import draw_assembly_img
from .draw_echo_list import get_draw_list
from ..utils.char_info_utils import ECHO_WORD
from ..utils.error_reply import WAVES_CODE_103
from ..utils.database.models import WavesBind

sv_waves_echo_list = SV("声骸展示", priority=3)
sv_waves_assembly = SV("声骸优化", priority=3)


@sv_waves_echo_list.on_regex(
    rf"^(?P<command>(?:查询|我的)?(?:{ECHO_WORD})(?:列表|仓库)?|sh)(?P<pages>\d+)?$",
    block=True,
    to_ai="""查询自己的声骸仓库列表（按 cost、套装、词条评分排序）。

当用户问「我的声骸 / 声骸列表 / 声骸仓库」时调用。需绑定 cookie。
text 可附页码（数字），分页查看。

Args:
    text: 命令字 + 可选页码。例: "声骸列表" / "声骸列表2" / "声骸"。
""",
)
async def send_echo_list_msg(bot: Bot, ev: Event):
    user_id = ruser_id(ev)
    uid = await WavesBind.get_uid_by_game(user_id, ev.bot_id)
    if not uid:
        return await bot.send(error_reply(WAVES_CODE_103))
    if is_intl_uid(uid):
        return await bot.send(intl_unavailable_msg(uid))

    # 更新groupid
    await WavesBind.insert_waves_uid(user_id, ev.bot_id, uid, ev.group_id, lenth_limit=9)

    pages = ev.regex_dict.get("pages")
    if pages:
        try:
            page_num = int(pages)
        except ValueError:
            page_num = 1
    else:
        page_num = 1

    plan = await prepare_plan(bot, ev)
    with using(plan):
        im = await get_draw_list(ev, uid, user_id, page_num)
    return await bot.send(im)


@sv_waves_assembly.on_regex(
    rf"^(?:查询|我的)?(?:(?:{ECHO_WORD}|套装|合鸣)?装配(?:优化|建议|方案)?|(?:{ECHO_WORD}|套装|合鸣)(?:优化|分配|调配)(?:建议|方案)?|优化(?:{ECHO_WORD}|装配|套装|合鸣))$",
    block=True,
    to_ai="""在账号现有的声骸里重新分配，给出能提升各角色综合评分的声骸优化建议图。

当用户问「声骸优化 / 声骸怎么分配 / 声骸装配 / 哪些声骸可以互换」时调用。需要先刷新过面板。

Args:
    text: 命令字，无需参数。例: "声骸优化"。
""",
)
async def send_assembly_msg(bot: Bot, ev: Event):
    user_id = ruser_id(ev)
    uid = await WavesBind.get_uid_by_game(user_id, ev.bot_id)
    if not uid:
        return await bot.send(error_reply(WAVES_CODE_103))
    if is_intl_uid(uid):
        return await bot.send(intl_unavailable_msg(uid))

    return await bot.send(await draw_assembly_img(ev, uid, user_id))
