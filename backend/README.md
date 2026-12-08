# Backend

FastAPI backend for the Skill Agent Loop MVP.

## Run

From the repository root, prefer:

```bash
scripts/dev_up.sh
```

Windows 可运行 `scripts/dev_up.ps1`。开发环境默认使用 `9527`，安装版默认使用
`9826`。首选端口被占用时，启动器会在各自的端口范围内顺序选择可用端口。
可通过开发启动输出或 `scripts/dev_status.ps1`（macOS/Linux 上用 `scripts/dev_status.sh`）
查看实际端口。使用安装版的 MCP 时，以左下角个人菜单「MCP 接入」显示的地址为准（beta.11、beta.12 位于「店铺采集 → MCP 接入」）。

For backend-only debugging:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
.venv/bin/uvicorn single_port_app:app --host 127.0.0.1 --port 9527
```

Swagger UI opens at `http://localhost:9527/docs` with the default development port.

The current production schema migration path supports SQLite only. Non-SQLite
database URLs are not a supported deployment configuration.

`CORS_ORIGINS` controls the allowed frontend origins. The root `scripts/dev_up.sh`
sets the local single-port origin by default and can add a public tunnel origin with
`PUBLIC_APP_ORIGIN`.

## 店铺采集

「店铺采集」页内切换平台。天猫可采集。抖音可绑定店铺并归档订单和售后报表。
拼多多可在商家后台下载报表并归档原文件。京东的报表能力由平台目录展示。
在「店铺采集 → 拼多多」点击「店铺绑定」，在商家后台登录。StaffDeck 使用店铺信息页的店铺名称和开店时间
核验店铺。选中已绑定的店铺后，点击「进入店铺」可复用当前采集器会话。

拼多多支持商品经营报表、订单对账报表、推广报表、退款售后报表和货款明细。选择一份报表及日期后，
点击「打开导出窗口」。在拼多多页面核对店铺及日期，生成并下载相应报表。StaffDeck 校验并保存原文件，
可以从采集记录再次下载。货款明细以资金发生时间为准，售后报表以售后申请时间为准。

`app/shop_sync/catalog.py` 保存平台能力和报表目录。后台连接、绑定和采集记录接口接收 `platform`
查询参数，省略时沿用 `tmall`。旧店铺、绑定和任务会自动归属天猫，现有 `profile_id`、归档文件路径
和快计师设置保持原有引用。店铺名称、平台店铺编号和绑定队列按租户及平台独立校验。
启用新平台前，先接通各自的会话管理、采集器和字段映射，验证下载归档流程后再开放采集能力。

### 抖店

在「店铺采集 → 抖音」点击「扫码绑定」或「新增店铺」。在抖店窗口右上角切换扫码，完成后由采集器读取
抖店店铺编号并保留该店铺的独立 Electron 会话。同一店铺换子账号扫码时沿用原有绑定。

选定店铺、订单或售后报表及日期，点击「打开抖店导出」。采集窗口标题会显示这次任务的日期，
请在抖店页面按同一范围筛选并下载。订单报表在「订单管理 → 导出查询订单 → 导出记录」中下载。
抖店需要手机或邮箱验证时，请在抖店窗口完成。加密报表按原文件归档，解压密码由抖店发送。
抖店报表可以从采集记录下载。关闭采集窗口后可在原记录补跑。日期和筛选结果由操作人在抖店页面核对。

### 天猫

采集器与 StaffDeck API 在同一台可显示窗口的电脑上运行，并读写同一个 SQLite 数据库和应用数据目录。
首次启动从 `shop-sync-electron/tmall.example.json` 复制一份本地配置。配置包含已核对的千牛工作台
入口和退款日期选择控件。按目标店铺的权限与页面调整订单日期、导出方式和报表字段。店铺名称定位应
唯一。采集器从已登录的千牛工作台识别店铺和登录账号，优先用平台店铺编号检测重复绑定。

在仓库根目录运行以下命令，已有 Electron 二进制时可跳过 npm 安装，并用 `--electron` 指定完整路径。
CSV 可直接导入，安装 Python 可选依赖后也支持 XLSX、XLS。ZIP 中须只有一份可导入报表。

```powershell
npm --prefix shop-sync-electron install
.\backend\.venv\Scripts\python.exe -m pip install -r shop-sync-electron/requirements.txt
Set-Location backend
.\.venv\Scripts\python.exe -m app.shop_sync.worker --config ../shop-sync-electron/tmall.local.json
```

