"""西安秦华天然气集成 - DataUpdateCoordinator

负责定时拉取秦华 API 数据并更新本地存储。
"""

import logging
from datetime import datetime, timedelta, time

from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import XianGasAPI
from .store import GasStore
from .const import (
    DOMAIN,
    DEFAULT_REFRESH_HOUR,
    DEFAULT_REFRESH_MINUTE,
)

_LOGGER = logging.getLogger(__name__)


def _calculate_daily_cost(day_data: dict, price) -> float:
    """计算每日费用"""
    try:
        gas_price = float(price)
        usage = float(_get_usage(day_data))
        return round(gas_price * usage, 2)
    except (ValueError, TypeError):
        return 0.0


def _get_usage(day_data: dict) -> float:
    """读取日用量，兼容旧字段名 f_gas / gas_usage 和新字段名 usage"""
    if "usage" in day_data:
        return float(day_data["usage"])
    if "gas_usage" in day_data:
        return float(day_data["gas_usage"])
    return float(day_data.get("f_gas", 0))


class XianGasCoordinator(DataUpdateCoordinator):
    """秦华燃气数据协调器

    每天在用户配置的时间拉取一次数据。
    """

    def __init__(
        self,
        hass: HomeAssistant,
        api: XianGasAPI,
        store: GasStore,
        refresh_hour: int = DEFAULT_REFRESH_HOUR,
        refresh_minute: int = DEFAULT_REFRESH_MINUTE,
        on_data_updated: callable = None,
    ):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(hours=12),
        )
        self._api = api
        self._store = store
        self._refresh_hour = refresh_hour
        self._refresh_minute = refresh_minute
        self._remove_timer = None
        self._on_data_updated = on_data_updated  # 数据更新后的回调

    def update_schedule(self, hour: int, minute: int):
        """更新定时时间"""
        self._refresh_hour = hour
        self._refresh_minute = minute
        self._setup_timer()

    def _setup_timer(self):
        """设置定时器：使用 async_track_time_change 在指定时分精确触发每日刷新。

        相比监听 time_changed 事件，async_track_time_change 是 HA 官方推荐的
        每日定时方式，每天在指定时分可靠地触发一次，不会重复触发。
        """
        if self._remove_timer is not None:
            self._remove_timer()
            self._remove_timer = None

        async def _daily_refresh(now):
            """每日定时刷新"""
            _LOGGER.info("定时刷新触发 (%02d:%02d)", self._refresh_hour, self._refresh_minute)
            await self.async_refresh()

        # 注册每日定时（hour/minute 精确匹配）
        self._remove_timer = async_track_time_change(
            self.hass,
            _daily_refresh,
            hour=self._refresh_hour,
            minute=self._refresh_minute,
            second=0,
        )

    async def async_config_entry_first_refresh(self):
        """集成首次加载时执行一次刷新"""
        await self._async_update_data()
        self._setup_timer()

    async def _async_update_data(self):
        """拉取数据并存储"""
        try:
            _LOGGER.info("开始获取秦华燃气数据...")
            raw_data = await self._api.fetch_all()

            # 解析 API 返回数据（None 表示请求失败）
            ranqi = raw_data.get("ranqi")
            benyue = raw_data.get("benyue")
            shangyue = raw_data.get("shangyue")
            jiaofei = raw_data.get("jiaofei")

            # 检查是否有有效数据
            if not ranqi:
                raise UpdateFailed("API 返回空数据（meterRead 失败）")

            # 提取字段（结构与 Node-RED 一致）
            ranqi_arr = ranqi if isinstance(ranqi, list) else []
            ranqi_data = ranqi_arr[0] if ranqi_arr else {}

            date = ranqi_data.get("f_hand_date", "")
            if isinstance(date, str) and date.endswith(".0"):
                date = date[:-2]

            jval = ranqi_data.get("f_jval")
            tablebase = ranqi_data.get("f_tablebase")
            price = ranqi_data.get("f_now_price")

            # 构建新数据（None 值转为空列表）
            new_data = {
                "date": date,
                "jval": jval,
                "tablebase": tablebase,
                "price": price,
                "benyue": benyue if isinstance(benyue, list) else [],
                "shangyue": shangyue if isinstance(shangyue, list) else [],
                "jiaofei": jiaofei if isinstance(jiaofei, list) else [],
            }

            # 读取现有数据并合并（executor 中执行同步 I/O）
            existing = await self.hass.async_add_executor_job(
                self._store.read_gas_usage
            )

            # 合并基础字段
            has_updates = False
            for field in ["date", "jval", "tablebase", "price"]:
                if new_data[field] is not None and new_data[field] != existing.get(field):
                    existing[field] = new_data[field]
                    has_updates = True
                    _LOGGER.debug("%s 更新为: %s", field, existing[field])

            # 合并日数据（按 day 去重）
            daylist = existing.get("daylist", [])
            existing_days = {item.get("day") for item in daylist}
            new_day_count = 0

            for source in [new_data.get("benyue", []), new_data.get("shangyue", [])]:
                for item in source:
                    day = item.get("day")
                    if day and day not in existing_days:
                        new_item = dict(item)
                        # 新字段名：f_gas → usage, e_gas → cost
                        if "f_gas" in new_item:
                            new_item["usage"] = new_item.pop("f_gas")
                        if "gas_usage" in new_item:
                            new_item["usage"] = new_item.pop("gas_usage")
                        new_item["cost"] = _calculate_daily_cost(
                            new_item, existing.get("price") or price
                        )
                        daylist.append(new_item)
                        existing_days.add(day)
                        new_day_count += 1

            if new_day_count > 0:
                daylist.sort(key=lambda x: x.get("day", ""), reverse=True)
                existing["daylist"] = daylist
                has_updates = True
                _LOGGER.info("日数据新增 %d 条", new_day_count)

            # 规范化 daylist 字段名：f_gas/gas_usage → usage, e_gas/gas_cost → cost
            for item in existing.get("daylist", []):
                if "f_gas" in item and "usage" not in item:
                    item["usage"] = item.pop("f_gas")
                if "gas_usage" in item and "usage" not in item:
                    item["usage"] = item.pop("gas_usage")
                if "e_gas" in item and "cost" not in item:
                    item["cost"] = item.pop("e_gas")
                if "gas_cost" in item and "cost" not in item:
                    item["cost"] = item.pop("gas_cost")

            # 合并缴费记录（按 orderNo 去重）
            jiaofei_list = existing.get("jiaofei", [])
            existing_orders = {item.get("orderNo") for item in jiaofei_list}
            new_jiaofei_count = 0

            for item in new_data.get("jiaofei", []):
                order_no = item.get("orderNo")
                if order_no and order_no not in existing_orders:
                    jiaofei_list.append(item)
                    existing_orders.add(order_no)
                    new_jiaofei_count += 1

            if new_jiaofei_count > 0:
                jiaofei_list.sort(key=lambda x: x.get("orderDate", ""), reverse=True)
                existing["jiaofei"] = jiaofei_list
                has_updates = True
                _LOGGER.info("缴费记录新增 %d 条", new_jiaofei_count)

            if has_updates:
                await self.hass.async_add_executor_job(
                    self._store.write_gas_usage, existing
                )
                _LOGGER.info(
                    "数据已更新: 日数据 %d条, 缴费 %d条",
                    len(existing.get("daylist", [])),
                    len(existing.get("jiaofei", [])),
                )
            else:
                _LOGGER.info("没有新数据需要更新")

            # 无论是否有新数据，每天定时刷新时都执行一次燃气分配。
            # 分配逻辑内部按日期去重（add_consumption_record），重复执行是幂等的，
            # 但仅当配置了分配设备且已有日数据时才执行。
            if self._on_data_updated:
                try:
                    await self._on_data_updated()
                except Exception as e:
                    _LOGGER.warning("自动燃气分配失败: %s", e)

            return existing

        except UpdateFailed:
            raise
        except Exception as e:
            _LOGGER.exception("获取数据失败: %s", e)
            raise UpdateFailed(f"获取数据失败: {e}") from e
