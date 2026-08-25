"""西安秦华天然气集成 - 按钮实体"""

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, BUTTON_REFRESH
from .coordinator import XianGasCoordinator
from .allocation import get_device_configs, run_allocation
from .store import GasStore
from .sensor import async_refresh_entities

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    """设置按钮平台"""
    entry_data = hass.data[DOMAIN][config_entry.entry_id]
    coordinator: XianGasCoordinator = entry_data["coordinator"]
    store: GasStore = entry_data["store"]

    device_info = {
        "identifiers": entry_data["device_identifiers"],
        "name": entry_data["device_name"],
        "manufacturer": "西安秦华天然气",
        "model": "燃气表",
    }
    button = XianGasRefreshButton(coordinator, store, config_entry, device_info, entry_data["card_id"])
    async_add_entities([button])

    # 强制修正 entity_id
    reg = er.async_get(hass)
    target_id = f"button.gas_{entry_data['card_id']}_refresh"
    entry = reg.async_get_entity_id("button", DOMAIN, button._attr_unique_id)
    if entry and entry != target_id:
        reg.async_update_entity(entry, new_entity_id=target_id)


class XianGasRefreshButton(CoordinatorEntity, ButtonEntity):
    """手动刷新按钮"""

    _attr_has_entity_name = True
    _attr_icon = "mdi:refresh"

    @property
    def name(self):
        return "手动刷新"

    def __init__(
        self,
        coordinator: XianGasCoordinator,
        store: GasStore,
        config_entry: ConfigEntry,
        device_info: dict,
        card_id: str = "",
    ):
        self._store = store
        self._config_entry = config_entry
        self._attr_device_info = device_info
        self._attr_unique_id = f"gas_{card_id}_refresh"
        super().__init__(coordinator)

    async def async_press(self) -> None:
        """按下按钮"""
        _LOGGER.info("手动刷新触发")

        # 1. 刷新 API 数据（协调器完成后会自动刷新各实体）
        await self.coordinator.async_refresh()

        # 2. 执行燃气分配（读取单个设备历史使用量，计算各设备分配量并写入 JSON）
        device_configs = get_device_configs(self._config_entry)

        if device_configs:
            refresh_hour = self._config_entry.data.get("refresh_hour", 18)
            refresh_minute = self._config_entry.data.get("refresh_minute", 30)

            try:
                await run_allocation(
                    self.hass,
                    self._store,
                    device_configs,
                    refresh_hour,
                    refresh_minute,
                )
                _LOGGER.info("手动刷新：燃气分配完成")
            except Exception as e:
                _LOGGER.exception("手动刷新：燃气分配失败: %s", e)
        else:
            _LOGGER.info("手动刷新：未配置分配设备，跳过燃气分配")

        # 3. 立即重新读取本地 JSON 并刷新各设备实体状态/属性（无需等待 30 秒轮询）
        try:
            await async_refresh_entities(self.hass, self._store, self.coordinator)
            _LOGGER.info("手动刷新：已立即刷新传感器实体状态")
        except Exception as e:
            _LOGGER.exception("手动刷新：刷新实体状态失败: %s", e)