在 StaffDeck 管理界面进入「店铺采集」，选择「扫码绑定」或「新增店铺」，在打开的千牛窗口扫码。
绑定进度会随任务更新。成功后可在选择器切换店铺，并看到当前绑定的登录账号。
同一台采集机上的各家店铺各用一个浏览器配置目录，手动同步、下载两类报表
和补跑沿用对应店铺的已登录会话。登录失效或某类报表要求额外验证时，使用「重新登录并补跑」。
补跑保留原任务和已入库报表。退出采集器后，千牛可能要求重新登录。
千牛登录页显示密码登录时，可点击登录框的二维码图标切换到扫码。

在「报表类型」里选择「生意参谋商品排行」「内容报表」或「货品全站推广（全站费比模式）」。
商品排行通过生意参谋「商品 → 商品排行 → 下载」导出。跨日报表在采集窗口手动选择日期并下载。
万相台的两类报表按日期生成，再从「下载任务管理」取得同名文件。生成超时时可补跑原任务。
采集器会复用该店铺的 Electron 配置。首次进入平台时可能需要在窗口内登录。
StaffDeck 将收到的文件原样归档到当前采集记录，报表仍可在记录中重新下载。

采集「快计师订单报表」时，Windows 采集桌面需保持解锁，并在千牛客户端登录所选店铺、安装并授权快计师。
StaffDeck 会恢复最小化的千牛窗口，从千牛应用中心自动打开「快计师财务」，复用店铺会话，
按北京时间的付款时间筛选主订单。采集时千牛窗口会短暂切到前台。在「天猫店铺 → 设置」保存快计师
已设置的导出密码后，采集器会在快计师的二次验证窗口自动填写。密码按店铺加密保存，由同一 Windows 用户
运行的 StaffDeck 后端与采集器使用。清除设置后，可在快计师窗口手动验证。生成的原始 Excel 会归档到采集记录，从「操作」列下载。

配置支持直接下载与先生成报表再下载。日期能输入时使用 `YYYY-MM-DD`，设置 `timeSuffix` 可附上
当天的起止时刻。订单配置通过 `dateLabel` 选择「创建时间」筛选，并设置结束日的 `23:59:59`。
订单和退款都通过 `datePicker` 选择只读日期框中的日期，并核对页面显示的范围。
`beforeDates` 可打开筛选框，`ready` 定位筛选完成的页面元素。

订单配置通过 `exportType` 选择「宝贝销售明细报表」，按子订单编号入库。千牛提示该报表不包含未付款即关闭的订单。通过 `exportFields` 指定所需业务字段。
订单报表列表先等待历史记录或 `emptyText` 指定的空列表提示。`reloadWhileWaiting` 会在手动任务等待报表生成时刷新列表。
退款配置中的 `downloadHosts` 指定已核对的附件域名，仅在等待该项报表下载时允许访问。
退款报表列表配置 `dateRange` 后，采集器会核对报表显示的起止时间，再下载或补跑该报表。
生成式导出可配置 `submitted` 确认导出已提交。配置 `generated.autoOpen` 时，采集器等待千牛
自动打开报表列表。报表行可按唯一属性或申请时间定位。建议设置下载中心的 `ready`，让采集器
在列表加载完成后记录已有报表。若千牛列名与默认映射
不同，可在 `columns.orders` 或 `columns.refunds` 里用 `id`、`order_id`、`status`、
`amount` 等字段映射到实际表头。退款文件须含退款单号及关联子订单号，订单文件须含子订单号。

运行 `python -m pytest tests/test_shop_sync.py` 验证 API、入库和补跑。在测试进程设置
`STAFFDECK_TEST_ELECTRON` 为 Electron 可执行文件的绝对路径，可同时运行真实 Electron 的
模拟店铺集成测试。测试不会登录或向真实天猫发送请求。

### 让 WorkBuddy 等本机应用调用店铺采集

用管理员账号从左下角个人菜单打开「MCP 接入」，给每家店选择「仅查询」或「查询和采集」。创建时复制连接令牌。绑定新店后，在原连接器点「编辑授权」添加店铺，继续使用原令牌。撤销连接器后，该令牌立即失效。

打开「连接 WorkBuddy 或其他本机客户端」可复制当前实例的 MCP 地址和 WorkBuddy 配置。WorkBuddy 配置中的 Python、脚本和服务地址来自当前运行的 StaffDeck。将其中的令牌文件路径改成实际路径，再在 WorkBuddy 保存配置。调用成功后，重新打开设置可查看连接器的最近调用时间。

新版桌面端生成的配置使用 `--discovery-file` 定位当前端口。已配置固定端口的 WorkBuddy 用户可复制一次新版配置，继续使用原令牌文件。之后重启桌面端或端口变化时，可继续使用同一份配置。固定 URL 模式仍可用于源码联调。

