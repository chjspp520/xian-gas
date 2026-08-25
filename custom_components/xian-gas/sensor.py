"""西安秦华天然气集成 - 传感器实体

传感器数据全部来自本地 JSON 文件，每 30 秒轮询检测变化。
- 基础传感器：余额、数据、缴费记录、单价、合计、本月、上月（始终存在）
- 分配传感器：根据 gas_consumption.json 中实际设备动态创建
"""

import logging
from datetime import timedelta, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers import entity_registry as er

from .const import (
    DOMAIN,
    DEVICE_NAME,
    SENSOR_GAS_BALANCE,
    SENSOR_GAS_DATA,
    SENSOR_GAS_JIAOFEI,
    SENSOR_GAS_PRICE,
    SENSOR_GAS_TOTAL,
    SENSOR_GAS_BENYUE,
    SENSOR_GAS_SHANGYUE,
)
from .allocation import get_device_configs
from .coordinator import XianGasCoordinator
from .store import GasStore

_LOGGER = logging.getLogger(__name__)

_POLL_INTERVAL = timedelta(seconds=30)

_ALLOCATION_SENSORS: list["XianGasDeviceSensor"] = []
_ALL_SENSORS: list = []  # 所有传感器（基础 + 分配），供手动刷新时主动更新状态

# ---- 内存缓存 ----
_cached_gas_usage: dict | None = None
_cached_consumption: list | None = None
_cached_usage_hash: int = 0
_cached_consumption_hash: int = 0
_device_info: dict = {}
_card_id: str = ""  # 用于生成 entity_id 前缀


def _compute_hash(data) -> int:
    try:
        return hash(str(data))
    except Exception:
        return 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    """设置传感器平台"""
    entry_data = hass.data[DOMAIN][config_entry.entry_id]
    coordinator: XianGasCoordinator = entry_data["coordinator"]
    store: GasStore = entry_data["store"]
    device_entities = get_device_configs(config_entry)
    global _device_info, _card_id
    _card_id = entry_data["card_id"]
    _device_info = {
        "identifiers": entry_data["device_identifiers"],
        "name": entry_data["device_name"],
        "manufacturer": "西安秦华天然气",
        "model": "燃气表",
    }

    # ---- 首次加载缓存 ----
    global _cached_gas_usage, _cached_consumption, _cached_usage_hash, _cached_consumption_hash
    _cached_gas_usage = await hass.async_add_executor_job(store.read_gas_usage)
    _cached_consumption = await hass.async_add_executor_job(store.read_gas_consumption)
    _cached_usage_hash = _compute_hash(_cached_gas_usage)
    _cached_consumption_hash = _compute_hash(_cached_consumption)

    # ---- 基础传感器 ----
    base_sensors = [
        XianGasBalanceSensor(coordinator),
        XianGasDataSensor(coordinator),
        XianGasJiaofeiSensor(coordinator),
        XianGasPriceSensor(coordinator),
        XianGasTotalSensor(coordinator),
        XianGasBenyueSensor(coordinator),
        XianGasShangyueSensor(coordinator),
        XianGasTodayUsageSensor(coordinator),
    ]

    # ---- 分配设备传感器 ----
    allocation_sensors = _build_allocation_sensors(coordinator, device_entities)
    _ALLOCATION_SENSORS.clear()
    _ALLOCATION_SENSORS.extend(allocation_sensors)

    all_sensors = base_sensors + allocation_sensors
    async_add_entities(all_sensors)
    global _ALL_SENSORS
    _ALL_SENSORS = all_sensors

    # 强制修正 entity_id（通过 unique_id 查找实体，设为指定 ID）
    reg = er.async_get(hass)
    for sensor in all_sensors:
        target_id = f"sensor.gas_{_card_id}_{sensor._entity_key}"
        entry = reg.async_get_entity_id("sensor", DOMAIN, sensor._attr_unique_id)
        if entry and entry != target_id:
            reg.async_update_entity(entry, new_entity_id=target_id)

    # ---- 定期轮询 ----
    async def _poll_json(_now=None):
        await async_refresh_entities(hass, store, coordinator, async_add_entities)

    async_track_time_interval(hass, _poll_json, _POLL_INTERVAL)


