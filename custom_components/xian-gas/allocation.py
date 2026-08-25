"""西安秦华天然气集成 - 燃气分配逻辑

根据设备使用时长占比，将每日燃气总量分配到各个设备。
使用 HA recorder API 查询实体状态历史，不走 HTTP。
"""

import json
import logging
from datetime import datetime, timedelta, timezone, time
from functools import partial
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states

from .const import CONF_ALLOCATION_DEVICES
from .store import GasStore

_LOGGER = logging.getLogger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))


def _format_duration(seconds: float) -> str:
    """格式化时长"""
    if seconds <= 0:
        return "0秒"
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    parts = []
    if h > 0:
        parts.append(f"{h}小时")
    if m > 0:
        parts.append(f"{m}分钟")
    if s > 0 or not parts:
        parts.append(f"{s}秒")
    return "".join(parts)


def _compute_device_duration(
    states: list[dict],
    start_time: datetime,
    end_time: datetime,
) -> tuple[float, int]:
    """计算设备在时间范围内的 on 状态总时长

    Args:
        states: 实体状态历史列表，每个元素包含 state 和 last_changed
        start_time: 统计开始时间（北京时间）
        end_time: 统计结束时间（北京时间）

    Returns:
        (total_duration_seconds, on_count)
    """
    if not states:
        return 0.0, 0

    # 确保时间是 offset-aware (北京时间)
    start_dt = start_time
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=BEIJING_TZ)
    end_dt = end_time
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=BEIJING_TZ)

    # 按时间排序
    sorted_states = sorted(
        states,
        key=lambda s: dt_util.as_local(s.get("last_changed", datetime.min))
        if s.get("last_changed")
        else datetime.min,
    )

    total_duration = 0.0
    on_count = 0
    current_state = "off"
    last_event_time = start_dt

    # 查找起始时间前的最后状态
    for s in sorted_states:
        event_time = s.get("last_changed")
        if event_time is None:
            continue
        event_time_local = dt_util.as_local(event_time)
        if event_time_local < start_dt:
            current_state = s.get("state", "off")
            last_event_time = event_time_local
        else:
            break

    _LOGGER.debug("起始状态: %s (时间: %s)", current_state, last_event_time)

    # 主循环
    for s in sorted_states:
        event_time = s.get("last_changed")
        if event_time is None:
            continue
        event_local = dt_util.as_local(event_time)

        if event_local < start_dt:
            continue
        if event_local > end_dt:
            break

        new_state = s.get("state", "off")

        if current_state == "on":
            seg_start = max(last_event_time, start_dt)
            seg_end = min(event_local, end_dt)
            duration = (seg_end - seg_start).total_seconds()
            if duration > 0:
                total_duration += duration
                _LOGGER.debug(
                    "关闭 %s | 持续: %.2f分钟",
                    event_local.strftime("%m-%d %H:%M:%S"),
                    duration / 60,
                )

        if current_state == "off" and new_state == "on":
            on_count += 1
            _LOGGER.debug(
                "开启 %s | 次数: %d",
                event_local.strftime("%m-%d %H:%M:%S"),
                on_count,
            )

        current_state = new_state
        last_event_time = event_local

    # 结束时仍在 on 状态
    if current_state == "on":
        seg_start = max(last_event_time, start_dt)
        seg_end = end_dt
        duration = (seg_end - seg_start).total_seconds()
        if duration > 0:
            total_duration += duration
            _LOGGER.debug("结束时仍在开启 | 持续: %.2f分钟", duration / 60)

    return total_duration, on_count


def _get_gas_period(hour: int, minute: int) -> tuple[datetime, datetime]:
    """计算燃气统计周期

    以每天指定的 hour:minute 为分界点。
    例如 18:30 为分界，则周期为昨天18:30到今日18:30。
    """
    now = datetime.now(BEIJING_TZ)
    today_boundary = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if now >= today_boundary:
        start_time = today_boundary - timedelta(days=1)
        end_time = today_boundary
    else:
        end_time = today_boundary - timedelta(days=1)
        start_time = end_time - timedelta(days=1)

    return start_time, end_time


