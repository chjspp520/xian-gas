"""西安秦华天然气集成 - UI 配置流"""

import json

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    DOMAIN,
    CONF_CARD_ID,
    CONF_USER_NAME,
    CONF_USER_ID,
    CONF_TOKEN_S_METER_READ,
    CONF_TOKEN_S_FULSE_BENYUE,
    CONF_TOKEN_S_FULSE_SHANGYUE,
    CONF_TOKEN_S_SEARCH_SELLGAS,
    CONF_REFRESH_HOUR,
    CONF_REFRESH_MINUTE,
    CONF_ALLOCATION_DEVICES,
    DEFAULT_REFRESH_HOUR,
    DEFAULT_REFRESH_MINUTE,
)
from .allocation import normalize_device_configs


class XianGasConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """配置流程 - 单实例集成"""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """用户添加集成时的第一步"""
        if user_input is not None:
            card_id = user_input.get(CONF_CARD_ID, "")
            user_name = user_input.get(CONF_USER_NAME, "")
            title = f"秦华燃气 {card_id}" if card_id else "西安秦华天然气"
            if user_name:
                title = f"{title} ({user_name})"
            return self.async_create_entry(title=title, data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CARD_ID): str,
                    vol.Required(CONF_USER_NAME): str,
                    vol.Required(CONF_USER_ID): str,
                    vol.Required(CONF_TOKEN_S_METER_READ): str,
                    vol.Required(CONF_TOKEN_S_FULSE_BENYUE): str,
                    vol.Required(CONF_TOKEN_S_FULSE_SHANGYUE): str,
                    vol.Required(CONF_TOKEN_S_SEARCH_SELLGAS): str,
                    vol.Required(
                        CONF_REFRESH_HOUR, default=DEFAULT_REFRESH_HOUR
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=23)),
                    vol.Required(
                        CONF_REFRESH_MINUTE, default=DEFAULT_REFRESH_MINUTE
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=59)),
                }
            ),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """选项流"""
        return XianGasOptionsFlow(config_entry)


class XianGasOptionsFlow(config_entries.OptionsFlow):
    """选项配置流 - 两步：基础参数 → 设备分配"""

    def __init__(self, config_entry):
        self._config_entry = config_entry
        self._base_data: dict | None = None

    async def async_step_init(self, user_input=None):
        """第一步：基础配置"""
        if user_input is not None:
            self._base_data = user_input
            return await self.async_step_devices()

        current = self._config_entry.data

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CARD_ID,
                        default=current.get(CONF_CARD_ID, ""),
                    ): str,
                    vol.Required(
                        CONF_USER_NAME,
                        default=current.get(CONF_USER_NAME, ""),
                    ): str,
                    vol.Required(
                        CONF_USER_ID,
                        default=current.get(CONF_USER_ID, ""),
                    ): str,
                    vol.Required(
                        CONF_TOKEN_S_METER_READ,
                        default=current.get(CONF_TOKEN_S_METER_READ, ""),
                    ): str,
                    vol.Required(
                        CONF_TOKEN_S_FULSE_BENYUE,
                        default=current.get(CONF_TOKEN_S_FULSE_BENYUE, ""),
                    ): str,
                    vol.Required(
                        CONF_TOKEN_S_FULSE_SHANGYUE,
                        default=current.get(CONF_TOKEN_S_FULSE_SHANGYUE, ""),
                    ): str,
                    vol.Required(
                        CONF_TOKEN_S_SEARCH_SELLGAS,
                        default=current.get(CONF_TOKEN_S_SEARCH_SELLGAS, ""),
                    ): str,
                    vol.Required(
                        CONF_REFRESH_HOUR,
                        default=current.get(CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=23)),
                    vol.Required(
                        CONF_REFRESH_MINUTE,
                        default=current.get(CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=59)),
                }
            ),
        )

    async def async_step_devices(self, user_input=None):
        """第二步：设备分配配置"""
        if user_input is not None:
            result = dict(self._base_data)
            devices = user_input.get(CONF_ALLOCATION_DEVICES, "")
            # 用户在文本框输入的是 JSON 字符串，需要解析并规范化为列表
            result[CONF_ALLOCATION_DEVICES] = normalize_device_configs(devices)
            return self.async_create_entry(data=result)

        options = self._config_entry.options
        existing_devices = options.get(CONF_ALLOCATION_DEVICES, [])

        if existing_devices:
            default_text = json.dumps(existing_devices, ensure_ascii=False, indent=2)
        else:
            default_text = json.dumps(
                [
                    {"entity": "switch.youyanji", "name": "燃气灶"},
                    {"entity": "switch.reshuiqi", "name": "热水器"},
                ],
                ensure_ascii=False,
                indent=2,
            )

        return self.async_show_form(
            step_id="devices",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ALLOCATION_DEVICES,
                        default=default_text,
                    ): str,
                }
            ),
        )
