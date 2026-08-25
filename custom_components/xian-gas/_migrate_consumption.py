"""燃气分配历史数据迁移脚本

将旧版本 gas_consumption.json 中的设备 key 统一为新配置的 key，并补上 entity 字段。

背景：旧版本集成生成的记录里设备 key 是 ranqizao_gas/reshuiqi_gas，且没有 entity 字段；
新版本（配置 switch.youyanji/switch.reshuiqi）生成的记录 key 是 youyanji/reshuiqi。
同一物理设备在旧新记录中 key 不一致，导致传感器 history 无法聚合。

迁移映射（基于正式机配置 switch.youyanji=燃气灶、switch.reshuiqi=热水器）：
  ranqizao_gas  -> key=youyanji,  entity=switch.youyanji,  name=燃气灶
  reshuiqi_gas  -> key=reshuiqi,  entity=switch.reshuiqi,  name=热水器
  youyanji/reshuiqi -> 仅补 entity（如缺失）

用法：
  python _migrate_consumption.py <gas_consumption.json路径> [--dry-run]
"""
import json
import os
import shutil
import sys

# 迁移映射：旧 key -> (新 key, entity, name)
KEY_MAP = {
    "ranqizao_gas": ("youyanji", "switch.youyanji", "燃气灶"),
    "reshuiqi_gas": ("reshuiqi", "switch.reshuiqi", "热水器"),
}

# 新 key 对应的 entity（用于补全缺失 entity）
ENTITY_MAP = {
    "youyanji": "switch.youyanji",
    "reshuiqi": "switch.reshuiqi",
}


def migrate(path: str, dry_run: bool = False) -> dict:
    if not os.path.exists(path):
        print(f"文件不存在: {path}")
        sys.exit(1)

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    changed_records = 0
    changed_devices = 0
    total_devices = 0

    for record in data:
        devices = record.get("devices", [])
        if not isinstance(devices, list):
            continue
        record_changed = False
        for dev in devices:
            if not isinstance(dev, dict):
                continue
            total_devices += 1
            key = dev.get("key")
            modified = False

            if key in KEY_MAP:
                new_key, entity, name = KEY_MAP[key]
                dev["key"] = new_key
                dev["entity"] = entity
                dev["name"] = name
                modified = True
            elif key in ENTITY_MAP:
                if not dev.get("entity"):
                    dev["entity"] = ENTITY_MAP[key]
                    modified = True

            if modified:
                changed_devices += 1
                record_changed = True

        if record_changed:
            changed_records += 1

    print(f"记录总数: {len(data)}")
    print(f"设备条目总数: {total_devices}")
    print(f"需修改的记录数: {changed_records}")
    print(f"需修改的设备条目数: {changed_devices}")

    if dry_run:
        print("DRY-RUN 模式，不写入文件")
        return {"changed_records": changed_records, "changed_devices": changed_devices}

    # 备份
    backup = path + ".bak"
    shutil.copy2(path, backup)
    print(f"已备份到: {backup}")

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("迁移完成，已写回文件")
    return {"changed_records": changed_records, "changed_devices": changed_devices}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    dry_run = "--dry-run" in sys.argv
    migrate(sys.argv[1], dry_run=dry_run)