支持本机 Streamable HTTP 的客户端可使用页面显示的地址，并设置请求头 `Authorization: Bearer <连接令牌>`。WorkBuddy 等本地客户端也可通过以下 STDIO 配置连接。将 Python、脚本和 MCP 地址换成当前机器的值，并在启动 MCP 子进程时注入 `STAFFDECK_MCP_TOKEN`。

```json
{
  "mcpServers": {
    "staffdeck": {
      "type": "stdio",
      "command": "C:/path/to/python.exe",
      "args": ["C:/path/to/mcp_stdio.py", "--url", "http://127.0.0.1:18726/api/enterprise/shop-sync/mcp"],
      "env": { "STAFFDECK_MCP_TOKEN": "${STAFFDECK_MCP_TOKEN}" }
    }
  }
}
```

源码运行时，桥接脚本位于 `backend/app/shop_sync/mcp_stdio.py`。Windows 安装版提供 `runtime/python.exe` 和 `_internal/shop-sync-mcp/mcp_stdio.py`。macOS 安装版在应用的 `Contents/Resources` 内提供 `runtime/bin/python3` 和 `shop-sync-mcp/mcp_stdio.py`。以上地址中的端口以 StaffDeck 界面为准。

WorkBuddy 桌面版从「专家·技能·连接器 → 连接器 → 自定义连接器 → 添加 MCP」编辑本机配置。如果 WorkBuddy 没有继承令牌环境变量，可以在当前用户自己的本机目录保存一个只包含令牌的文本文件，并在 `args` 末尾加上 `"--token-file", "令牌文件的绝对路径"`，省略 `env`。

| 工具 | 操作 |
| --- | --- |
| `staffdeck_list_shops` | 查询已授权店铺及可采集报表。 |
| `staffdeck_start_collection` | 传入店铺 ID 和北京时间日期。单份使用 `report_kind`，同店多份使用 `report_kinds`。 |
| `staffdeck_get_progress` | 传入任务编号，查询状态以及需要在 StaffDeck 完成的操作。 |
| `staffdeck_list_runs` | 支持按店铺、平台、报表、状态和报表日期筛选。用 `next_offset` 继续翻页。 |
| `staffdeck_retry_collection` | 经用户请求补跑原任务。等待登录时须先在 StaffDeck 完成登录，需要该店铺的采集权限。 |
| `staffdeck_get_result` | 传入任务编号查看结果，或传入店铺 ID 查看近期归档。原文件从 StaffDeck 采集记录下载。 |

客户端查询范围为当前连接器获准访问的店铺。查询结果为空时，可在 StaffDeck 查看店铺绑定及连接器授权。遇到登录验证、导出密码或需要手动导出的报表时，在 StaffDeck 继续操作。

例如，使用 `report_kinds: ["orders", "refunds"]` 可按顺序提交同一抖店、同一日期范围的订单和售后。多个报表共用一个任务编号。通过进度和结果工具查看每份报表的状态和归档。遇到验证时先在 StaffDeck 完成登录，继续后会跳过已归档的文件。个别报表失败时，已成功的文件仍可在采集记录中下载。

## General Skill Code Runtime

通用技能生成的 Python/Bash runner 不直接依赖系统 Python。运行时按以下顺序选择环境：

1. `GENERAL_SKILL_RUNTIME_PYTHON` 指定的 Python；
2. `GENERAL_SKILL_RUNTIME_VENV` 指定虚拟环境中的 Python；
3. `backend/.venv/bin/python`；
4. 自动创建 `backend/.runtime_venv`。

`GENERAL_SKILL_RUNTIME_PACKAGES` 默认安装/校验 `requests,httpx`，用于通用 API
访问。需要文档解析或数据处理时可以扩展为：

```bash
GENERAL_SKILL_RUNTIME_PACKAGES="requests,httpx,beautifulsoup4,lxml,pypdf,python-docx,pandas,numpy,python-dateutil"
```

如果部署环境禁止自动安装依赖，设置：

```bash
GENERAL_SKILL_RUNTIME_AUTO_INSTALL="false"
GENERAL_SKILL_RUNTIME_PYTHON="/path/to/prepared/venv/bin/python"
```

## Demo Seed

Startup seeds:

- `tenant_demo`
- refund skill `after_sales_refund`
- exchange skill `after_sales_exchange`
- mock HTTP tool `order.query`

Set `DEMO_MODEL_API_KEY` before first startup if you want a default model config to be created automatically.
