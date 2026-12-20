import asyncio
import os
import re
import subprocess
import tempfile
from pathlib import Path

from gsuid_core.config import core_config
from gsuid_core.data_store import get_res_path
from gsuid_core.logger import logger
from gsuid_core.server import on_core_start
from gsuid_core.startup_info import core_startup_info

from .version import XutheringWavesUID_version

CORE_KURO_REPO = "https://github.com/Loping151/core_kuro"
ISSUES_URL = "https://github.com/Loping151/XutheringWavesUID/issues"
ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT.parent / "core_kuro"
DATA = get_res_path() / "XutheringWavesUID"
INSTALLED = DATA / ".core_kuro_installed"
FAILED = DATA / ".core_kuro_failed"
NETWORK_KEYS = {"http.proxy", "https.proxy", "remote.origin.proxy", "http.version", "http.sslcainfo"}


def _remote(origin: str) -> str:
    match = re.fullmatch(r"(.+[/:\\])XutheringWavesUID(\.git)?(/?)", origin, re.I)
    if match:
        prefix, suffix, slash = match.groups()
        owner = re.search(r"github\.com(?::\d+)?[:/]([^/]+)/$", prefix, re.I)
        if not owner or owner[1].lower() == "loping151":
            return prefix + "core_kuro" + (suffix or "") + slash

    from gsuid_core.utils.plugins_config.gs_config import core_plugins_config

    mirror = core_plugins_config.get_config("GitMirror").data.strip()
    from gsuid_core.utils.plugins_update.git_mirror import build_mirror_url

    try:
        from gsuid_core.utils.plugins_update.git_mirror import get_current_mirror_mode
    except ImportError:
        return build_mirror_url(CORE_KURO_REPO, mirror) or CORE_KURO_REPO

    return build_mirror_url(CORE_KURO_REPO, mirror, mirror_type=get_current_mirror_mode()) or CORE_KURO_REPO


def _git(*args: str, cwd=ROOT, env=None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        timeout=120,
        capture_output=True,
        check=True,
        text=True,
    )
    return result.stdout


def _install() -> bool:
    DATA.mkdir(exist_ok=True, parents=True)
    with (DATA / ".core_kuro.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        if TARGET.is_dir() or INSTALLED.exists():
            return False
        if TARGET.exists() or TARGET.is_symlink() or (ROOT.parents[2] / "plugins_disabled" / TARGET.name).exists():
            raise RuntimeError("插件已停用或目录不可用")

        local = {}
        if (ROOT / ".git").exists():
            for item in _git("config", "--local", "--null", "--list").split("\0"):
                key, _, value = item.partition("\n")
                local[key] = value
        origin = local.get("remote.origin.url", "")
        remote = _remote(origin)
        options = {}
        for key, value in local.items():
            if key.lower() in NETWORK_KEYS:
                options[key] = value
            elif key.startswith("http.") and key.endswith(".proxy"):
                scope = key[5:-6]
                if scope and origin.startswith(scope):
                    if scope == origin:
                        scope = remote
                    if remote.startswith(scope):
                        options[f"http.{scope}.proxy"] = value

        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_CONFIG_COUNT=str(len(options)))
        for i, (key, value) in enumerate(options.items()):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value

        with tempfile.TemporaryDirectory(dir=ROOT.parent, prefix=".kuro-") as folder:
            repo = Path(folder) / "checkout"
            _git("clone", "--branch", "main", "--", remote, str(repo), env=env)
            if not all(
                (repo / path).is_file()
                for path in ("pyproject.toml", "__meta_plugin__.py", "core_kuro/__init__.py", "core_kuro/api.py")
            ):
                raise RuntimeError("插件文件不完整")
            for key, value in options.items():
                _git("config", "--local", key, value, cwd=repo)
            if TARGET.exists():
                return False
            repo.rename(TARGET)
        INSTALLED.touch()
        FAILED.unlink(missing_ok=True)
        return True


async def notify_masters(message: str) -> None:
    from gsuid_core.gss import gss
    from gsuid_core.subscribe import gs_subscribe

    users = set(core_config.get_config("masters") or []) | set(core_config.get_config("superusers") or [])
    users.discard("")
    if not users:
        return
    try:
        subscriptions = await gs_subscribe.get_subscribe("主人用户")
    except Exception as exc:
        logger.warning(f"[鸣潮] 查询主人订阅失败 {type(exc).__name__}")
        return

    subscriptions = [sub for sub in subscriptions or [] if sub.user_id in users]
    need = {sub.WS_BOT_ID for sub in subscriptions if sub.WS_BOT_ID}
    for _ in range(60):
        if gss.active_bot and need <= set(gss.active_bot):
            break
        await asyncio.sleep(1)
    bot = next((gss.active_bot[name] for name in gss.active_ws if name in gss.active_bot), None)
    if bot is None:
        logger.warning("[鸣潮] 无在线机器人，无法通知主人")
        return

    seen = set()
    for sub in subscriptions:
        key = (sub.user_id, sub.bot_id)
        if key in seen or sub.WS_BOT_ID not in gss.active_bot:
            continue
        seen.add(key)
        try:
            await sub.send(message, force_direct=True)
        except Exception as exc:
            logger.warning(f"[鸣潮] 通知主人失败 {type(exc).__name__}")
    for uid in users - {uid for uid, _ in seen}:
        try:
            await bot.target_send(message, "direct", str(uid), "onebot", "", "")
        except Exception as exc:
            logger.warning(f"[鸣潮] 通知主人失败 {type(exc).__name__}")
    await asyncio.sleep(1)


async def _bootstrap():
    if not (FAILED.exists() and FAILED.read_text() == XutheringWavesUID_version):
        await notify_masters(
            f"[鸣潮] 插件已重构升级，需要新依赖 core_kuro，正在自动安装，完成后将自动重启核心。"
            f"如发生异常，请尝试手动处理插件，或提交 issue：{ISSUES_URL}"
        )
    try:
        installed = await asyncio.to_thread(_install)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        reason = type(exc).__name__
        logger.error(f"[鸣潮] core_kuro 安装失败 {reason}")
        if FAILED.exists() and FAILED.read_text() == XutheringWavesUID_version:
            return
        FAILED.write_text(XutheringWavesUID_version)
        await notify_masters(
            f"[鸣潮] 自动安装依赖 core_kuro 失败（{reason}）。请检查插件是否停用，或在 gsuid_core/plugins 下执行 "
            f"git clone -b main {CORE_KURO_REPO} core_kuro 后重启核心。如仍有异常，请提交 issue：{ISSUES_URL}"
        )
        return
    if installed:
        from gsuid_core.buildin_plugins.core_command.core_restart.restart import restart_genshinuid

        logger.info("[鸣潮] 已自动安装 core_kuro，即将重启核心")
        await restart_genshinuid(is_send=False)


async def _reload_notice():
    await notify_masters(
        f"[鸣潮] 插件已重构升级，依赖 core_kuro 已安装，重启核心后生效。"
        f"如发生异常，请尝试手动处理插件，或提交 issue：{ISSUES_URL}"
    )


def ensure_core_kuro() -> bool:
    if TARGET.is_dir():
        if not INSTALLED.exists():
            if DATA.is_dir() and core_startup_info.duration is not None:
                on_core_start(_reload_notice)
            DATA.mkdir(exist_ok=True, parents=True)
            INSTALLED.touch()
        return True
    if INSTALLED.exists():
        logger.warning("[鸣潮] core_kuro 缺失，请手动安装 core_kuro 后重启核心。")
    else:
        on_core_start(_bootstrap)
    return False
