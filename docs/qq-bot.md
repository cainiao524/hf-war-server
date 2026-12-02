# 在 QQ 群里问 HellForge 战况

接入方式：**QQ群 @机器人 → AstrBot 的模型 → 本地 MCP 脚本 → HellForge 战争服务器**。战争服务器不用登录 QQ。已经有 AstrBot QQ 机器人的，从第 2 步开始。

1. **让机器人能在目标群回复。** AstrBot 的「机器人 → 创建机器人」可选 [QQ 官方机器人](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.0/docs/zh/platform/qqofficial.md)。根据账号支持情况选 [WebSocket](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.0/docs/zh/platform/qqofficial/websockets.md) 或 [Webhook](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.0/docs/zh/platform/qqofficial/webhook.md)；Webhook 回调填 AstrBot 给的地址。已有 NapCat 等 OneBot v11 机器人时，沿用 [OneBot v11 反向 WebSocket 适配器](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.0/docs/zh/platform/aiocqhttp.md)。先在允许的测试群 `@机器人 你好`，确认 QQ 消息能往返。
2. **准备战争服务和凭据。** 部署本分支的战争服务，在服务端配置独立的随机 `HF_WAR_AI_READ_TOKEN`（至少 16 字符）并重启。把仓库里的 [tools/mcp_server.py](../tools/mcp_server.py) 放到运行 AstrBot 的环境，Python 3.10+ 即可，无须安装 pip 包。Docker 安装请放进已挂载的目录，并在 AstrBot 中填写**容器内路径**；若战争服务在别的主机/容器，填它可访问的 HTTPS 地址，不能用 AstrBot 容器的 `localhost`。
3. **导入 MCP 配置。** AstrBot v4.30.0 的 `插件 → MCP → + → 高级设置 → 导入 JSON` 可以导入 [QQ群配置模板](../examples/astrbot-qq-group.mcp.json)。按实际情况替换 `args` 里的脚本路径（Windows 可写 `C:/hf-war-server/tools/mcp_server.py`）、`HF_WAR_URL` 和 `HF_WAR_AI_TOKEN`；最后一项填**服务端只读令牌的原始值**。选择 **stdio**，点「测试连接」再保存，应该看到 **5 个工具**。
4. **让 QQ 群使用这些工具。** 使用支持工具调用的模型和 AstrBot 内置 Agent。在群聊使用的「人格设定 → 人格能力」中选择 `hellforge_war` 的这 5 个工具。可以在群里试：`@机器人 查 Calypso（#97）的归属和当前效果，把效果 ID 翻成名字。` 或 `@机器人 现在有哪些已发布的战争指令？` 数据来自配置的 HellForge 战局；底图更新时间可用 `get_overview` 查询。

| 群聊能问什么 | 工具 |
|---|---|
| 底图是什么、上次何时刷新、多少颗星球 | `get_overview` |
| 按中英文名或编号找星球，查询归属、效果、战役和防守 | `search_planets`、`get_planet` |
| 某个效果叫什么，有哪些已核实的配对 | `search_effects` |
| 玩家当前可见的指令和新闻 | `get_orders` |

**管理员令牌能给 AI 用吗？** 通用 REST 接口支持 `X-Admin-Token`，通用 MCP 脚本也可配置 `HF_WAR_ADMIN_TOKEN`，加 `--allow-write` 后可以预览和提交。公开群的 `--qq-group` 只接受服务端认定为 `read` 的 `X-AI-Token`，既不接受编辑令牌，也不读取管理员令牌。它不向群模型提供完整配置、自创星球备注、编辑工具或未发布指令。若要自己管理战局，请另用受控的个人 MCP 客户端；同一个群共享的 MCP 令牌不能识别具体 QQ 发言者。

**没有 AstrBot？** 现有 NoneBot、Koishi 或自写机器人也可以直接调用 [REST 接口](ai-api.md#3-用-http--openapi-接入)。例如用 `X-AI-Token` 发送 `POST /admin/api/ai/tools/get_planet`，JSON 为 `{"index":97}`，把 `planet.zh`、`planet.owner`、`planet.effects` 格式化成群回复。查询玩家可见指令用 `get_orders` 的 `{"publicOnly":true}`。这些 REST 响应不会替机器人发送 QQ 消息。

故障定位：群里完全没回复，先查 QQ 适配器、后台群事件权限和 @ 触发；「测试连接」失败，检查脚本路径、只读令牌和战争服务版本；能连上却只闲聊，检查群聊人格和模型是否启用了工具调用。更多操作见 [AstrBot MCP 文档](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.0/docs/zh/use/mcp.md)。