def normalize_device_configs(device_configs) -> list:
    """将设备配置规范化为 list[dict] 新格式。

    兼容：
      - JSON 字符串（新格式: [{"entity": "...", "name": "..."}]）
      - JSON 字符串（旧格式: ["switch.xxx", ...]）
      - 已是 list/tuple：规范化为 dict 项
      - 空/非法：返回空列表

    用于容错修复历史遗留的字符串配置（config_flow 曾把 JSON 文本直接存入 options）。
    """
    if isinstance(device_configs, (list, tuple)):
        result = []
        for item in device_configs:
            if isinstance(item, dict):
                result.append(item)
            elif isinstance(item, str) and item.strip():
                result.append({"entity": item, "name": item})
        return result
    if isinstance(device_configs, str):
        text = device_configs.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            _LOGGER.error("设备分配配置不是合法 JSON: %s", text[:200])
            return []
        return normalize_device_configs(parsed)
    return []


def get_device_configs(entry) -> list:
    """从 config entry 读取设备分配配置（兼容 options 与 data 两处存储）。

    历史版本可能把 CONF_ALLOCATION_DEVICES 存在 entry.data（ConfigFlow 保存时），
    而新版本存在 entry.options（OptionsFlow 保存时）。两处都读取，取非空者。
    返回统一规范化为 list[dict] 新格式。
    """
    configs = entry.options.get(CONF_ALLOCATION_DEVICES, [])
    if not configs:
        configs = entry.data.get(CONF_ALLOCATION_DEVICES, [])
    return normalize_device_configs(configs)


def _extract_entity_ids(device_configs: list) -> list[str]:
    """从设备配置中提取 entity_id 列表"""
    ids = []
    for item in device_configs:
        if isinstance(item, dict):
            eid = item.get("entity", "")
            if eid:
                ids.append(eid)
        elif isinstance(item, str):
            ids.append(item)
    return ids


def _resolve_device_name(entity_id: str, device_configs: list) -> str:
    """从用户配置中查找设备的自定义名称"""
    short = entity_id.replace("switch.", "").replace("binary_sensor.", "")
    for item in device_configs:
        if isinstance(item, dict):
            if item.get("entity", "") == entity_id:
                return item.get("name", entity_id)
            cfg_short = item.get("entity", "").replace("switch.", "").replace("binary_sensor.", "")
            if cfg_short == short:
                return item.get("name", entity_id)
        elif isinstance(item, str):
            item_short = item.replace("switch.", "").replace("binary_sensor.", "")
            if item_short == short:
                return item
    return entity_id


