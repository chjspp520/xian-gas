"""西安秦华天然气集成 - 入口

功能：
1. 定时从秦华燃气 API 获取数据（余额、日用量、缴费记录）
2. 本地 JSON 存储到 .storage/xian_gas/
3. 根据用户配置的设备实体进行燃气分配
"""

import logging
from pathlib import Path

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .api import XianGasAPI
from .const import (
    DOMAIN,
    STORAGE_DIR,
    DEVICE_NAME,
    CONF_CARD_ID,
    CONF_USER_NAME,
    CONF_USER_ID,
    CONF_TOKEN_S_METER_READ,
    CONF_TOKEN_S_FULSE_BENYUE,
    CONF_TOKEN_S_FULSE_SHANGYUE,
    CONF_TOKEN_S_SEARCH_SELLGAS,
    CONF_REFRESH_HOUR,
    CONF_REFRESH_MINUTE,
    DEFAULT_REFRESH_HOUR,
    DEFAULT_REFRESH_MINUTE,
)
from .coordinator import XianGasCoordinator
from .store import GasStore

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "button"]


def _get_refresh_time(entry: ConfigEntry) -> tuple[int, int]:
    """读取用户设置的每日刷新时间（小时, 分钟）。

    用户修改配置时通过 OptionsFlow 把刷新时间保存在 entry.options 中，
    而初始添加时保存在 entry.data 中。因此优先读取 options，缺失时回退到 data。
    """
    options = entry.options or {}
    data = entry.data or {}

    hour = options.get(
        CONF_REFRESH_HOUR, data.get(CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR)
    )
    minute = options.get(
        CONF_REFRESH_MINUTE, data.get(CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE)
    )
    return int(hour), int(minute)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置集成"""

    config = entry.data

    # 创建 aiohttp session
    session = aiohttp.ClientSession()

    # 创建 API 客户端
    api = XianGasAPI(
        session=session,
        card_id=config[CONF_CARD_ID],
        user_name=config[CONF_USER_NAME],
        user_id=config[CONF_USER_ID],
        token_s_meter_read=config[CONF_TOKEN_S_METER_READ],
        token_s_fulse_benyue=config[CONF_TOKEN_S_FULSE_BENYUE],
        token_s_fulse_shangyue=config[CONF_TOKEN_S_FULSE_SHANGYUE],
        token_s_search_sellgas=config[CONF_TOKEN_S_SEARCH_SELLGAS],
    )

    # 创建存储（文件名包含卡号以区分多户）
    storage_path = str(Path(hass.config.path(STORAGE_DIR)))
    card_id = config.get(CONF_CARD_ID, "")
    store = GasStore(storage_path, card_id=card_id)
    await hass.async_add_executor_job(store.init)

    # 燃气分配回调（coordinator 数据更新后自动触发）
    async def _auto_allocate():
        from .allocation import get_device_configs, run_allocation
        device_configs = get_device_configs(entry)
        if device_configs:
            refresh_hour, refresh_minute = _get_refresh_time(entry)
            await run_allocation(
                hass,
                store,
                device_configs,
                refresh_hour,
                refresh_minute,
            )

    # 创建协调器
    refresh_hour, refresh_minute = _get_refresh_time(entry)
    coordinator = XianGasCoordinator(
        hass=hass,
        api=api,
        store=store,
        refresh_hour=refresh_hour,
        refresh_minute=refresh_minute,
        on_data_updated=_auto_allocate,
    )

    # 注册设备（名称包含卡号和用户名）
    device_registry = dr.async_get(hass)
    device_name = f"秦华燃气 {card_id}"
    user_name = config.get(CONF_USER_NAME, "")
    if user_name:
        device_name = f"{device_name} ({user_name})"
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{DEVICE_NAME}_{card_id}")},
        name=device_name,
        manufacturer="西安秦华天然气",
        model="燃气表",
    )

    # 保存引用
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "store": store,
        "api": api,
        "session": session,
        "card_id": card_id,
        "user_name": config.get(CONF_USER_NAME, ""),
        "device_name": device_name,
        "device_identifiers": {(DOMAIN, f"{DEVICE_NAME}_{card_id}")},
    }

    # 首次刷新数据
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # 刷新失败时也要清理 session，避免 Unclosed client session
        await session.close()
        raise

    # 加载平台
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # 注册选项更新监听
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载集成"""
    # 卸载平台
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id)
        # 关闭 session
        session: aiohttp.ClientSession = data["session"]
        await session.close()

        # 清理协调器定时器
        coordinator: XianGasCoordinator = data["coordinator"]
        if coordinator._remove_timer:
            coordinator._remove_timer()

        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)

    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry):
    """配置选项更新监听"""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: XianGasCoordinator = data["coordinator"]

    # 更新定时时间（优先读取 options 中用户修改后的值）
    refresh_hour, refresh_minute = _get_refresh_time(entry)
    coordinator.update_schedule(hour=refresh_hour, minute=refresh_minute)

    _LOGGER.info("配置已更新，刷新时间: %02d:%02d", refresh_hour, refresh_minute)
