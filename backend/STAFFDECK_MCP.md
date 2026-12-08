# StaffDeck 店铺采集 MCP 接入说明

StaffDeck 运行在本机。WorkBuddy 等客户端可以查询已授权的店铺、提交报表采集、查看进度和获取归档清单。原始文件在 StaffDeck 的「店铺采集 → 采集记录 → 操作」下载。店铺登录会话、导出密码和验证码由 StaffDeck 处理。

## 选择对应版本

| 版本 | 接入方式 | 支持能力 |
| --- | --- | --- |
| 已发布的 `v0.1.9-beta.11` | 使用当前 StaffDeck 的本机地址和固定端口 | 按店铺授权。每次提交一份报表。提供店铺查询、发起采集、进度查询、归档查询四个工具 |
| 开发版，尚未打包发布 | 可复制带 `--discovery-file` 的 WorkBuddy 配置 | 编辑现有授权、按店铺分别设置采集权限、自动发现端口、同店多报表串行采集、筛选记录和补跑 |

从 StaffDeck 左上角的产品入口核对当前运行的版本。beta.13 起从左下角个人菜单打开「MCP 接入」配置该实例的连接器。beta.11、beta.12 的入口位于「店铺采集 → MCP 接入」。[beta.13 安装包与发布说明](https://github.com/Roker-yuan/roc_staff_downloads/releases/tag/v0.1.9-beta.13)

## 1. 在 StaffDeck 授权店铺

1. 在同一台电脑启动 StaffDeck 桌面端，以管理员身份打开「店铺采集」，确认目标店铺已绑定。
2. 打开左下角个人菜单，点「MCP 接入」，创建一个连接器并选择获准访问的店铺。如果只需要查询和查看归档，请选择只读权限。新版管理页可按名称、应用、平台、状态和店铺查找连接器。
3. 保存后复制连接令牌。令牌只显示一次，可把它单独保存到本机文本文件，例如 `workbuddy.token`。文件里只放令牌一行。用 `--token-file` 指向这个文件，方便更新令牌并避免把它写进配置或聊天。
4. 在 beta.11 复制「本机 MCP 地址」。在新版管理页打开该连接器的「连接配置」，填写本机令牌文件路径后复制 WorkBuddy 配置。配置包含文件路径，令牌本身由客户端读取本机文件。

连接器只会返回获准访问的店铺。新店绑定后，开发版可在原连接器点「编辑授权」，添加店铺后继续使用原令牌。beta.11 需要创建包含目标店铺的新连接器并使用新令牌。beta.11 的采集开关对该连接器下的全部已选店铺生效，如果原店可采集而新店只读，分别给两组店铺创建连接器。

## 2. 配置 WorkBuddy

在 WorkBuddy 桌面版打开「专家·技能·连接器 → 连接器 → 自定义连接器 → 添加 MCP」。把 StaffDeck 配置加入现有的 `mcpServers`，保存后按 WorkBuddy 提示信任并启用该本机连接器。保留已有的其他连接器配置。[WorkBuddy 连接器文档](https://open.workbuddy.cn/docs/connector)

### beta.11 固定端口示例

以下以 Windows 为例。用实际安装路径、本机 MCP 地址和令牌文件路径替换示例中的值。`5173` 是已发布的 beta.11 安装版的起始端口。新版安装入口默认从 `9826` 开始，开发环境默认从 `9527` 开始，冲突时可自动切换。固定地址配置请以当前 StaffDeck 界面显示的端口为准。

```json
{
  "mcpServers": {
    "staffdeck-shop-sync": {
      "type": "stdio",
      "command": "C:/StaffDeck/runtime/python.exe",
      "args": [
        "C:/StaffDeck/_internal/shop-sync-mcp/mcp_stdio.py",
        "--url",
        "http://127.0.0.1:5173/api/enterprise/shop-sync/mcp",
        "--token-file",
        "C:/Users/YourName/AppData/Local/StaffDeckMcp/workbuddy.token"
      ]
    }
  }
}
```

| 系统 | 附带的 Python | 桥接脚本 |
| --- | --- | --- |
| Windows | 安装目录下的 `runtime/python.exe` | 安装目录下的 `_internal/shop-sync-mcp/mcp_stdio.py` |
| macOS | `StaffDeck.app/Contents/Resources/runtime/bin/python3` | `StaffDeck.app/Contents/Resources/shop-sync-mcp/mcp_stdio.py` |

### 开发版自动发现端口

使用 StaffDeck 生成的配置，将 `--token-file` 后的占位路径替换成令牌文件的实际位置。配置包含 `--discovery-file`，该参数后的文件由运行中的 StaffDeck 管理。已经使用固定端口的客户端只需切换一次配置，之后桌面端重启或端口变化时可继续使用这份配置。旧令牌仍需属于同一个 StaffDeck 实例。

## 3. 验证是否接通

1. 在 WorkBuddy 的 MCP 服务管理中确认 `staffdeck-shop-sync` 已启用。beta.11 提供四个工具，开发版提供六个。
2. 在 WorkBuddy 发起一次只读查询，例如「用 StaffDeck 查询我有权限访问的抖店，并查看最近一份已归档报表。只查已有记录。」
3. 确认返回的是已授权店铺和归档摘要。新版管理页的「连接诊断」可核验令牌是否属于当前实例。回到列表点「刷新」，检查「最近成功调用」是否出现。仅核验令牌不会计为客户端成功调用。
4. 需要验证采集时，选择已开通采集权限的店铺，例如「给这家抖店采集昨天的售后报表，完成后告诉我任务编号和归档状态」。在 StaffDeck 的采集记录核对结果。

## 4. 工具和参数

| 工具 | 主要参数 | 版本 |
| --- | --- | --- |
| `staffdeck_list_shops` | `platform` 可选。开发版还支持 `name` 店名关键词 | beta.11、开发版 |
| `staffdeck_start_collection` | `shop_id`、`start_date`、`end_date`、`report_kind`。开发版可用 `report_kinds` 替代 `report_kind` | beta.11、开发版 |
| `staffdeck_get_progress` | `run_id`。返回状态和需要人工处理时的提示 | beta.11、开发版 |
| `staffdeck_get_result` | `run_id` 或 `shop_id`，两者任选其一。按店查历史时可用 `limit` | beta.11、开发版 |
| `staffdeck_list_runs` | 可按 `shop_id`、`platform`、`report_kind`、`status`、报表日期筛选。使用 `next_offset` 继续翻页 | 开发版 |
| `staffdeck_retry_collection` | `run_id`。需要该店铺的采集权限 | 开发版 |

平台代码为 `tmall`、`douyin`、`jd` 和 `pinduoduo`。先调用 `staffdeck_list_shops` 获取真实的 `shop_id` 和该店支持的报表代码。日期按北京时间填写，格式为 `YYYY-MM-DD`，起止日均包含。

**beta.11 单份示例。** 调用 `staffdeck_start_collection` 采集一份抖店售后。

```json
{
  "shop_id": "替换为已授权店铺的ID",
  "report_kind": "refunds",
  "start_date": "2026-12-07",
  "end_date": "2026-12-07"
}
```

**开发版多份示例。** 用同一个日期范围依次采集订单和售后，两份报表共用一个任务编号。批次可提交 2 至 10 种不同报表。

```json
{
  "shop_id": "替换为已授权店铺的ID",
  "report_kinds": ["orders", "refunds"],
  "start_date": "2026-12-07",
  "end_date": "2026-12-07"
}
```

提交后取得 `run_id`，用它查询进度或结果。批次结果里的 `report_results` 会列出每份报表的处理状态，`archive_count` 和 `archive_records` 对应已归档的文件。个别报表失败时，已归档的文件仍可下载。补跑会跳过已归档的报表。

### 其他本机 MCP 客户端

支持本机 Streamable HTTP 的客户端可直接使用 StaffDeck 界面显示的地址，路径为 `/api/enterprise/shop-sync/mcp`。使用 MCP 连接令牌，发送以下请求头。完成 `initialize` 和 `notifications/initialized` 后，可调用 `tools/list` 和 `tools/call`。客户端应使用握手返回的协议版本。

```http
Authorization: Bearer <MCP连接令牌>
Content-Type: application/json
Accept: application/json, text/event-stream
```

本机访问条件和工具定义可查阅[已发布版接口源码](https://github.com/Roker-yuan/roc_mall_staff/blob/v0.1.9-beta.11/backend/app/api/shop_mcp.py)。云端应用无法直接访问你电脑的回环地址，当前接入说明适用于与 StaffDeck 同机运行的客户端。

## 5. 常见问题

| 现象 | 怎么处理 |
| --- | --- |
| WorkBuddy 查不到刚绑定的店铺 | 在 StaffDeck 核对绑定状态，再检查当前连接器是否授权了这家店。核对 WorkBuddy 是否仍指向旧联调地址 |
| 连接失败，或返回 HTTP 404 | 启动桌面端并核对版本。beta.11 重新复制当前本机地址。使用自动发现配置时，重新复制当前安装生成的配置并核对令牌文件路径 |
| 返回 HTTP 401 | 检查令牌文件内容、连接器是否已撤销，以及令牌是否由当前 StaffDeck 实例签发 |
| 能查店铺，但提交采集被拒绝 | 核对连接器对该店铺的采集权限。店铺已有采集任务时，先查原任务的进度 |
| `waiting_login`、`waiting_export_password` 或 `waiting_platform_download` | 回到 StaffDeck 完成登录、平台验证、密码输入或手动导出，再查看原任务 |
| 任务失败，但显示有归档文件 | 到「采集记录 → 操作」下载已归档部分，并在 StaffDeck 查看失败原因。开发版可按任务编号补跑 |