async def async_refresh_entities(
    hass: HomeAssistant,
    store: GasStore,
    coordinator: XianGasCoordinator,
    async_add_entities: AddEntitiesCallback | None = None,
) -> None:
    """重新读取本地 JSON 并强制刷新所有传感器实体。

    供手动刷新按钮调用：点击按钮执行燃气分配（写入 gas_consumption.json）后，
    立即刷新实体状态与属性，无需等待 30 秒轮询。
    """
    global _cached_gas_usage, _cached_consumption, _cached_usage_hash, _cached_consumption_hash, _ALL_SENSORS

    # 通过 executor 读取 JSON，避免阻塞事件循环
    new_usage = await hass.async_add_executor_job(store.read_gas_usage)
    new_consumption = await hass.async_add_executor_job(store.read_gas_consumption)
    new_usage_hash = _compute_hash(new_usage)
    new_consumption_hash = _compute_hash(new_consumption)

    usage_changed = new_usage_hash != _cached_usage_hash
    consumption_changed = new_consumption_hash != _cached_consumption_hash

    if usage_changed:
        _cached_gas_usage = new_usage
        _cached_usage_hash = new_usage_hash

    if consumption_changed:
        _cached_consumption = new_consumption
        _cached_consumption_hash = new_consumption_hash

    # 刷新全部传感器（基础 + 分配设备）
    if usage_changed or consumption_changed:
        for entity in _ALL_SENSORS:
            if entity.hass:
                entity.async_write_ha_state()

    # 检测新增设备（从扁平格式解析）
    if consumption_changed and new_consumption:
        existing_names = {s._device_key for s in _ALLOCATION_SENSORS}
        new_devices = []
        latest = new_consumption[0] if new_consumption else {}
        for key in _parse_device_keys(latest):
            if key not in existing_names:
                sensor = XianGasDeviceSensor(coordinator, key)
                new_devices.append(sensor)
                _ALLOCATION_SENSORS.append(sensor)
                _ALL_SENSORS.append(sensor)
        if new_devices and async_add_entities:
            async_add_entities(new_devices)
            reg2 = er.async_get(hass)
            for s in new_devices:
                target_id = f"sensor.gas_{_card_id}_{s._device_key}"
                entry = reg2.async_get_entity_id("sensor", DOMAIN, s._attr_unique_id)
                if entry and entry != target_id:
                    reg2.async_update_entity(entry, new_entity_id=target_id)
                s.async_write_ha_state()


def _parse_device_keys(record: dict) -> list[str]:
    """从记录中解析所有设备 key，兼容三种格式：

    1. 新格式: {"devices": [{"key": "youyanji", ...}, ...]}
    2. 旧嵌套: {"devices": {"youyanji": {...}, ...}}
    3. 旧扁平: {"youyanji_consumption": ..., ...}
    """
    devices = record.get("devices", [])
    keys = set()

    if isinstance(devices, list):
        for dev in devices:
            if isinstance(dev, dict) and "key" in dev:
                keys.add(dev["key"])
    elif isinstance(devices, dict):
        keys.update(devices.keys())

    # 兼容旧扁平格式
    RESERVED = {"date", "gas_total", "last_updated", "devices"}
    for field in record:
        if field in RESERVED:
            continue
        if field.endswith("_consumption"):
            keys.add(field[:-len("_consumption")])

    return list(keys)


def _build_allocation_sensors(
    coordinator: XianGasCoordinator,
    device_entities: list,
) -> list["XianGasDeviceSensor"]:
    """根据缓存中的 gas_consumption 创建设备传感器"""
    sensors = []
    if not _cached_consumption:
        return sensors

    latest = _cached_consumption[0]

    # 新格式中每个 device 自带 name，优先使用
    devices_list = latest.get("devices", [])
    data_names = {}
    if isinstance(devices_list, list):
        for dev in devices_list:
            if "key" in dev:
                data_names[dev["key"]] = dev.get("name", dev["key"])

    device_keys = _parse_device_keys(latest)

    for device_key in device_keys:
        # 优先：JSON 数据中自带的 name → 用户配置的 name → device_key
        if device_key in data_names:
            friendly_name = data_names[device_key]
        else:
            friendly_name = _resolve_friendly_name(device_key, device_entities)
        sensor = XianGasDeviceSensor(coordinator, device_key, friendly_name)
        sensors.append(sensor)

    return sensors


def _resolve_friendly_name(device_key: str, device_entities: list) -> str:
    """根据 device_key 匹配用户配置的名称。

    device_entities 格式：
      - 旧格式: ["switch.youyanji", "switch.reshuiqi"]
      - 新格式: [{"entity": "switch.youyanji", "name": "燃气灶"}, ...]
    """
    for item in device_entities:
        if isinstance(item, dict):
            entity_id = item.get("entity", "")
            name = item.get("name", "")
            short = entity_id.replace("switch.", "").replace("binary_sensor.", "")
            if short == device_key:
                return name if name else entity_id
        elif isinstance(item, str):
            # 兼容旧格式
            short = item.replace("switch.", "").replace("binary_sensor.", "")
            if short == device_key:
                return item
    return device_key


# ==================== 基类 ====================


