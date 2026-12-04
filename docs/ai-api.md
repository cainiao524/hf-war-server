# 让 AI 查询或管理 HellForge 战局

AI 可以直接问「卡吕普索现在属于谁、有哪些效果」，也可以按「先给我看变化」预览一次编辑。服务提供 REST / OpenAPI，以及一个供支持 MCP stdio 的客户端启动的 Python 适配器。服务器不需要模型 API Key，不调用模型，不用安装 pip 包。游戏仍使用原有的 `/v1/snapshot`。

## 1. 配置权限

服务器启动时读取环境变量（systemd 安装使用 `/etc/hf-war-server/admin.env`；Compose 使用项目的 `admin.env`）。每把令牌用不同的随机值，至少 16 个字符；修改后重启服务。也可只配置对应的 `变量名_SHA256`，客户端仍发送原始令牌。

| 服务器变量 | HTTP 头 | 权限 |
|---|---|---|
| `HF_WAR_AI_READ_TOKEN` | `X-AI-Token` | 8 个查询工具，含战局配置。不能预览、保存或调用网页后台接口。 |
| `HF_WAR_AI_WRITE_TOKEN` | `X-AI-Token` | 8 个查询工具，加预览和提交。只能调用 AI 路由。 |
| `HF_WAR_ADMIN_TOKEN` | `X-Admin-Token` | 兼容原有管理员凭据，能使用全部工具和原有后台。给 AI 时优先选上面的专用令牌。 |

网页后台可以关闭，AI 专用令牌仍能独立工作。没有任何有效凭据时 AI 路由返回 404。请求沿用同源检查、登录失败限制和全局速率限制。令牌只放在客户端凭据或环境中，不放进聊天文字、URL 或 `config.json`。公网用 HTTPS。

## 2. 用 MCP 接入

在运行 AI 客户端的电脑上放好 `tools/mcp_server.py`，这个脚本可以单独使用。给该进程设置 `HF_WAR_URL`（升级后的战争服务地址，例如本机 `http://127.0.0.1:5093`）和 `HF_WAR_AI_TOKEN`（对应的只读或编辑令牌）。然后让 MCP 客户端启动：

```text
python /absolute/path/to/tools/mcp_server.py
```

默认只提供查询。要管理战局，换用编辑令牌，并给启动命令加 `--allow-write`；即使加了开关，服务端也会拒绝只读令牌写入。按常见 `mcpServers` 配置格式，Windows 的命令示例如下，`HF_WAR_AI_TOKEN` 由父进程环境或客户端的凭据设置传入：

```json
{
  "mcpServers": {
    "hellforge-war": {
      "command": "python",
      "args": ["C:/hf-war-server/tools/mcp_server.py"],
      "env": {"HF_WAR_URL": "http://127.0.0.1:5093"}
    }
  }
}
```

首次尝试可让 AI 执行：「查一下卡吕普索（Calypso）的编号、当前归属和效果。」要试改动，可说：「只预览给卡吕普索添加 `1430` 和 `1431` 后的变化，保留其余效果。把警告列给我。」只支持远程 HTTP MCP 的客户端不能直接使用这个 stdio 脚本；可改用下方 HTTP 接口或 OpenAPI。

在 QQ 群里用 AstrBot 时，使用 `--qq-group` 和独立只读令牌；只提供 5 个玩家查询工具。步骤和可导入的配置见 [QQ 机器人接入](qq-bot.md)。在自己的通用 MCP 客户端中，若确实需要沿用管理令牌，设置 `HF_WAR_ADMIN_TOKEN`，不设置 `HF_WAR_AI_TOKEN`（同时设置时后者优先），需要写入再加 `--allow-write`。

## 3. 用 HTTP / OpenAPI 接入

星球、词条、地形和城市分区的搜索支持可用的简中、繁中和英文名称。返回的 `names` 字段按 `zh-CN`、`zh-TW`、`en` 提供已匹配的名称，`gameTitle` 单独记录词条的游戏标题。原有名称字段依然可以查询；`get_overview` 返回游戏术语和对应构建。

所有下面的请求都带第 1 节的一个认证头。模型只需要工具描述和参数；由客户端负责发送 HTTP。

| 请求 | 用途 |
|---|---|
| `GET /admin/api/ai/openapi.json` | OpenAPI 3.1 接口说明，按当前令牌权限列出操作。 |
| `GET /admin/api/ai/tools` | 发现工具，取得工具名、描述、权限和 JSON Schema。 |
| `POST /admin/api/ai/tools/{name}` | 调用工具，请求体直接是参数 JSON；无参数传 `{}`。 |

