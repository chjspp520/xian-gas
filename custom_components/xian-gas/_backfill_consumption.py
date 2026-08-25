"""从旧版扁平格式 gas_consumption.json 补充缺失日期的数据到新版格式文件。

旧版扁平格式字段（如 ranqizao_gas_consumption/reshuiqi_gas_consumption 等）
会被转换为新版嵌套格式（devices 列表，key=youyanji/reshuiqi，含 entity/name）。

用法：
  python _backfill_consumption.py <源文件.json> <目标文件.json> [--dry-run]
"""
import json
import os
import shutil
import sys

# 旧字段前缀 -> (新 key, entity, name)
DEVICE_PREFIX_MAP = {
    "ranqizao_gas": ("youyanji", "switch.youyanji", "燃气灶"),
    "reshuiqi_gas": ("reshuiqi", "switch.reshuiqi", "热水器"),
}

# 需要转换的字段后缀
FIELD_SUFFIXES = [
    "consumption",
    "duration_seconds",
    "duration_formatted",
    "usage_count",
    "percentage",
    "date_range",
]


def _convert_flat_record(record: dict) -> dict | None:
    """把一条旧扁平格式记录转换为新嵌套格式，返回新记录或 None。"""
    devices = []
    for prefix, (new_key, entity, name) in DEVICE_PREFIX_MAP.items():
        dev = {"key": new_key, "name": name}
        has_data = False
        for suffix in FIELD_SUFFIXES:
            field = f"{prefix}_{suffix}"
            if field not in record:
                continue
            value = record[field]
            # 数值字段统一转成数字（源文件旧格式里 consumption 是字符串）
            if suffix == "consumption":
                try:
                    value = round(float(value), 3)
                except (ValueError, TypeError):
                    pass
            dev[suffix] = value
            has_data = True
        if has_data:
            dev["entity"] = entity
            devices.append(dev)

    if not devices:
        return None

    # gas_total = 各设备 consumption 之和
    gas_total = 0.0
    for dev in devices:
        try:
            gas_total += float(dev.get("consumption", 0))
        except (ValueError, TypeError):
            pass

    return {
        "date": record.get("date"),
        "gas_total": round(gas_total, 3),
        "devices": devices,
    }


def backfill(src_path: str, dst_path: str, dry_run: bool = False) -> dict:
    if not os.path.exists(src_path):
        print(f"源文件不存在: {src_path}")
        sys.exit(1)
    if not os.path.exists(dst_path):
        print(f"目标文件不存在: {dst_path}")
        sys.exit(1)

    with open(src_path, "r", encoding="utf-8") as f:
        src_data = json.load(f)
    with open(dst_path, "r", encoding="utf-8") as f:
        dst_data = json.load(f)

    dst_dates = {r["date"] for r in dst_data}
    added = []
    skipped = []

    for record in src_data:
        date = record.get("date")
        if date in dst_dates:
            continue  # 目标文件已有该日期
        converted = _convert_flat_record(record)
        if converted is None:
            skipped.append(date)
            continue
        dst_data.append(converted)
        dst_dates.add(date)
        added.append(date)

    # 按日期降序排序
    dst_data.sort(key=lambda x: x.get("date", ""), reverse=True)

    print(f"补充了 {len(added)} 条: {added}")
    if skipped:
        print(f"跳过（无设备数据）: {skipped}")

    if dry_run:
        print("DRY-RUN 模式，不写入文件")
        return {"added": added, "skipped": skipped}

    # 备份
    backup = dst_path + ".bak"
    shutil.copy2(dst_path, backup)
    print(f"已备份到: {backup}")

    with open(dst_path, "w", encoding="utf-8") as f:
        json.dump(dst_data, f, ensure_ascii=False, indent=2)
    print("补充完成，已写回文件")
    return {"added": added, "skipped": skipped}


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    dry_run = "--dry-run" in sys.argv
    backfill(sys.argv[1], sys.argv[2], dry_run=dry_run)
