# 西安秦华天然气（xian_gas）

Home Assistant 自定义集成，用于对接西安秦华燃气（wkf.qhgas.com）微信端 API，获取燃气余额、日用量、缴费记录，并支持**按设备使用时长占比自动分配每日用气量**。

- 域名：`xian_gas`
- IoT 类型：`cloud_polling`（云端轮询）
- 依赖集成：`recorder`（查询实体历史状态用于燃气分配）
- 当前版本：1.0.0

---

## 目录

- [功能特性](#功能特性)
- [安装](#安装)
- [配置](#配置)
- [燃气分配功能](#燃气分配功能)
- [实体清单](#实体清单)
- [数据存储](#数据存储)
- [手动刷新按钮](#手动刷新按钮)
- [常见问题](#常见问题)

---

## 功能特性

1. **自动获取燃气数据**：每天在配置的时刻自动从秦华燃气 API 拉取数据：
   - 燃气余额、累计用气量（表底）、当前单价
   - 本月/上月每日用气量明细（daylist）
   - 缴费记录（jiaofei）
2. **本地持久化**：原始数据与分配结果分别存储为 JSON 文件，重启不丢失，且数据自动增量合并（按日期/订单号去重）。
3. **燃气分配**：根据用户配置的设备实体（如燃气灶、热水器），通过 HA recorder 查询其开关历史，按 **on 状态时长占比** 将每日总用气量分配到各设备，生成每日分配记录。
4. **丰富的传感器实体**：余额、单价、本月/上月用量、今日用气量、缴费总额等，设备传感器按 JSON 中实际设备**动态创建**。
5. **手动刷新按钮**：一键完成「拉取 API 数据 → 执行燃气分配 → 立即刷新实体状态」，无需等待定时轮询。
6. **多用户支持**：存储文件名包含卡号（如 `gas_usage_xxxxxx.json`），可区分不同燃气账户（配置流为单实例，多账户可复制配置目录区分）。

---

## 安装

### 方式一：手动复制

1. 将 `custom_components/xian_gas` 目录复制到 Home Assistant 配置目录下的 `custom_components/` 中：
   ```
   <HA配置目录>/custom_components/xian_gas/
   ```
2. 重启 Home Assistant。

### 方式二：HACS（如已发布）

在 HACS 中添加自定义仓库后安装，重启 Home Assistant。

> 提示：此集成依赖 `recorder` 组件，请确保 HA 已启用「历史数据」记录（默认开启）。

---

## 配置

### 1. 添加集成

打开 **设置 → 设备与服务 → 添加集成**，搜索 **西安秦华天然气**（xian_gas）。

首次添加需要填写以下参数：

| 配置项 | 键名 | 必填 | 说明 |
| --- | --- | --- | --- |
| 卡号 | `card_id` | 是 | 燃气卡号（cardId），用于 API 请求与存储文件名 |
| 用户名 | `user_name` | 是 | 燃气账户用户名（userName） |
| 用户ID | `user_id` | 是 | 燃气账户用户ID（userId） |
| TokenS - meterRead | `token_s_meter_read` | 是 | 获取基础数据（余额/表底/单价）接口的 TokenS |
| TokenS - getFulseAnalysis(本月) | `token_s_fulse_benyue` | 是 | 本月用气分析接口的 TokenS |
| TokenS - getFulseAnalysis(上月) | `token_s_fulse_shangyue` | 是 | 上月用气分析接口的 TokenS |
| TokenS - searchSellgas | `token_s_search_sellgas` | 是 | 缴费记录查询接口的 TokenS |
| 刷新时间 - 小时 | `refresh_hour` | 否 | 每日刷新时刻（小时 0-23），默认 `18` |
| 刷新时间 - 分钟 | `refresh_minute` | 否 | 每日刷新时刻（分钟 0-59），默认 `30` |

> **TokenS 获取方式**：登录秦华燃气微信公众号/小程序，抓包 `wkf.qhgas.com` 接口请求中的 `tokenS` 字段（或参照 `qinhua_gas` 集成）。这些 TokenS 对应不同接口，不能混用。

### 2. 修改配置（选项）

集成添加后可随时修改参数：**设备与服务 → 西安秦华天然气 → 选项**，分两步：

- **第一步「基础配置」**：修改卡号、用户名、TokenS、刷新时间等。
- **第二步「燃气分配设备」**：配置参与燃气分配的设备列表（见下节）。

> 修改刷新时间后立即生效（会重建每日定时器），无需重启 HA。

---

## 燃气分配功能

### 功能原理

将每天的燃气总用气量，按各设备在统计周期内的 **on 状态总时长占比** 进行分配：

```
设备分配量 = 当日总用气量 × (该设备 on 总时长 / 所有设备 on 总时长之和)
```

- 设备状态历史通过 HA `recorder` 组件查询（不走 HTTP），支持 `switch.xxx` / `binary_sensor.xxx` 等实体。
- 分配结果写入 `gas_consumption_{卡号}.json`，按日期去重（同一日期只保留一条记录）。

### 统计周期

以配置的**刷新时刻**为分界点。例如刷新时间为 `18:30`，则：

- 统计周期 = **昨天 18:30 → 今天 18:30**
- 该周期内设备使用时长计入「今天」这条分配记录（记录 `date` 为周期结束日）

### 设备配置格式

在「选项 → 燃气分配设备」中填写 **JSON 数组**，每个元素包含：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `entity` | 是 | 设备实体 ID（如 `switch.youyanji`） |
| `name` | 否 | 自定义名称（如「燃气灶」），用于传感器显示名与分配记录 |

示例（默认值）：

```json
[
  {"entity": "switch.youyanji", "name": "燃气灶"},
  {"entity": "switch.reshuiqi", "name": "热水器"}
]
```

兼容旧格式（仅实体 ID 字符串数组）：

```json
["switch.youyanji", "switch.reshuiqi"]
```

> 未配置设备（或列表为空）时，跳过分配步骤，仅保留原始燃气数据功能。

### 分配触发时机

1. **每日定时刷新**后自动执行（与数据拉取同步，按日期幂等去重）。
2. **手动刷新按钮**按下后执行。

---

## 实体清单

以下 `{卡号}` 为配置的 `card_id`，`{设备key}` 为分配配置中 `entity` 去掉域前缀（如 `switch.youyanji` → `youyanji`）。

### 传感器（基础，始终存在）

| 实体 ID | 名称 | 单位 | 状态值含义 |
| --- | --- | --- | --- |
| `sensor.gas_{卡号}_balance` | 燃气余额 | 元（CNY） | 当前余额 |
| `sensor.gas_{卡号}_day_data` | 燃气数据 | 元（CNY） | 余额（属性含 date/tablebase/price/daylist 完整日数据） |
| `sensor.gas_{卡号}_payment_record` | 燃气缴费记录 | 元（CNY） | 缴费总额（属性含 jiaofei 明细/count） |
| `sensor.gas_{卡号}_price` | 燃气单价 | CNY/m³ | 当前气价 |
| `sensor.gas_{卡号}_total` | 燃气合计用量 | m³ | 累计用气量（表底） |
| `sensor.gas_{卡号}_this_month_usage` | 燃气本月用量 | m³ | daylist 中当月 usage 求和 |
| `sensor.gas_{卡号}_last_month_usage` | 燃气上月用量 | m³ | daylist 中上月 usage 求和 |
| `sensor.gas_{卡号}_today_usage` | 今日用气量 | m³ | 当天 usage；**今日无数据时自动回退显示最近一条记录** |

### 传感器（分配设备，动态创建）

| 实体 ID | 名称 | 单位 | 状态值含义 |
| --- | --- | --- | --- |
| `sensor.gas_{卡号}_{设备key}` | 设备自定义名称 | m³ | 最新分配记录中该设备的分量（属性 `history` 为全部历史） |

- 设备传感器依据 `gas_consumption_{卡号}.json` 中的设备**自动创建**，JSON 新增设备后无需重启。
- 图标自动匹配：热水器类（`reshuiqi`/`heater`/`water`/`hot`）→ `mdi:water-boiler`；灶具类（`zao`/`stove`/`cook`/`youyanji`）→ `mdi:stove`；其他 → `mdi:fire`。

### 按钮

| 实体 ID | 名称 | 功能 |
| --- | --- | --- |
| `button.gas_{卡号}_refresh` | 手动刷新 | ① 拉取 API 数据 → ② 执行燃气分配 → ③ 立即刷新所有传感器状态 |

---

## 数据存储

数据保存在 HA 配置目录下 `.storage/xian_gas/` 文件夹中（按卡号区分文件）：

| 文件 | 内容 |
| --- | --- |
| `gas_usage_{卡号}.json` | 燃气原始数据（基础字段 + 日用量 + 缴费记录） |
| `gas_consumption_{卡号}.json` | 燃气分配结果（每日记录，最新在前） |

### gas_usage 结构示例

```json
{
  "date": "2026-08-25",
  "jval": 128.65,
  "tablebase": 356.8,
  "price": 2.18,
  "daylist": [
    {"day": "2026-08-25", "usage": 0.52, "cost": 1.13},
    {"day": "2026-08-24", "usage": 0.0, "cost": 0.0}
  ],
  "jiaofei": [
    {"orderNo": "20260825123456", "orderMoney": 100.0, "orderDate": "2026-08-25"}
  ],
  "last_updated": "2026-08-25T18:30:01+08:00"
}
```

> 日数据字段已统一为 `usage`（用量，m³）与 `cost`（费用，元），历史旧字段（`f_gas`/`gas_usage`/`e_gas`/`gas_cost`）在读取与合并时自动兼容/规范化。

### gas_consumption 结构示例

```json
[
  {
    "date": "2026-08-25",
    "gas_total": 0.52,
    "devices": [
      {
        "key": "youyanji",
        "entity": "switch.youyanji",
        "name": "燃气灶",
        "consumption": 0.31,
        "duration_seconds": 1860,
        "duration_formatted": "31分钟",
        "usage_count": 3,
        "percentage": "60.00%"
      },
      {
        "key": "reshuiqi",
        "entity": "switch.reshuiqi",
        "name": "热水器",
        "consumption": 0.21,
        "duration_seconds": 1240,
        "duration_formatted": "20分钟40秒",
        "usage_count": 2,
        "percentage": "40.00%"
      }
    ]
  }
]
```

> 兼容历史旧格式：旧嵌套格式（`devices` 为 dict）与旧扁平格式（`{设备key}_consumption` 字段）均可在读取时解析。

---

## 手动刷新按钮

1. 在仪表盘添加实体 `button.gas_{卡号}_refresh`（或直接在设备页操作）。
2. 点击后依次执行：
   - 立即调用 API 拉取最新燃气数据并合并入库；
   - 执行燃气分配（读取各设备在统计周期内的 on 时长，计算分量并写入 JSON）；
   - 立即刷新所有传感器实体的状态与属性（无需等待 30 秒轮询）。

---

## 常见问题

**Q1：数据不更新 / 传感器显示未知？**
- 检查 HA 日志中 `xian_gas` 相关错误（`API error` / `Request to ... failed`），确认卡号、用户名、TokenS 是否正确有效。
- 检查网络能否访问 `wkf.qhgas.com`。
- 定时刷新由「刷新时间」控制（默认每天 18:30），也可点击「手动刷新」按钮立即触发。

**Q2：燃气分配没有结果？**
- 确认已在「选项 → 燃气分配设备」配置设备 JSON。
- 确认 `gas_usage` 中有当日日数据且用量 > 0。
- 确认统计周期内设备实体存在 on 状态历史（recorder 已记录）。
- 若总使用时长为 0（设备一直 off），无法分配（按 0 处理，日志有 warning）。

**Q3：今日用气量传感器显示的是昨天的值？**
- 这是设计行为：燃气公司 API 尚未返回今日数据时，自动回退显示**最近一条**日记录，避免显示「未知」。

**Q4：手动刷新按钮点击后卡住？**
- 按钮会串行执行 API 拉取 → 分配 → 实体刷新，通常数秒内完成。若长时间无响应，查看日志确认 API 是否超时（单接口超时 15 秒）。

**Q5：如何查看原始数据？**
- 传感器属性或直接查看 `.storage/xian_gas/gas_usage_{卡号}.json` 文件。

  <img width="852" height="912" alt="1" src="https://github.com/user-attachments/assets/0c5d3697-fb7d-4180-a928-5b84be3e2caf" />