class XianGasBaseSensor(CoordinatorEntity, SensorEntity):
    """传感器基类"""

    _attr_has_entity_name = True

    def __init__(self, coordinator: XianGasCoordinator):
        self._attr_device_info = _device_info
        self._attr_unique_id = f"gas_{_card_id}_{self._entity_key}"
        super().__init__(coordinator)


# ==================== 基础传感器 ====================


class XianGasBalanceSensor(XianGasBaseSensor):
    """余额传感器"""

    _entity_key = "balance"
    _attr_translation_key = "gas_balance"
    _attr_native_unit_of_measurement = "CNY"
    _attr_icon = "mdi:cash"

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return None
        jval = data.get("jval")
        if jval is not None:
            try:
                return float(jval)
            except (ValueError, TypeError):
                pass
        return None

    @property
    def extra_state_attributes(self):
        data = _cached_gas_usage
        if not data:
            return {}
        return {
            "date": data.get("date"),
            "tablebase": data.get("tablebase"),
            "price": data.get("price"),
            "last_updated": data.get("last_updated"),
        }


class XianGasDataSensor(XianGasBaseSensor):
    """燃气数据传感器 - 基础数据 + daylist

    注意：state 值取的是余额 jval（元），因此单位是 CNY 而非 m³。
    """

    _entity_key = "day_data"
    _attr_translation_key = "gas_data"
    _attr_native_unit_of_measurement = "CNY"
    _attr_icon = "mdi:cash"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return None
        jval = data.get("jval")
        if jval is not None:
            try:
                return float(jval)
            except (ValueError, TypeError):
                pass
        return None

    @property
    def extra_state_attributes(self):
        data = _cached_gas_usage
        if not data:
            return {}
        return {
            "date": data.get("date"),
            "tablebase": data.get("tablebase"),
            "price": data.get("price"),
            "daylist": data.get("daylist", []),
            "last_updated": data.get("last_updated"),
        }


class XianGasJiaofeiSensor(XianGasBaseSensor):
    """缴费记录传感器 - state 为缴费总额"""

    _entity_key = "payment_record"
    _attr_translation_key = "gas_jiaofei"
    _attr_icon = "mdi:receipt"
    _attr_native_unit_of_measurement = "CNY"

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return 0.0
        jiaofei_list = data.get("jiaofei", [])
        total = 0.0
        for item in jiaofei_list:
            money = item.get("orderMoney")
            if money is not None:
                try:
                    total += float(money)
                except (ValueError, TypeError):
                    pass
        return round(total, 2) if total > 0 else 0.0

    @property
    def extra_state_attributes(self):
        data = _cached_gas_usage
        if not data:
            return {}
        jiaofei_list = data.get("jiaofei", [])
        return {
            "jiaofei": jiaofei_list,
            "count": len(jiaofei_list),
            "total": self.native_value,
        }


class XianGasPriceSensor(XianGasBaseSensor):
    """单价传感器"""

    _entity_key = "price"
    _attr_translation_key = "gas_price"
    _attr_native_unit_of_measurement = "CNY/m³"
    _attr_icon = "mdi:tag"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return None
        price = data.get("price")
        if price is not None:
            try:
                return float(price)
            except (ValueError, TypeError):
                pass
        return None


class XianGasTotalSensor(XianGasBaseSensor):
    """合计用量（累计用气量 tablebase）"""

    _entity_key = "total"
    _attr_translation_key = "gas_total"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_icon = "mdi:counter"
    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return None
        tablebase = data.get("tablebase")
        if tablebase is not None:
            try:
                return float(tablebase)
            except (ValueError, TypeError):
                pass
        return None


class XianGasBenyueSensor(XianGasBaseSensor):
    """本月用量（daylist 中当月 usage 求和）"""

    _entity_key = "this_month_usage"
    _attr_translation_key = "gas_benyue"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_icon = "mdi:calendar-month"
    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return 0.0
        daylist = data.get("daylist", [])
        current_month = datetime.now().strftime("%Y-%m")
        total = 0.0
        for item in daylist:
            day = item.get("day", "")
            if day and day.startswith(current_month):
                try:
                    total += float(item.get("usage", item.get("gas_usage", item.get("f_gas", 0))))
                except (ValueError, TypeError):
                    pass
        return round(total, 3) if total > 0 else 0.0


class XianGasShangyueSensor(XianGasBaseSensor):
    """上月用量（daylist 中上月 usage 求和）"""

    _entity_key = "last_month_usage"
    _attr_translation_key = "gas_shangyue"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_icon = "mdi:calendar-arrow-left"
    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return 0.0
        daylist = data.get("daylist", [])
        now = datetime.now()
        if now.month == 1:
            last_month = f"{now.year - 1}-12"
        else:
            last_month = f"{now.year}-{now.month - 1:02d}"
        total = 0.0
        for item in daylist:
            day = item.get("day", "")
            if day and day.startswith(last_month):
                try:
                    total += float(item.get("usage", item.get("gas_usage", item.get("f_gas", 0))))
                except (ValueError, TypeError):
                    pass
        return round(total, 3) if total > 0 else 0.0