OpenAPI 的 `servers[0].url` 是 `/`，相对于所在服务器。若导入器不能带认证头下载描述，或要求绝对 URL，可在 PowerShell 中生成可导入的文件。令牌不会写进文件：

```powershell
$base = $env:HF_WAR_URL.TrimEnd('/')
$headers = @{ 'X-AI-Token' = $env:HF_WAR_AI_TOKEN }
$schema = Invoke-RestMethod "$base/admin/api/ai/openapi.json" -Headers $headers
$schema.servers[0].url = $base
$schema | ConvertTo-Json -Depth 100 | Set-Content -Encoding utf8 ./hf-war-openapi.json
```

在导入器中把认证方式选为 **API Key / 自定义 Header：`X-AI-Token`**。查询工具是 `get_overview`、`search_planets`、`get_planet`、`search_effects`、`search_terrains`、`search_regions`、`get_orders`、`get_config`。搜索支持 `query`、`offset`、`limit`（默认 20，最多 100），返回 `total` 和 `nextOffset`。数字 / `#编号` 精确匹配编号，其余按名称或类别搜索。

以下是在 PowerShell 里从查询走到预览的完整示例。用编辑令牌；示例读取星球的实际 `revision`，保留已有归属、战役和其他效果：

```powershell
$base = $env:HF_WAR_URL.TrimEnd('/')
$headers = @{ 'X-AI-Token' = $env:HF_WAR_AI_TOKEN }
function Invoke-WarTool([string]$Name, [hashtable]$Arguments) {
    $json = $Arguments | ConvertTo-Json -Depth 30 -Compress
    Invoke-RestMethod -Method Post -Uri "$base/admin/api/ai/tools/$Name" -Headers $headers `
        -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($json))
}
$planet = Invoke-WarTool 'get_planet' @{ index = 97 }
$wanted = @(1430, 1431 | Where-Object { $_ -notin $planet.planet.effects })
$plan = Invoke-WarTool 'preview_changes' @{
    expectedRevision = $planet.revision
    changes = @(@{ action = 'update_planet'; arguments = @{ index = 97; addEffects = $wanted } })
}
$plan | Select-Object planId, changes, warnings, validation | ConvertTo-Json -Depth 30
```

预览不会保存配置、创建配置备份或发布变更。要实际保存这份预览，再运行：

```powershell
Invoke-WarTool 'commit_changes' @{ planId = $plan.planId }
```

## 4. 编辑语义与失败处理

- `preview_changes` 接收 1–32 项有序 `changes`。支持 `update_planet`（归属、效果、战役）、`reset_planet`、`settings`、`custom_planet`（含坐标/地形）、`delete_custom_planet`、`planet_regions`、`orders`（指令/新闻）。可以先建一颗星，再对它设置效果；任一项无效，整批不会发布。参数结构以工具发现返回的 schema 为准。
- `update_planet` 省略字段表示保留原配置。`owner:null` 恢复底图归属，`campaign:null` 清除战役设置。`addEffects` 逐项追加，允许重复；`removeEffects` 移除指定 ID 的所有副本；同时传入时先移除后追加。`effects` 是完整替换列表，不能与前两者混用。服务端自动配对仍由全局设置控制。
- `custom_planet` 替换指定星的自定义条目，`planet_regions` 替换该星的分区列表，`orders.assignments` / `orders.news` 各自替换整个列表。想保留其他条目，先 `get_config`。尚未配置的键和未提供的列表保持原意。
- 预览返回配置差异（星球行带 `match.index`）、每项结果、警告及快照校验。未登记效果、缺配对、超过 32 条沿用服务器的警告策略。服务器校验通过并不证明该组合能在游戏内正常开局。
- `planId` 在当前进程单次生成，有效期 10 分钟，重启失效。在有效期内重复提交相同 `planId` 不会重复写入；返回第一次的结果并标记 `replayed:true`。正式保存走原有备份和热加载流程。
- 请求参数错误返回 400；令牌错误返回 401，只读令牌尝试写入返回 403；未知预览返回 404；版本不符返回 409，此时重新查状态和预览；过期预览可能返回 410 或清理后的 404。429 表示速率、登录或预览数量限制。不要用旧参数反复提交。

本地验证：`python -X utf8 -m unittest discover -s tests -p test_ai_api.py -v`。测试使用临时战局和测试令牌，不需要连接实际游戏或线上服务器。
