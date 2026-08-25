"""西安秦华天然气集成 - 本地 JSON 存储

存储到 .storage/xian_gas/ 目录。
文件操作是同步的，在 async 上下文中通过 async_add_executor_job 调用。
"""

import json
import logging
import os
from datetime import datetime, timezone, timedelta

_LOGGER = logging.getLogger(__name__)

# 北京时间时区
BEIJING_TZ = timezone(timedelta(hours=8))


def _to_beijing_iso() -> str:
    """返回北京时间 ISO 字符串"""
    now = datetime.now(BEIJING_TZ)
    return now.isoformat()


class GasStore:
    """燃气数据本地存储（同步文件 I/O，在 executor 中调用）"""

    def __init__(self, storage_dir: str, card_id: str = ""):
        self._storage_dir = storage_dir
        self._card_id = card_id
        self._usage_file = f"gas_usage_{card_id}.json" if card_id else "gas_usage.json"
        self._consumption_file = f"gas_consumption_{card_id}.json" if card_id else "gas_consumption.json"

    def init(self):
        """同步初始化，创建目录"""
        os.makedirs(self._storage_dir, exist_ok=True)

    def _file_path(self, filename: str) -> str:
        return os.path.join(self._storage_dir, filename)

    def _read_json(self, filename: str) -> dict | list | None:
        """同步读取 JSON 文件"""
        path = self._file_path(filename)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            _LOGGER.error("读取文件 %s 失败: %s", path, e)
            return None

    def _write_json(self, filename: str, data: dict | list) -> bool:
        """同步写入 JSON 文件"""
        path = self._file_path(filename)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            _LOGGER.error("写入文件 %s 失败: %s", path, e)
            return False

    # ==================== gas_usage.json ====================

    def get_default_gas_usage(self) -> dict:
        return {
            "date": None,
            "jval": None,
            "tablebase": None,
            "price": None,
            "daylist": [],
            "jiaofei": [],
            "last_updated": None,
        }

    def read_gas_usage(self) -> dict:
        """读取燃气使用数据，兼容旧格式"""
        data = self._read_json(self._usage_file)
        if data is None:
            return self.get_default_gas_usage()

        # 兼容旧格式：合并 benyue/shangyue 到 daylist
        if "benyue" in data or "shangyue" in data:
            daylist = []
            if data.get("benyue"):
                daylist.extend(data["benyue"])
            if data.get("shangyue"):
                daylist.extend(data["shangyue"])
            # 去重
            seen = set()
            unique = []
            for item in daylist:
                if item.get("day") not in seen:
                    seen.add(item["day"])
                    unique.append(item)
            unique.sort(key=lambda x: x.get("day", ""), reverse=True)
            data["daylist"] = unique
            data.pop("benyue", None)
            data.pop("shangyue", None)

        # 确保 daylist 存在
        if "daylist" not in data:
            data["daylist"] = []
        if "jiaofei" not in data:
            data["jiaofei"] = []

        return data

    def write_gas_usage(self, data: dict) -> bool:
        """写入燃气使用数据"""
        data["last_updated"] = _to_beijing_iso()
        return self._write_json(self._usage_file, data)

    # ==================== gas_consumption.json ====================

    def read_gas_consumption(self) -> list:
        """读取燃气分配数据"""
        data = self._read_json(self._consumption_file)
        return data if isinstance(data, list) else []

    def write_gas_consumption(self, data: list) -> bool:
        """写入燃气分配数据"""
        return self._write_json(self._consumption_file, data)

    def add_consumption_record(self, record: dict) -> bool:
        """添加一条燃气分配记录（按日期去重）"""
        existing = self.read_gas_consumption()
        date = record.get("date")

        # 去重
        if any(r.get("date") == date for r in existing):
            _LOGGER.info("日期 %s 的记录已存在，跳过", date)
            return False

        existing.insert(0, record)  # 最新记录放最前面
        return self.write_gas_consumption(existing)
