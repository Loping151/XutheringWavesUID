from typing import Dict

from gsuid_core.data_store import get_res_path
from gsuid_core.utils.plugins_config.models import (
    GSC,
    GsIntConfig,
    GsStrConfig,
    GsBoolConfig,
    GsImageConfig,
)

show_path = get_res_path(["XutheringWavesUID", "show"])

SHOW_CONIFG: Dict[str, GSC] = {
    "BlurRadius": GsIntConfig(
        "毛玻璃半径越大，毛玻璃效果越明显，0为不开启",
        "毛玻璃半径越大，毛玻璃效果越明显",
        0,
        100,
    ),
    "BlurBrightness": GsStrConfig(
        "毛玻璃亮度",
        "毛玻璃亮度",
        "1.2",
        ["0.9", "1.0", "1.1", "1.2", "1.3", "1.4", "1.5"],
    ),
    "BlurContrast": GsStrConfig(
        "毛玻璃对比度",
        "毛玻璃对比度",
        "0.9",
        ["0.8", "0.85", "0.9", "0.95", "1.0", "1.05", "1.1"],
    ),
    "CardBg": GsBoolConfig(
        "是否开启自定义面板背景",
        "开启路径位于XutheringWavesUID/show",
        False,
    ),
    "CardBgPath": GsImageConfig(
        "自定义背景",
        "自定义背景图片，亦用于排行等背景",
        str(show_path / "card.jpg"),
        str(show_path),
        "card",
        "jpg",
    ),
    "MrUseBG": GsStrConfig(
        "自定义每日使用立绘还是背景",
        "随机按立绘/背景候选池实际图片数量加权；没有背景时使用立绘，背景存放在custom_mr_bg内",
        "立绘",
        ["立绘", "背景", "随机"],
    ),
    "MrRandomIncludeOfficialPile": GsBoolConfig(
        "随机立绘时包含官方立绘",
        "关闭后，作用域内有custom立绘时随机只从custom选；没有custom时仍回落官方",
        True,
    ),
    "MrRandomIncludeOfficialBg": GsBoolConfig(
        "随机背景时包含官方背景",
        "关闭后，作用域内有custom背景时随机只从custom选；没有custom时仍回落官方",
        True,
    ),
    "HelpBannerBgUpload": GsImageConfig(
        "帮助横幅背景图（建议1545x551）",
        "自定义帮助页面横幅背景图",
        str(show_path / "help_banner.png"),
        str(show_path),
        "help_banner",
        "png",
    ),
    "HelpBgUpload": GsImageConfig(
        "帮助背景图",
        "自定义帮助页面背景图",
        str(show_path / "help_bg.png"),
        str(show_path),
        "help_bg",
        "png",
    ),
    "HelpIconUpload": GsImageConfig(
        "帮助图标（建议256x256）",
        "自定义帮助页面图标",
        str(show_path / "help_icon.png"),
        str(show_path),
        "help_icon",
        "png",
    ),
    "HelpColumn": GsIntConfig(
        "帮助页面列数（建议5）",
        "帮助页面每列显示的功能数量",
        5,
        10,
    ),
}