class XianGasTodayUsageSensor(XianGasBaseSensor):
    """今日用气量（daylist 中当天 usage）"""

    _entity_key = "today_usage"
    _attr_translation_key = "gas_today_usage"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_icon = "mdi:calendar-today"
    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator):
        super().__init__(coordinator)

    @property
    def native_value(self):
        data = _cached_gas_usage
        if not data:
            return None
        daylist = data.get("daylist", [])
        today = datetime.now().strftime("%Y-%m-%d")
        # 优先取今日用量；今日无数据时回退到最近一条记录
        item = next((i for i in daylist if i.get("day") == today), None)
        if item is None:
            dated = [i for i in daylist if i.get("day")]
            item = max(dated, key=lambda i: i["day"]) if dated else None
        if item is None:
            return None
        try:
            return float(item.get("usage", item.get("gas_usage", item.get("f_gas", 0))))
        except (ValueError, TypeError):
            return None

    @property
    def extra_state_attributes(self):
        data = _cached_gas_usage
        if not data:
            return {}
        daylist = data.get("daylist", [])
        today = datetime.now().strftime("%Y-%m-%d")
        item = next((i for i in daylist if i.get("day") == today), None)
        if item is None:
            dated = [i for i in daylist if i.get("day")]
            item = max(dated, key=lambda i: i["day"]) if dated else None
        if item is None:
            return {"day": today, "last_updated": data.get("last_updated")}
        return {
            "day": item.get("day", today),
            "cost": item.get("cost"),
            "price": data.get("price"),
            "last_updated": data.get("last_updated"),
        }


# ==================== 分配设备传感器（动态创建） ====================


class XianGasDeviceSensor(XianGasBaseSensor):
    """单个设备的燃气使用量传感器"""

    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:fire"

    def __init__(
        self,
        coordinator: XianGasCoordinator,
        device_key: str,
        friendly_name: str = "",
    ):
        self._entity_key = device_key
        self._device_key = device_key
        self._custom_name = friendly_name or device_key
        self._attr_unique_id = f"gas_{_card_id}_{device_key}"
        super().__init__(coordinator)

        if any(kw in device_key.lower() for kw in ("reshuiqi", "heater", "water", "hot")):
            self._attr_icon = "mdi:water-boiler"
        elif any(kw in device_key.lower() for kw in ("zao", "stove", "cook", "youyanji")):
            self._attr_icon = "mdi:stove"

    @property
    def name(self):
        return self._custom_name

    @property
    def native_value(self):
        history = self._get_device_history()
        if history:
            val = history[0].get("usage")
            if val is not None:
                try:
                    return float(val)
                except (ValueError, TypeError):
                    pass
        return None

    @property
    def extra_state_attributes(self):
        history = self._get_device_history()
        if not history:
            return {}
        return {"history": history}

    def _get_device_history(self) -> list:
        """获取该设备全部历史记录"""
        records = _cached_consumption
        if not records:
            return []
        result = []
        for record in records:
            devices = record.get("devices", [])
            if isinstance(devices, list):
                for dev in devices:
                    if dev.get("key") == self._device_key:
                        result.append({
                            "day": record.get("date"),
                            "usage": dev.get("consumption"),
                            "on_count": dev.get("usage_count"),
                            "duration": dev.get("duration_seconds"),
                            "percentage": dev.get("percentage"),
                        })
                        break
        return result

    def _get_device_record(self) -> dict | None:
        records = _cached_consumption
        if not records:
            return None
        for record in records:
            # 1. 新格式: devices 是 list
            devices = record.get("devices", [])
            if isinstance(devices, list):
                for dev in devices:
                    if dev.get("key") == self._device_key:
                        return {**dev, "date": record.get("date")}
            # 2. 旧嵌套格式: devices 是 dict
            elif isinstance(devices, dict) and self._device_key in devices:
                dev = devices[self._device_key]
                return {
                    **dev,
                    "consumption": dev.get("gas_consumption", dev.get("consumption")),
                    "date": record.get("date"),
                }
            # 3. 旧扁平格式: {device_key}_consumption
            consumption_field = f"{self._device_key}_consumption"
            if consumption_field in record:
                return {
                    "consumption": record.get(consumption_field),
                    "duration_seconds": record.get(f"{self._device_key}_duration_seconds"),
                    "duration_formatted": record.get(f"{self._device_key}_duration_formatted"),
                    "usage_count": record.get(f"{self._device_key}_usage_count"),
                    "percentage": record.get(f"{self._device_key}_percentage"),
                    "date": record.get("date"),
                }
        return None