async def run_allocation(
    hass: HomeAssistant,
    store: GasStore,
    device_configs: list,
    refresh_hour: int = 18,
    refresh_minute: int = 30,
) -> dict | None:
    """执行燃气分配计算

    Args:
        hass: HA core 实例
        store: 存储实例
        device_configs: 设备配置列表
            新格式: [{"entity": "switch.xxx", "name": "自定义名"}, ...]
            旧格式: ["switch.xxx", ...]
        refresh_hour: 统计周期分界小时
        refresh_minute: 统计周期分界分钟

    Returns:
        分配结果 dict 或 None（无数据时）
    """
    # 规范化配置（兼容历史遗留的 JSON 字符串格式），再提取纯 entity_id
    device_configs = normalize_device_configs(device_configs)
    device_entities = _extract_entity_ids(device_configs)
    # 1. 读取最新燃气数据，获取当日用气量（executor 中执行同步 I/O）
    gas_data = await hass.async_add_executor_job(store.read_gas_usage)
    daylist = gas_data.get("daylist", [])

    if not daylist:
        _LOGGER.warning("没有日数据，无法分配")
        return None

    # 取最新一天的用气量（daylist 已按日期降序排列）
    latest_day = daylist[0]
    gas_total_today = float(latest_day.get("usage", latest_day.get("gas_usage", latest_day.get("f_gas", 0))))

    if gas_total_today <= 0:
        _LOGGER.warning("当日用气量为 0，无法分配")
        return None

    _LOGGER.info("当日总用气量: %.3f m³ (日期: %s)", gas_total_today, latest_day.get("day"))

    # 2. 计算统计周期
    start_time, end_time = _get_gas_period(refresh_hour, refresh_minute)
    date_range = f"{start_time.strftime('%Y-%m-%d')} {refresh_hour:02d}:{refresh_minute:02d} - {end_time.strftime('%Y-%m-%d')} {refresh_hour:02d}:{refresh_minute:02d}"

    _LOGGER.info(
        "统计周期: %s 到 %s",
        start_time.strftime("%Y-%m-%d %H:%M:%S"),
        end_time.strftime("%Y-%m-%d %H:%M:%S"),
    )

    # 3. 查询每个设备的状态历史（使用 recorder API，不走 HTTP）
    device_results = {}

    for entity_id in device_entities:
        try:
            # 使用 recorder.get_significant_states 查询历史
            # 需要转换为 UTC 时间
            start_utc = dt_util.as_utc(start_time)
            end_utc = dt_util.as_utc(end_time)

            # 注意：不同版本 HA 的 get_significant_states 签名有差异。
            # 新版把第 5 个位置参数改成了废弃的 filters，若按位置传参会导致
            # 参数错位而抛 "Filters are no longer supported"。
            # 而 async_add_executor_job 只接受位置参数，不接受关键字参数。
            # 因此用 functools.partial 把参数先绑定好，再交给 executor 执行。
            # 这里只传各版本都稳定存在的前 4 个参数 + include_start_time_state，
            # 其余参数用默认值，避免某些版本移除可选参数导致兼容问题。
            query = partial(
                get_significant_states,
                hass,
                start_utc,
                end_utc,
                [entity_id],
                include_start_time_state=True,
            )
            states = await get_instance(hass).async_add_executor_job(query)

            entity_states = states.get(entity_id, []) if states else []
            _LOGGER.debug(
                "实体 %s: 获取到 %d 条状态记录",
                entity_id,
                len(entity_states),
            )

            # 转换为 dict 列表格式
            state_dicts = [
                {
                    "state": s.state,
                    "last_changed": s.last_changed,
                    "entity_id": s.entity_id,
                }
                for s in entity_states
            ]

            duration, count = _compute_device_duration(
                state_dicts, start_time, end_time
            )
            device_results[entity_id] = {
                "duration": duration,
                "count": count,
                "friendly_name": entity_id,  # 后续可从 state 对象获取
            }
            _LOGGER.info(
                "设备 %s: 使用时长 %s, %d 次",
                entity_id,
                _format_duration(duration),
                count,
            )

        except Exception as e:
            _LOGGER.error("查询实体 %s 历史失败: %s", entity_id, e)
            device_results[entity_id] = {
                "duration": 0,
                "count": 0,
                "friendly_name": entity_id,
            }

    # 4. 计算总时长并分配
    total_duration = sum(r["duration"] for r in device_results.values())

    if total_duration <= 0:
        _LOGGER.warning("所有设备总使用时长为 0，无法分配")
        return None

    # 分配
    allocation = {}
    for entity_id, result in device_results.items():
        if total_duration > 0:
            gas_amount = (result["duration"] / total_duration) * gas_total_today
            percentage = (result["duration"] / total_duration) * 100
        else:
            gas_amount = 0
            percentage = 0

        allocation[entity_id] = {
            "gas_consumption": round(gas_amount, 3),
            "duration_seconds": round(result["duration"]),
            "duration_formatted": _format_duration(result["duration"]),
            "usage_count": result["count"],
            "percentage": f"{percentage:.2f}%",
            "date_range": date_range,
        }

    # 5. 构建分配记录（嵌套格式，清晰易读）
    end_date_str = end_time.strftime("%Y-%m-%d")

    record = {
        "date": end_date_str,
        "gas_total": round(gas_total_today, 3),
        "devices": [],
    }

    for entity_id, data in allocation.items():
        short_name = entity_id.replace("switch.", "").replace("binary_sensor.", "")
        # 从用户配置中查找自定义名称
        custom_name = _resolve_device_name(entity_id, device_configs)
        record["devices"].append({
            "key": short_name,
            "entity": entity_id,
            "name": custom_name,
            "consumption": data["gas_consumption"],
            "duration_seconds": data["duration_seconds"],
            "duration_formatted": data["duration_formatted"],
            "usage_count": data["usage_count"],
            "percentage": data["percentage"],
        })

    await hass.async_add_executor_job(store.add_consumption_record, record)

    _LOGGER.info("燃气分配完成: %s", allocation)
    return allocation
