# 自建 HellForge 战争服务器（完整 315 条星球效果版）

给 HellForge 0.5.0-beta（游戏 build 25480438）用的自建 **War server**。所有玩家在启动器 04 GALACTIC WAR → HellForge war → War server 填**同一个地址**，就会拉到同一份战争快照：星球归属、星球效果、**全部 315 条官方效果定义**、主令和新闻。

部署目标：甲骨文东京 **funky**（140.245.88.249，Ubuntu 24.04，E2.1.Micro 1 OCPU / 1 GB），域名 **`war.dxgx.de`**（Cloudflare，**仅 DNS / 灰色云朵**）。funky 的 80/443 已被一个按 SNI 分流的反向代理占用，所以下面只给**追加**配置，**绝不覆盖**现有配置。

> 本目录不会登录甲骨文、Cloudflare，也不会替你改任何东西。下面的命令都由你自己在 funky 上执行。

---

## 0. 这一版改了什么

| 项目 | 旧版 | 现在 |
|---|---|---|
| 效果定义 | 25 条官方 + 151 条转换包（缺描述哈希，132 条因缺 values 被跳过） | **官方 `/api/WarSeason/GalacticWarEffects` 原样 315 条**，0 条缺 values |
| 底图 | 只有 2026-10-14 冻结战况 | `config.json` 的 `"base"`：`"official"`（默认，官方当前战况）或 `"frozen"` |
| 刷新 | 无 | `tools/refresh_official.py`（只读 GET，原子写入，服务器自动热加载） |
| 自创星球 | 不能加星、不能改地形和坐标 | `customPlanets`：新编号 + 地形模板（UVP、寂域源头、教程火星等隐藏行）、覆盖现有星的地形和坐标；星图支持拖动改坐标（第 7A 节；HF 下游戏是否接受**未经实测**） |
| 城市分区 | 只能复制整颗星的分区（copyRegionsFrom） | 面板「城市分区（编辑）」：从官方 211 个分区模板里挑、增删、排序、改规格 / 血量 / 状态（第 7B 节；游戏内效果**未经实测**） |
| 星球效果校验 | 未定义的 ID 只警告 | 任意整数 ID、重复、超过 32 条都可以写入快照；未登记、不出任务、缺配对、超过 32 条都只警告，不拦保存。`validate.py` 同样把这些当警告 |
| 配置 | `effects` | 另有 `removeEffects`、`clearEffects`、`customEffects`、`officialAssignments`、`officialNews`、`configFirst`、`autoPairEffects`、`gweScope`、`assignments`、`news` |
| 网页 | 无 | **`/admin` 网页自定义星球**（第 6 节）：搜索 273 颗星、改归属、增删效果、星图、预览快照、导入导出配置 |
| AI 接口 | 只能自行对接网页后台 JSON | [OpenAPI 和 MCP 接入](docs/ai-api.md)：按名称查战局、预览单项或批量修改、按版本提交；可给 AI 独立的只读或编辑令牌 |
| QQ 机器人 | 无接入示例 | [AstrBot QQ 群接入](docs/qq-bot.md)：群成员 @ 机器人查战局、星球、效果、已发布指令和新闻 |
| 战役 | 敌方化时只补一条 `race 1`、`count 1` 的解放战役 | **照 CPV 的每星战役设置**（第 7 节）：标准解放 / 城市分区 / 防守，敌人阵营、任务数、防守来源/时长/强度，分区开关；战役和防守编号写进 `data/state.json` 保持不变；配对效果默认不自动补，需手动点「补上缺失的配对」或打开 `autoPairEffects` |

为什么每次都发全部 315 条：根据 HellForge 源码注释（`PlanetModifiers.cs` 第 11 行），游戏大约 **每 15 分钟**才请求一次 GalacticWarEffects，Status 则是每分钟一次。这一点没有在游戏里实测过。所以中途加入的玩家必须从一开始就拿到全部定义。你观察到的「主机只改内存加效果 → 客机变种显示紫色问号并崩溃」也说明，客机是**按自己拉到的战况和定义去预加载变种资源**的。所以效果必须写进每个玩家都会拉的快照里，这正是本服务做的事。

---

## 1. 服务器契约（对照 HellForge 源码 @4526d16）

后端启动前和运行中**每分钟** `GET /v1/snapshot`，失败 30 秒后重试，只采用通过校验的快照（`HellForgeWar.Validate` + `LiveWar.Validate`）：

| 字段 | 规则 |
|---|---|
| `schema` | 整数 1 |
| `warId` / `warInfo.warId` / `status.warId` | 整数 801 |
| `sequence` | int64；本服务在配置、定义或官方底图变化时 +1 |
| `status.time` | int64 且 > 0；本服务按墙钟 1:1 推进，同一底图内不会倒退 |
| `warInfo.planetInfos` | 非空数组 |
| `status.planetStatus` / `status.campaigns` | 数组 |
| `galacticWarEffects` / `assignments` / `news` | 数组（主令、新闻 HellForge 最多取 16 条） |

`warInfo` 和 `status` 会原样交给游戏，所以整数必须仍是整数。本地测试已核实：除 `planetActiveEffects` 和 `time` 外，输出和官方原文逐字段一致，int/float 类型不变。

任务上报：`POST /v1/mission/start` → `{ticket}`，`/heartbeat` → 204，`/end` → `{impact:0, capped:false}`。不推进解放度。**没有鉴权**，只监听 127.0.0.1，由反向代理对外。

---

## 2. 目录

```
server.py                  服务（Python 3.10+ 标准库，无需 pip）
campaigns.py               每星战役（照 CPV war-proxy 的 normalize_targets / apply_defense / patch_planet_regions 移植）
customplanets.py           自创星球 / 覆盖地形与坐标（config customPlanets，第 7A 节）
tests/                     测试：python3 -m unittest discover -s tests -v（和 CPV 原函数逐项对比）
admin.py + admin/          网页后台（/admin，单页 HTML/JS/CSS，只用标准库）
ai_api.py                  AI 工具和 OpenAPI（/admin/api/ai，由后台统一鉴权）
tools/mcp_server.py        可选的本地 MCP stdio 客户端（不需要 pip）
data/planet-names.json     273 颗星中英文名（英文 / 星区 / 地貌来自 HellForge，中文是社区译名，未经游戏本地化核实）
data/game-names.json       Build 25480438 的简中、繁中、英文游戏名称及字符串哈希
docs/panel*.png            后台截图（深色、浅色、星图、手机、战役编辑）
validate.py                快照校验（含「所有星球效果 ID 都有定义」、--expect-gwe 315）
config.json                默认配置：官方底图 + 虫窝世界 / 腐蚀 / 毒瘴 / 寂域示例
config.examples/           calypso-open、calypso-lockdown、hive-world、caustic-noxious、void、frozen-base、custom-effect、custom-uvp（自创星球 + 264/265 挪出原点）
tools/refresh_official.py  拉官方 Status/WarInfo/GWE/主令/新闻（只读）写到 data/official/
tools/effects.py           查效果 ID：python3 tools/effects.py 腐蚀 / 1430 / --type 40 / --planets
tools/build_terrains.py    重建 data/terrains.json（438 行地形：165 条隐藏行 + 273 颗现有星）
data/terrains.json         地形模板目录（hash 来自 host-ops catalog_data.c build 25480438；名字来自 hd2-datamined 26088801）
data/official/             官方底图（随包附带 2026-12-01 10:01 UTC+8 的一份）+ 315 条定义
data/war-data.json         HellForge 冻结战况（frozen 底图）
data/galactic-war-effects.json   HellForge 自带 25 条（只在官方文件缺某 ID 时补位）
data/effects-catalog-zh.csv      中英文名、查询别名和译名来源
hf-war-server.service      systemd 服务（127.0.0.1:5093）
hf-war-refresh.service/.timer    可选：每 30 分钟刷新官方底图
Caddyfile                  仅供全新机器参考；funky 上请用第 4 节的「追加」片段
```

---

## 3. 本机试跑（Windows）

```bat
cd C:\hf-war-server
python server.py --bind 127.0.0.1 --port 5093
:: 另一个窗口
python validate.py --url http://127.0.0.1:5093/v1/snapshot --expect-gwe 315
```

HellForge：War server 填 `http://localhost:5093`（只有本机可用 http）。想换成当天的官方战况，先跑 `python tools\refresh_official.py`。

---

## 4. 部署到 funky（140.245.88.249）

### 4.1 DNS（Cloudflare）

dxgx.de 的 NS 在 Cloudflare。加一条记录：类型 **A**，名称 **`war`**，内容 **`140.245.88.249`**，代理状态 **仅 DNS（灰色云朵）**。证书由 funky 上的代理自己申请。核对：`nslookup war.dxgx.de 1.1.1.1` 应返回 140.245.88.249。

80/443 已从外部确认可达（NSG 已放行），不用再改安全列表或 iptables。**不要对外开放 5093。**

### 4.2 装服务（不碰现有代理）

```bash
# Windows 上：scp -r C:\hf-war-server ubuntu@140.245.88.249:/tmp/hf-war-server
sudo apt-get update && sudo apt-get install -y python3 python3-venv
sudo useradd --system --home /opt/hf-war-server --shell /usr/sbin/nologin hfwar || true
sudo mkdir -p /opt/hf-war-server /var/log/hf-war-server
sudo cp -a /tmp/hf-war-server/. /opt/hf-war-server/
sudo python3 -m venv /opt/hf-war-server/venv
sudo cp /opt/hf-war-server/hf-war-server.service /etc/systemd/system/
sudo chown -R hfwar:hfwar /opt/hf-war-server /var/log/hf-war-server
# 可选：开网页后台（第 6 节）。令牌只放在 root 可读的文件里，不进 config.json、不进 git
sudo install -d -m 700 /etc/hf-war-server
echo "HF_WAR_ADMIN_TOKEN=$(openssl rand -hex 24)" | sudo tee /etc/hf-war-server/admin.env >/dev/null
sudo chmod 600 /etc/hf-war-server/admin.env && sudo cat /etc/hf-war-server/admin.env   # 记下令牌
sudo systemctl daemon-reload && sudo systemctl enable --now hf-war-server
curl -s http://127.0.0.1:5093/health          # "ok":true, "effects":315, "base":"official"
sudo -u hfwar /opt/hf-war-server/venv/bin/python /opt/hf-war-server/validate.py --url http://127.0.0.1:5093/v1/snapshot --expect-gwe 315
```

内存：本地实测常驻约 25 MB，快照约 210 KB（开 gzip 后会小很多），1 GB 的机器够用。

可选：自动刷新官方底图（每 30 分钟）：
```bash
sudo cp /opt/hf-war-server/hf-war-refresh.service /opt/hf-war-server/hf-war-refresh.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hf-war-refresh.timer
```
不开定时器也行，底图就停在上次刷新的时间，时间轴照样往前走。

### 4.3 先看 80/443 是谁在用

```bash
sudo ss -ltnp | grep -E ':80 |:443 '; systemctl is-active caddy nginx xray sing-box 2>/dev/null
```

先备份再动：`sudo cp -a /etc/caddy /etc/caddy.bak.$(date +%F)` 或者 `sudo cp -a /etc/nginx /etc/nginx.bak.$(date +%F)`。

**A. 是 Caddy**：在现有 `/etc/caddy/Caddyfile` **末尾追加**（不要用本目录的 Caddyfile 覆盖）：
```
war.dxgx.de {
	encode gzip
	reverse_proxy 127.0.0.1:5093
}
```
```bash
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

**B. 是 nginx（http 模块直接监听 443）**：**新建**一个文件，不改原有站点：
```bash
sudo tee /etc/nginx/conf.d/hf-war.conf >/dev/null <<'NGX'
server {
    listen 80;
    server_name war.dxgx.de;
    location / { proxy_pass http://127.0.0.1:5093; proxy_set_header Host $host; proxy_set_header X-Forwarded-For $remote_addr; }
}
NGX
sudo nginx -t && sudo systemctl reload nginx
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d war.dxgx.de     # 只改这个 server 块，加 443 和证书
```

**C. 是 nginx `stream { ssl_preread on; map $ssl_preread_server_name ... }` 这种 SNI 分流**：在现有 `map` 里**加一行**，把 `war.dxgx.de` 转到一个本机 TLS 后端，例如 `war.dxgx.de 127.0.0.1:8443;`。再让本机 Caddy 只监听 8443（Caddy 全局选项 `{ https_port 8443  http_port 8080 }`，站点写 `war.dxgx.de:8443`）。证书问题：80 端口也被占着时，HTTP-01 验证要求 80 端口的 `/.well-known/acme-challenge/` 能转到 Caddy 的 8080。做不到的话，改用 Cloudflare DNS-01（需要带 cloudflare 插件的 Caddy 和一个 API Token，**Token 只放在 funky 上**）。

**D. 是 xray / sing-box（REALITY / fallback 分流）**：在它的 SNI 路由或 fallbacks 里**加一条** `war.dxgx.de` → 本机 TLS 后端（同 C）。具体字段因配置而异，把 `ss` 的输出和配置结构（**去掉 UUID、私钥、密码**）发来，我再给准确片段。

最后在 Windows 上检查：
```bat
curl -s https://war.dxgx.de/health
python validate.py --url https://war.dxgx.de/v1/snapshot --expect-gwe 315
```

### 4.4 让大家连上

每位玩家：启动器 → **04 GALACTIC WAR** → **HellForge war** → War server 填 **`https://war.dxgx.de`**（末尾不要斜杠，不要路径）→ PLAY。也可以用 `HellForge.Cli.exe settings --war-server https://war.dxgx.de`，`default` 恢复官方。

### 4.5 从旧版升级（保留 config.json 和 data/state.json）

只换程序文件，不动 `config.json`、`data/state.json`、`data/official/`、`data/config-backups/`、`/etc/hf-war-server/admin.env`：

```bash
# 本机：scp hf-war-server-full.zip ubuntu@140.245.88.249:/tmp/
cd /tmp && rm -rf hfw-new && mkdir hfw-new && cd hfw-new && python3 -m zipfile -e /tmp/hf-war-server-full.zip . && cd hf-war-server
sudo tar -C /opt -czf /opt/hf-war-server-before-upgrade-$(date -u +%Y%m%dT%H%M%SZ).tgz --exclude=hf-war-server/venv hf-war-server
sudo install -o hfwar -g hfwar -m 644 server.py admin.py ai_api.py campaigns.py customplanets.py orders.py validate.py README_zh.md /opt/hf-war-server/
sudo install -d -o hfwar -g hfwar /opt/hf-war-server/config.examples && sudo install -o hfwar -g hfwar -m 644 config.examples/*.json /opt/hf-war-server/config.examples/
sudo install -d -o hfwar -g hfwar /opt/hf-war-server/admin /opt/hf-war-server/docs /opt/hf-war-server/tests /opt/hf-war-server/tests/fixtures
sudo install -o hfwar -g hfwar -m 644 admin/index.html admin/app.js admin/i18n.js admin/messages.js admin/app.css /opt/hf-war-server/admin/
sudo install -o hfwar -g hfwar -m 644 data/terrains.json data/game-names.json /opt/hf-war-server/data/
sudo install -d -o hfwar -g hfwar /opt/hf-war-server/tools && sudo install -o hfwar -g hfwar -m 644 tools/*.py /opt/hf-war-server/tools/
sudo install -o hfwar -g hfwar -m 644 docs/*.png docs/ai-api.md docs/qq-bot.md /opt/hf-war-server/docs/
sudo install -d -o hfwar -g hfwar /opt/hf-war-server/examples && sudo install -o hfwar -g hfwar -m 644 examples/astrbot-qq-group.mcp.json /opt/hf-war-server/examples/
sudo install -o hfwar -g hfwar -m 644 tests/*.py /opt/hf-war-server/tests/
sudo install -o hfwar -g hfwar -m 644 tests/fixtures/*.json /opt/hf-war-server/tests/fixtures/
cd /opt/hf-war-server && sudo -u hfwar ./venv/bin/python -m unittest discover -s tests   # 全部 OK 再重启（会跳过 1 个只在打包机上跑的对比）
sudo systemctl restart hf-war-server && sleep 2 && systemctl is-active hf-war-server
curl -s https://war.dxgx.de/health
./venv/bin/python validate.py --url https://war.dxgx.de/v1/snapshot --expect-gwe 315
```

`hf-war-server.service` 没变（`ReadWritePaths=/opt/hf-war-server /var/log/hf-war-server`），不用重装。出问题时：`sudo tar -C /opt -xzf /opt/hf-war-server-before-upgrade-*.tgz && sudo systemctl restart hf-war-server`。

### 4.6 互动入口和只读入口

在反向代理上为每个域名设置独立的站点。互动入口转发任务上报，只读入口只放行 `GET /v1/snapshot` 和 `GET /health`。下面的子域名是示例，请换成你控制的域名。两边指向同一进程时，会下发同一份战况。

```caddyfile
play.example.com {
    reverse_proxy 127.0.0.1:5093
}

snapshot.example.com {
    @publicSnapshot {
        method GET
        path /v1/snapshot /health
    }
    handle @publicSnapshot {
        reverse_proxy 127.0.0.1:5093
    }
    handle {
        respond 403
    }
}
```

只读入口收到的任务请求在代理拦截，游戏仍可读取快照。HellForge 0.5.0-beta 会继续尝试发送任务上报。若要求客户端完全不发送，需要在客户端增加关闭选项。如果两个入口要下发不同的战况，将只读入口指向另一个端口，并为对应服务分别指定配置、数据和状态路径。

---

## 5. 改配置

`/opt/hf-war-server/config.json`，保存后热加载，不用重启：

```json
{
  "base": "official",
  "officialAssignments": true,
  "officialNews": true,
  "configFirst": false,
  "autoPairEffects": false,
  "gweScope": "all",
  "customEffects": [],
  "assignments": [],
  "news": [],
  "planets": [
    { "index": 268, "effects": [1188, 1311, 1318, 1319, 1320] },
    { "index": 216, "effects": [1430, 1431] },
    { "index": 269, "effects": [1434, 1433] },
    { "index": 225, "effects": [1408, 1407] },
    { "index": 97, "owner": 2, "removeEffects": [1418, 1190] }
  ]
}
```

| 键 | 说明 |
|---|---|
| `base` | `official`（data/official/，没有时自动退回 frozen 并记日志）或 `frozen` |
| `planets[].effects` | 要追加的效果 ID（任意整数，可重复、可未登记）。全部写入快照；未在官方定义或 `customEffects` 里的只记警告 |
| `planets[].removeEffects` / `clearEffects` | 去掉底图里该星的某些效果或全部效果（例如 Calypso 的 1418/1190） |
| `globalResources` | 按 `id32` 新增或覆写 `status.globalResources`。可配置生化斯坦预备部队、暗物质积聚和光能者舰队战力 |
| `planets[].owner` | 1 超级地球 2 虫族 3 机器人 4 光能；改成敌方、又没写战役设置、星上也没有战役时，自动补一条标准解放战役（阵营 = 新归属，任务数 = `campaign_count`，默认 20） |
| `planets[].campaign` 等 | 每星战役设置，见第 7 节 |
| `liberationRace` | 解放/城市战役的 `race` 写法：`enemy`（默认，和 CPV 一样写敌人阵营）或 `superEarth`（和官方接口、HellForge 自己一样写 1）。见第 7 节 |
| `customEffects` | 自定义 GWE 记录（10 个字段，id 用 90000 以上；和官方同 id 会替换官方定义） |
| `officialAssignments` / `officialNews` | official 底图时是否带上官方主令和新闻（默认 true）。关闭官方指令时，底图里带 `assignmentId32` 的简报 globalEvent 也会一起去掉。官方指令的 `expiresIn` 会按距离抓取过了多少秒递减 |
| `configFirst` | 自定义指令和新闻排在官方条目前面（默认 false）。HellForge 最多取 16 条，官方条目较多时可以打开此项，或关掉「附带官方指令/新闻」 |
| `assignments` | 自定义战争级指令（最多 16 条），由后台「指令」页写入。保存形态是官方 v2 Assignment（`setting.type` 必须是 4），另带配置用字段 `_kind` / `_briefing` / `_newsId` / `_lang` / `endsAt`。快照里会去掉这些字段，并用 `endsAt` 对战争钟倒计时 `expiresIn`；到期的不进入快照。个人指令（type 0）不能写入快照 |
| `news` | 自定义新闻（最多 16 条），结构与官方 NewsFeed 相同：`id`、`published`、`type: 0`、`tagIds`、`message` |
| `autoPairEffects` | 生成快照时是否按 CPV 规则自动补上成对的 type40/type71（默认 **false**）。例如 1306 会带 1309，1244 会带 1386，1413 会带 1414。面板默认也不自动补，只提供「补上缺失的配对」按钮 |
| `gweScope` | `all`（推荐，每次发 315 条）或 `used`（只发星球上用到的；只在某个游戏版本拒收整份列表时备用，目前没遇到过） |

### 战况计量

网页后台顶部点「战况计量」，选择项目，勾选「自定义所选计量」，再设置当前值、上限和每秒变动。取消勾选并保存可撤销这一项的覆写。后台会显示当前快照下发的数值。底图有同一项时，撤销覆写后会恢复底图的数值。

| 原生计量 | `id32` | 封存快照的当前值 / 上限 |
|---|---:|---|
| 生化斯坦预备部队 | `1053905445` | 98,477,561 / 200,000,000，[2026-02-10 15:20 UTC，Companion 封存快照](https://web.archive.org/web/20260210152059id_/https://helldiverscompanion.com/api/hell-divers-2-api/get-api-data-live) |
| 暗物质积聚 | `194773219` | 108,793 / 1,000,000，[2025-04-28 21:21 UTC，官方 Status 封存](https://web.archive.org/web/20250428212121id_/https://api.live.prod.thehelldiversgame.com/api/WarSeason/801/status) |
| 光能者舰队战力 | `175685818` | 1,081,049 / 40,000,000，[2025-05-30 01:50 UTC，官方 Status 封存](https://web.archive.org/web/20250530015025id_/https://api.live.prod.thehelldiversgame.com/api/WarSeason/801/status) |

构建 `25480438` 的客户端按上述 ID 查找原生计量。暗物质和舰队战力共用一个组件，初始化时先查舰队战力。预备部队由另一个组件读取。已验证 HellForge 后端能下发舰队资源，单独下发时，游戏内实测尚未显示舰队条。历史快照同时包含超级地球 #0 的分区战役和大军效果 #1269，目前尚未证实它们是否为显示条件。设置舰队计量只覆写资源数值。

也可在 `config.json` 顶层设置 `globalResources`。使用 AI API 时，`settings.warMeter` 接收 `{"id32": 194773219, "override": {"currentValue": 108793, "maxValue": 1000000, "changePerSecond": 0}}`，将 `override` 设为 `null` 可撤销该项。服务器按配置下发数值，当前版本的任务上报不会自动更新计量。下例配置一条 2 亿满额的援军计量。

```json
{
  "globalResources": [
    { "id32": 1053905445, "currentValue": 200000000, "maxValue": 200000000, "flags": 0, "changePerSecond": 0 }
  ]
}
```

HellForge 客户端常见上限是每星 **32** 条，本服务**不再截断**，只警告。效果查询：`python3 tools/effects.py 虫窝`。

示例组合（`config.examples/`，ID 和组合照抄官方战况）：
- **虫窝世界**：1188 浓密阴霾 + 1311 虫窝世界 + 1318 阴霾源头(-1 增援) + 1319 弹药拾取 -50% + 1320 飞鹰 +30%（官方 Zagon Prime / Omicron 的组合）；新版标记是 1432（未核实）。
- **腐蚀变种**：1430（type 40 刷怪）+ 1431（type 71 图标）。**毒瘴变种**：1434 + 1433。每对两条要一起挂，放在虫族星上。
- **寂域**：1408 寂域 + 1407 寂域通路；表现层另有 1409、1417，虚空集群 1410、1411。
- **Calypso (97)**：官方挂着 1418 拒止/紧急跃迁 + 1190 不可到达。`calypso-open` 去掉这两条，交给虫族，让它可以打；`calypso-lockdown` 把这两条挂到别的星上，那颗星的战役就不再出任务。

改完以后，Status 约 1 分钟内生效；新加的**定义**最多约 15 分钟才会被游戏重新拉取（依据是 HellForge 源码注释，没有实测），最好让大家重进一次游戏。

---

## 6. 网页自定义星球（/admin）

在「外观 → 界面语言」切换简体中文、繁體中文或英文。登录页、导航、表单、操作提示和游戏名称会一起切换，浏览器会记住选择。星球和词条仍可按简中、繁中、英文或旧名称搜索。缺少译名的资料沿用目录名称，自填指令和备注按原文显示。

![后台：深色磨砂](docs/panel.png)
![后台：浅色](docs/panel-light.png)
![后台：星图 + 外观面板](docs/panel-map.png)

**敌人变种按种族分组**：效果目录里「敌人变种」拆成 `敌人变种 · 虫族 / 机器人 / 光能者 / 通用/未归类` 四组（按这个顺序），组内成对的放在一起、星图标签（type 40）在前。种族取自目录里的社区名称和描述（Terminid / Automaton、Cyborg / Illuminate），认不出或不止一个种族时看 `admin.py` 的 `VARIANT_RACE_OVERRIDES`（1355/1357 按 host-ops「机器人激增套装」，1373–1375 按 host-ops 任务组 19「光能者 · 平息异界风暴」，SEAF 1400/1401 是任一敌人都可挂的友军，归「通用/未归类」）。分类下拉有「敌人变种（全部）」；搜索框也能搜组名，例如输入「虫族」。

打开 `https://war.dxgx.de/admin`，输入令牌登录。截图来自本地测试（无头 Chrome），数据是 2026-12-01 的官方战况。手机竖屏见 `docs/panel-mobile.png`。

**外观**：磨砂 / 通透两种玻璃质感（CSS `backdrop-filter` 模糊、半透明面板、柔和描边、大圆角），背景是本地用 canvas 生成的星空加星云（无外部 CDN 或图片，可关闭动画；系统开了「减少动态效果」时自动静止）。支持深色 / 浅色 / 跟随系统，7 个预设主题色加自定义取色，窄屏自动改为上下排列。外观偏好只存在浏览器 localStorage，不涉及令牌。风格参考了 StarrySky7D4/morrow 的玻璃外观描述（该项目是 AGPL-3.0，这里只参考观感，没有复制任何代码或素材）。

**能做什么**
- 四个页签都有「恢复本页默认」：列表移除所有星球的效果、归属、战役和城市分区覆盖；星图移除所有坐标与隐藏覆盖；指令清除自定义指令、新闻并恢复默认开关；自创星球移除自创新星、底图覆盖和新星关联的效果/战役配置。这里的默认是**当前底图没有本页自定义项时的状态**，不会重新装入随包的示例组合。点按钮先看数量和影响范围，确认后才备份、保存并热加载；期间战局已更新则拒绝旧预览。原有「撤销未保存」仍只管草稿。顶栏可单独恢复全局默认（官方底图 / 全部定义 / 关闭自动配对 / 敌方解放阵营），外观面板也可恢复本浏览器的默认外观。
- 左栏：273 颗星的列表，可以按编号、中文名、英文名、星区搜索，也可以按阵营、已修改、有效果、有战役筛选。切到「星图」页签是按官方坐标画的散点图，颜色代表阵营，金边表示已修改，点一下就能选中那颗星。
- 右栏：改**归属**（改成敌方且没有战役时，服务器会自动补一条标准解放战役）；**战役**一栏见第 7 节。**当前效果**用标签显示：虚线是底图原有的，金边是新加的，点 × 只移除这一条。计数在超过 32 条时变黄提示，但不会拦保存。
- **配对效果**：13 对「标签 type40 + 出现 type71」（例如 1306 龙蟑 ↔ 1309）**默认不会自动补**。加其中一条时会黄字提醒缺另一条；需要时再点「补上缺失的配对」。顶栏「自动补配对效果」（`autoPairEffects`）打开后，生成快照才会按 CPV 规则补齐。1413 入侵舰队的配对是 1414，同样默认不自动加。
- **添加效果**：目录里 315 条官方定义，按分类分组，支持按 ID 或名称搜索；也可以在输入框里填任意整数 ID（目录外、重复都可以）。未登记、不出任务（1190/1228/1229/1230/1241/1252/1352/1418）、缺配对、超过 32 条都只显示警告，**保存不会因此失败**。旧版的「旧版HF未核实」标记和「隐藏风险 ID」开关已去掉。分类沿用新目录（`data/effects-catalog-zh.csv` 的 `group` 列），其中 1406 寂域内部星球单独放在「星球环境与通路」。
  - 1406「寂域内部星球」（type97，SIDEBOARD VOID）归在「寂域」分组，和其他寂域效果放一起；它的实际作用未核实。原来单独的「星球环境与通路」分组已经没有条目，删掉了。
- 「保存」：服务器把改动算成 config.json 里的 `effects` / `removeEffects` / `owner`，**先备份**到 `data/config-backups/`（保留最近 20 份），再原子写入；热加载后 sequence +1，玩家约 1 分钟内看到。「重置为底图」会删掉这颗星的配置。
- 顶栏：切底图（官方 / 冻结）、`gweScope`；「预览快照」就是玩家拉到的 `/v1/snapshot`，会显示有没有通过硬性校验；未定义 ID、超过 32 条只作为提示，并且可以下载完整快照；「导出配置」「导入配置」（导入前同样会备份）。导入时如果文件里没有 `assignments` 键，会保留当前的自定义指令。
- **指令**页签：发布战争级指令（重要指令 / 次要命令 / 战略机遇 / 战略要务）。任务模板包括解放星球（type 11）、到期守住（type 13）、防守成功次数（type 12，社区形状）、击杀敌人（type 3）。次要命令、战略机遇、战略要务的标题和投递方式是**推断**（Wiki 有记载，但没有抓到过官方原始 assignment JSON）；重要指令的「重要指令 / MAJOR ORDER」和 `setting.type = 4` 已用官方样本核实。重要指令默认生成一条 `globalEvent` 简报（无过场影像 id）；次要/机遇/要务默认不弹简报，可另配一条新闻。勋章数量只显示在命令卡上，**HellForge 下不会真正到账**（游戏没有战争指令领取接口）。可隐藏官方或过期缓存的指令和新闻，或让自定义排在前面。自定义指令按战争钟对 `expiresIn` 倒计时。见 `docs/panel-orders.png`。

![后台：指令列表](docs/panel-orders.png)
![后台：指令编辑（推断说明与勋章提示）](docs/panel-orders-editor.png)
![后台：指令（浅色）](docs/panel-orders-light.png)

**安全**
- 没有默认密码。只有设置了环境变量 `HF_WAR_ADMIN_TOKEN`（至少 16 个字符）或 `HF_WAR_ADMIN_TOKEN_SHA256`（令牌的 sha256 十六进制）时才会开启，否则 `/admin` 一律返回 404。令牌太短也不会开启。
- 网页面板接口都要带请求头 `X-Admin-Token`。`/admin/api/ai/*` 另可使用独立的 `X-AI-Token`（只读或编辑，不能用于网页后台）。网页只把令牌存在当前标签页的 sessionStorage 里，**不用 Cookie**。跨站来源的 `Origin` 会直接拒绝。
- 同一 IP 15 分钟内输错 10 次就锁 15 分钟（429），另外还有全局每 IP 每分钟 120 次的限制。只有经本机反向代理转发时才采信 `X-Forwarded-For`（取代理追加的最后一段）。
- 页面带 CSP、`X-Frame-Options: DENY`、`no-referrer`；界面里的名称一律按纯文本渲染。
- `/v1/snapshot`、`/health` 和任务上报接口仍然公开。服务只监听 127.0.0.1，必须走 HTTPS 反向代理，**不要用 http 公网直连后台**，否则令牌会明文传输。
- 想更保险，可以在反向代理上把 `/admin` 限制为只有你的 IP 能访问（Caddy 示例，追加到 war.dxgx.de 站点块里）：
  ```
  @admin_block {
      path /admin*
      not remote_ip 你的公网IP/32
  }
  respond @admin_block 404
  ```
- 关闭网页后台：移除管理员令牌并重启。独立 AI 密钥还能在 AI 路由使用；要一起关闭，移除所有管理员和 AI 令牌（含 SHA256 形式）并重启。

本地试用：`set HF_WAR_ADMIN_TOKEN=换成至少16位的随机串`（PowerShell 用 `$env:HF_WAR_ADMIN_TOKEN="..."`），然后 `python server.py`，打开 `http://127.0.0.1:5093/admin`。

AI 客户端不用开网页。用 `GET /admin/api/ai/openapi.json` 获取接口说明，或启动 `python tools/mcp_server.py` 使用 MCP。具体配置、令牌权限及「给一颗星添加效果」的完整示例见 [AI 接入指南](docs/ai-api.md)。

---

## 7. 战役（照 CPV 的规则）

![战役：防守](docs/panel-campaign-defense.png)
![战役：城市分区](docs/panel-campaign-region.png)
![战役：校验提示](docs/panel-campaign-errors.png)

CPV（`war-proxy/addon.py`）能稳定出任务，是因为它除了加效果，还会给星球配好战役、分区和防守事件。这一版把那部分规则原样搬了过来（只搬战况部分，**没有**搬它改库存/装备的部分）。`tests/cpv_reference.py` 是从 CPV 源文件按函数原样摘出来的副本，测试会把同一份方案分别交给 CPV 和本服务，逐项比对输出。

### 7.1 config.json 写法

字段名和 CPV 的 `plan.json` 一样，都写在 `planets[]` 里，全部可选：

```json
{ "index": 266, "owner": 1, "campaign": true, "campaign_type": 4, "campaign_race": 2,
  "defense_source": 50, "defense_hours": 48, "defense_level": 20, "defense_count": 38 }
```

| 键 | 取值 | 说明 |
|---|---|---|
| `campaign` | true/false | 开战役。写了任何战役字段，这颗星就按 CPV 规则处理；一个都不写，就是旧规则（改成敌方自动补解放） |
| `campaign_type` | 0 / 1 / 2 / 3 / 4 | 0 标准解放，1 侦察战役，2 剧情战役，3 城市分区，4 防守。网页后台和 AI 编辑接口均可设置 |
| `campaign_race` | 0 / 2 / 3 / 4 | 敌人阵营，0 = 自动推断（顺序：本字段 → owner → 原有战役 → 原归属 → 原生 1361 机器人效果，都推不出就用虫族） |
| `campaign_count` | 1–1000，默认 20 | 战役任务数 |
| `defense_source` | 星球编号 | 防守的进攻来源，必须是 `campaign_race` 阵营的星，不能是自己 |
| `defense_hours` | 1–168，默认 48 | 防守时长 |
| `defense_level` | 1–1000，默认 20 | 防守强度，血量上限 = 强度 × 50000，开局血量 99% |
| `defense_count` | 1–1000，默认 38 | 防守任务数 |
| `initialize_regions` | true/false | 按 WarInfo 的原生分区定义补上分区（归属 = 敌人阵营，血量一半，可进入）。需要明确的敌人阵营 |
| `open_regions` | true/false | 把这颗星已有的分区设为可进入 |
| `force_open` | true/false | CPV「强制开放」：自动开战役，归属改成敌人阵营，星球血量为 0 时补到一半（防守不适用） |

校验和 CPV 的 `normalize_targets` 一样，报错原文也一样：
- 防守（4）要开战役、归属超级地球、明确敌人阵营，还要选另一颗星当进攻来源；进攻来源当前归属必须是所选阵营（面板保存时检查；快照生成时不符会照 CPV 改成标准解放并提示）。唯一的放宽：config.json 里省略 `owner` 时，用底图归属判断是不是超级地球（面板在归属等于底图时不写 `owner`）。
- 城市分区（3）在这颗星没有可用分区时，自动改成标准解放，面板会提示「分区不可用，改用常规解放」。
- CPV 的一条隐含规则也照搬：类型 0/3 的星如果有原生分区定义，会自动初始化分区。
- 配置写错不会让整份快照失败：这颗星的战役设置被忽略，日志和面板里会写原因。面板保存、导入配置时会直接拒绝错误的设置。

### 7.2 快照里会出现什么

| 类型 | campaigns | 其他 |
|---|---|---|
| 标准解放 0 | `{type 0, race 敌人, count}` | 归属按 `owner` / `force_open` 改 |
| 城市分区 3 | `{type 3, race 敌人, count}` | `planetRegions` 按定义补齐并开放 |
| 防守 4 | `{type 4, race 敌人, count = defense_count}` | `planetEvents` 一条 eventType 1 事件（race、health、maxHealth、startTime、expireTime、campaignId、jointOperationIds），`jointOperations` 一条（hqNodeIndex 2），`planetAttacks` 一条 来源→目标 |

- 新战役的编号是「现有最大编号 + 1」，防守事件编号同 CPV（≥ 9100 + 星球号）。编号和防守的开始/到期时间写进 `data/state.json` 的 `campaign_ids`、`defense_states`，重启后不变；旧的 state.json 没有这两项也能直接用。
- 防守到期后，和官方防守一样被拿掉（事件、联合作战、战役一起；我们加的进攻连线也拿掉），面板显示「防守已到期」。点「重新开始防守」（或改时长、来源、阵营）会从当前时间重新计时。
- 官方底图刷新后，如果官方新战役正好占用了我们的编号，会换一个新编号（同 CPV）。

### 7.3 关于 race（请先在游戏里试）

官方接口里的**解放战役全部是 `race: 1`**（2026-12-01 的 40 条都是），只有防守战役写进攻方阵营；HellForge 自己补的解放战役（`PlanetModifiers.cs` 的 `Liberation`）也是 `race 1`、`count 1`。CPV 则把战役 `race` 写成敌人阵营，你那边 CPV 能出任务。这一版按 CPV 默认写敌人阵营（`"liberationRace": "enemy"`）。如果某个星球改了之后反而不出任务，把 config.json 顶层改成 `"liberationRace": "superEarth"`（面板「设置」接口也接受），解放和城市战役就会改回官方的 `race 1`，防守不受影响。

### 7.4 面板

右栏「战役」一栏：勾「自定义战役」→ 选类型（标准解放 / 城市分区 / 防守）、敌人阵营、任务数；选防守时出现进攻来源（只列所选阵营的星，相邻的排在前面并标「相邻」）、时长、强度（显示血量上限）、防守任务数；下面是分区和强制开放开关，以及这颗星的官方城市列表（名称、regionIndex、规格、settingsHash，以及当前 Status 的归属/血量/是否可进入）。红色提示没解决前不能保存，黄色是提醒，「服务器」开头的是上次生成快照时 CPV 规则给出的说明。右上角显示这颗星当前实际的战役和防守剩余时间。左栏列表用「⚔ 解放」「🏙 城市」「🛡 防守」标出每颗星的战役。取消勾选再保存，就删掉这颗星的战役设置，回到旧规则。

### 7.5 城市分区是否固定、能否热改

结论先说：**城市有哪些、长什么样、钉在星球地图的哪里，是固定的；归属、血量、能不能进，可以热改。**

| 字段 | 来源 | 能否在本服务改 | 说明 |
| --- | --- | --- | --- |
| 城市数量、`regionIndex`、`settingsHash`、`regionSize`、`maxHealth`（定义）、`flags`、`damageMultiplier` | WarInfo `planetRegions`（官方底图；本服务原样转发，不改写） | 否（面板不做这项） | **已验证**：接口里没有经纬度或 x/y。布局、图钉位置、城市名/外观由客户端按 `settingsHash`（以及星球地形包）查模板。官方战况里最多 8 个分区（赛博斯坦 8，超级地球 7 座巨型城市），211 条定义分布在 84 颗星上。 |
| 任务内城市地图 | 客户端城市模板（`settingsHash`）+ 任务种子 | 否（Host Operations 可强制地形/任务组/种子，不能钉银河图钉） | **已验证**（字段存在于模板/种子）；在游戏里改种子是否钉死任务内布局，取决于 Host Operations，不是本战况接口。 |
| `owner`、`health`、`isAvailable`、`availabilityFactor`、`players`、`regerPerSecond` | Status `planetRegions` | 是：`initialize_regions` / `open_regions` / 城市分区战役 | **已验证**：本服务只写这些 Status 字段，而且只给 WarInfo 里已经存在的分区补行。 |

热更新路径（不必重启 HellForge 或重开游戏）：

1. 面板保存后 `config.json` 热加载，下一份 `/v1/snapshot` 立刻带上新的 Status（**已验证**，本服务热加载）。
2. HellForge LocalBackend 每 **1 分钟** 拉一次快照，并把其中的 `warInfo` 和 `status` 原样提供给 `/WarSeason/801/warinfo` 和 `/Status`（**已验证**，`HellForgeWar.RefreshInterval`、`TryGet`/`Apply`）。
3. 游戏客户端大约每 **1 分钟** 询问一次 Status（**已验证**，HellForge `PlanetModifiers.cs` 注释：“it asks for Status every minute”）。因此已有城市的归属/血量/可否进入，通常最多约两分钟出现在银河地图上。
4. 游戏是否在同一次会话里重新读取 WarInfo（定义、数量、`settingsHash`），**未验证**。HellForge 在注释里只明确写了「游戏会重问 Status」；后端会在被问到时给出最新 WarInfo，但没有证据表明客户端会定期再拉 WarInfo。所以即使有人改了快照里的 WarInfo 分区定义，正在运行的游戏会不会看见，不能当作已验证。
5. 正在进行的任务内部地图会不会跟着 Status 变，**未验证**（任务生成后通常不再重读银河 Status 来改地形）。换一局或回到银河地图再进，才会用到新的状态。
6. 给没有 WarInfo 定义的星球只塞一条 Status 分区（以前 PROXY 试验过），游戏里是否显示城市，**未验证**；面板因此不会提供「任意加城市 / 钉坐标」。

名称对照表在 `data/planet-region-names.json`（用 `settingsHash` 对照社区/接口城市名；有一条官方 hash 暂时没有名字）。

---

## 7A. 自创星球、换地形、改坐标（config `customPlanets`）

一颗星在战局里是同编号的两行：`warInfo.planetInfos`（地形模板 settingsHash、坐标、连线、星区、最大血量…）和 `status.planetStatus`（归属、血量、回血、坐标）。`customPlanets` 的每一条会**同时**写这两行（同一编号、同一坐标），然后才处理战役和效果。所以 `planets` 里原有的战役、城市分区、防守、效果和变种设置，对自创星球一样有效。

```jsonc
"customPlanets": [
  // 新建：底图里没有的编号，地形用客户端已有的模板（隐藏行也可以）
  {"index": 274, "mode": "new", "label": "UVP ALPHA（自创）", "settingsHash": 721718208,
   "hidden": true,            // 坐标强制为 (0,0)，藏在超级地球后面（同官方 264/265 的做法）
   "unreachable": false,      // true = 附加 1190「无法抵达」（可以像底图效果一样去掉）
   "sector": 0, "maxHealth": 1000000, "initialOwner": 1, "owner": 4, "health": 1000000,
   "regenPerSecond": 4.1666665, "copyRegionsFrom": 0},   // 可选：复制某颗星的城市分区定义
  // 覆盖：只改填了的字段
  {"index": 264, "mode": "override", "position": {"x": -0.33, "y": 0.21}, "waypoints": [113, 65]},
  {"index": 100, "mode": "override", "settingsHash": 721718208}
]
```

完整示例在 `config.examples/custom-uvp.json`（新建 274，并把 264/265 挪出原点）。

规则：
- `mode: new` 的编号**不能**和底图重复，否则跳过并给出提示。要改已有的星，用 `mode: override`。
- `mode: new` 必须填非 0 的 `settingsHash`。
- 坐标在 -1..1 之间。override 不填 position 时，两行的坐标都保持底图原值（官方 #64 两行坐标本来就不同）。
- waypoints 指向不存在的星会被去掉，并给出提示。
- `planetNameId32`、`planetBiomeId32` 可以填，但**含义未核实**（官方行多为 0 或 1441504339）。
- 写错的条目会被跳过并记录，不会让快照失败。`validate.py` 会检查两行是否一致：编号重复、只在一边出现、坐标不同、waypoints 失效、字段不是整数。

地形模板（面板下拉框）：客户端 `planet_data` 共 438 行 = 战场上 273 颗 + **165 条隐藏行**（没有战局编号）。全部放在 `data/terrains.json`，由 `tools/build_terrains.py` 生成：
- settingsHash / debug_name / setup / region：只取自 HD2-Host-Operations `src/catalog_data.c`（游戏 build 25480438）。
- 名字、planet_data 行号：取自 hd2-datamined `PLANET-INDEX-26088801.md`，**只在 debug_name 两边都唯一、而且 setup 一致时**才对上；对不上的显示「（无名）」（例如 4 条 `planet_bug_hiveworld`）。
- 已核对：273 颗有编号的行和 `data/official/warinfo.json` 的 settingsHash 完全一致；165 条隐藏行没有一条出现在战场上。

下拉框分组：「隐藏地形 · UVP / 寂域 / 教程（火星）/ 异常」(9)、「隐藏地形 · 开发测试行 DEV」(9)、「隐藏地形 · 生态模板行（无名 / 通用）」(33)、「隐藏地形 · 未上战场的星 · 冰川 / 针叶林 / … 」(114)，最后是「现有星球的地形」(273，选它等于借用那颗星的名字和地形)。旁边的「筛选」框可以按名字、debug_name、setup、hash、「城市」「无分区」搜。选中后下方显示这一行的来源。

每个选项还标了**城市分区**：
- 现有星球：按底图 WarInfo 的 `planetRegions` 数（官方底图 84 颗星共 211 个分区；例如 #0 超级地球「分区 7（巨型城市 7）」、#260「分区 8（巨型城市 1 / 城市 2 / 小镇 3 / 聚落 2）」），没有的标「无分区」。
- 隐藏地形：一律标「分区未知」。分区是服务器 WarInfo 按星球编号定义的，不在客户端 `planet_data` 行里；隐藏行在任何战况数据里都没有编号，静态数据推不出来。
- 换地形（settingsHash）不会带上分区；要分区就填「复制城市分区自」某颗有分区的星。

常用的 9 条：

| settingsHash | 名字 | setup |
|---:|---|---|
| 721718208 | UVP ALPHA | forest_deciduous_crimson |
| 3860924039 | UVP BETA | forest_primordial_dead |
| 3756972388 | UVP GAMMA | desert_oasis_bleak |
| 2621050767 | UVP DELTA | forest_swamp_haunted |
| 3843221315 | VOID SOURCE PLANET | forest_rift_active |
| 3465898597 | rift 模板（无名） | forest_rift_active |
| 1893896155 | 教程地形（星图显示为火星） | tutorial |
| 982935642 | 教程地形 2 | tutorial_02 |
| 1321031843 | ANOMALOUS SYSTEM | arctic_glacier_base |

**未验证**：
- HellForge 下游戏会不会接受新编号、显示出来、能不能开局、换 settingsHash 后地形和名字会不会变。目前只有第三方用官方后端加代理成功过（hd2-datamined PROXY-CAPABILITY-TEST-20261111：index 300 的 BICEP；100 号换 UVP ALPHA 地形），HF 路径没有测过。
- 新版游戏的行是否和 25480438 一致；DEV 行、生态模板行、未上战场的星能不能正常出任务。

**面板用法：**
- 「自创星球」页：新建，或覆盖现有星球。可以选地形预设、填坐标、点「按坐标连最近 2 颗」、勾「藏到原点」或「挂 1190」、设归属和血量、复制城市分区。保存后点「编辑战役与变种」跳到列表里这颗星，用原来的编辑器配战役（标准解放、城市分区、防守）、效果和变种。
- 任务组和具体任务由 host-ops F11 在入口星上选。host-ops 要求入口星必须在战况里，自创星球满足这个条件。
- 「星图」页：勾「拖动改坐标」后可以直接拖星；默认吸附到 0.01，坐标限制在 -1..1。
  - 拖动结果先是草稿：工具栏显示未保存的颗数和重叠警告（距离 < 0.02），有「保存位置」和「撤销未保存」。
  - 列表里选中一颗星后，编辑页有「坐标」框，可以填数字、「藏到原点」、保存或撤销。
  - 坐标在原点的星（例如 264/265）会画在超级地球旁边的小圈上，用虚线连到原点，并标注「实际在原点」。
  - 保存坐标时：给现有星写一条 override 条目；自创星直接更新它的坐标（同时取消「藏到原点」）。

## 7B. 自定义城市分区（config `customPlanets[].regions`，面板「城市分区（编辑）」）

**数据结构（本机官方 WarInfo / Status 核对过，war 801）：**
- WarInfo `planetRegions`（定义，211 条，84 颗星）：`planetIndex, regionIndex, settingsHash, maxHealth, regionSize, flags, damageMultiplier`，全是整数（damageMultiplier 全为 1.5）。每颗星的 regionIndex 都是 0..n-1；单星最多 8 个（#260 生化斯坦）。
- `regionSize` 只有 0 聚落 / 1 小镇 / 2 城市 / 3 巨型城市（38 / 60 / 75 / 38）。**没有“工厂”这个类型**。常见血量 100000 / 200000 / 400000 / 600000，#260 和 #158 那几个更高。
- `flags`：9 条是 1（#260 生化斯坦全部 8 个 + #158 的 EVOLUTION PLATS），其余 0；含义【未验证】。
- Status `planetRegions`（状态，37 条，15 颗星）：`planetIndex, regionIndex, owner, health, regerPerSecond（官方就是这个拼法）, availabilityFactor, isAvailable, players`。只有正在打的分区才有状态行。
- 名字不在战况数据里。`data/planet-region-names.json` 是社区 API 按分区 settingsHash 对的英文名（209 条，#141 第 0 格无名）；其中的 size 标签有和 regionSize 对不上的（BASE CAMP 8 标 MegaCity，但在 #53 是 regionSize 2）。
- 同一个分区 settingsHash 官方就用在过两颗星上：BASE CAMP 8（#53 第 2 格、#226 第 1 格）。

**客户端那边（hd2-datamined LEVELGEN-FIELDS / PLANET-TABLES 26088801，只读文档）：** `planet_region_settings` 有 369 行城市模板，其中 24 行带模板路径 `cyberstan_city_template` / `factory_city_template`，阵营 344 行超级地球、25 行生化人。所以“工厂城市”是**客户端模板**，不是 WarInfo 里的一种 regionSize。369 行和 WarInfo 的 211 个分区 settingsHash 怎么对应（哪一个 hash 是工厂模板）：【未验证，本机没有数据】。

**能做的（本服务已实现）：**
- 给任何星（含自创星）设一组分区：每个分区挑一个已有的分区 settingsHash（面板列出官方 211 个，带名字、规格、血量、原星球），可以调规格、maxHealth、flags，可写状态（归属、血量、可进入、可用度），可以整颗复制别的星的分区再增删。
- regionIndex 按列表顺序重排；WarInfo 定义和 Status 状态一起写；没填状态的格，如果模板没变就沿用当前状态，变了就等城市分区战初始化（`campaign_type: 3` 或「初始化城市分区」会按这些定义补状态）。
- **城市任务要有状态行：** 游戏只在“敌方占领 + 可进入”的分区状态行上出城市行动（官方 12-01 快照：有玩家的城市全是这样；敌方星上归超级地球的城市都是不可进入）。只把归属改成敌方、没开战役时，服务器自动加的标准解放现在也会给缺状态的分区补行（敌方占领、可进入、可用度 1、半血），已有的状态行（官方的或你自定的）不动。面板「自定」状态的归属默认是这颗星的敌人；没有状态行、敌方星上归超级地球、flags=1 但敌人不是机器人，都会提示。
- **城市行动要先在星球上选城市：** 每颗星的行动板前 30 格是星球自己的普通行动，之后每个分区 10 格（HellForge difficulty_ui.c）。进星球后点城市图标，才看得到城市行动。
- **flags：** 官方 WarInfo 只有 9 个分区 flags=1：生化斯坦 8 城和 #158 第 3 格（其余 202 个都是 0），和客户端 `planet_region_settings` 里 `RegionOperationType=13`（巨型工厂行动）的 9 行数量一致——推断 flags=1 标的是巨型工厂分区，不是“开放/未解放”。普通城市模板保持 0。
- `[]` = 去掉这颗星的全部分区。`regions` 优先于 `copyRegionsFrom`。`validate.py` 检查：定义重复、编号不是 0..n-1、状态行没有定义、血量超上限、字段不是整数。

```json
{"index": 4, "mode": "override", "regions": [
  {"settingsHash": 579852265, "label": "我的工厂城"},
  {"settingsHash": 3380242454, "status": {"owner": 3, "health": 1000000, "isAvailable": true, "availabilityFactor": 1}}
]}
```

**做不到的：**
- 起新名字：名字由客户端按分区 settingsHash 查出来，`label` 只在面板显示。
- 指定地面位置、造全新的城市或工厂：位置和外观都在客户端模板里，要改客户端（mod）。
- 确认某个 hash 是“工厂”模板：本机没有 369 行模板和 hash 的对照表。

**未验证：** 游戏会不会显示搬到别的星上的分区、超过 8 个会怎样、目录外的 hash 会怎样、flags 的含义、HellForge 下分区战是否正常。

## 8. HellForge 源码核查结论（SkyeShade/HellForge main @4526d16）

已核实（读源码，没有在游戏里跑）：
- **快照里的 GWE 没有白名单，也没有数量或 effectType 限制**：`HellForgeWar.Validate` 只检查 `galacticWarEffects` 是不是数组；`TryGet` 把数组原样交给 `/WarSeason/GalacticWarEffects`。
- 之后会叠加两层：①war-script 的 `effects`，同 id 替换，其余追加（`WarServices.WithEffects`）；②HellForge 自带目录 `data/planet-modifiers.json` 的 **182 条**（28 条官方 type 40/71 + 154 条自造的 type 72，ID 91000–91153），同样是**同 id 替换，其余追加**（`PlanetPlan.Effects`，所有战争模式都会做）。所以游戏最终收到的是 315 + 154 = **469 条**。那 28 条被换成 HellForge 的单元素写法（`[16]` / `[v]`，官方是 `[16,0]` / `[v,0]`），值相同。
- 每星 32 条是 HellForge 自己的上限（`PlanetModifiers.MaxEffectsPerPlanet`）。本服务不再截断，只在面板和 `validate.py` 里警告。
- `NoMissions = {1228, 1229, 1230, 1241, 1252, 1352, 1418}`：带这些效果的星球不出任务。如果房主开了「自定义星球」并给某颗星指定了阵营，HellForge 会把这几条从那颗星上去掉（`PlanetModifiers.Owner`）。
- war-script 的 `status` 是**原样追加**，不去重，也不查 32 条上限。

未核实：
- build 25480438 的游戏客户端解析 469 条、遇到不认识的 effectType 时会怎样。HellForge 自带战况只发过 25 条定义，这么大的列表还没人在这个版本上跑过。如果星图整份不更新，把 `gweScope` 改成 `used` 试试。
- 旧版的「build 25480438 风险名单」（15 个 ID）已经去掉：服务器、面板和 `validate.py` 不再按这份名单打标记或警告。新加的 ID 第一次用时，仍建议主机和客机一起进一次任务确认没有紫色问号。
- 能确认对应条目的设施和环境词条优先用 Build 25480438 的游戏名称。共用标题的战备仍显示具体装备，游戏标题和旧名称可用于搜索。词条来源见 `effects-catalog-zh.csv` 的 `verification_v2` 列。类型、哈希和数值来自官方定义。

---

## 9. 排错

| 现象 | 处理 |
|---|---|
| 游戏里还是官方或冻结战况 | 看会话目录 `backend/hellforge-war.log`，应该有 `HellForge war fetched from war.dxgx.de: sequence …` |
| 快照被拒 | `python3 validate.py --url https://war.dxgx.de/v1/snapshot --expect-gwe 315` |
| `/health` 里 `base` 是 frozen | `data/official/` 缺文件或者坏了，看日志，再跑 `tools/refresh_official.py` |
| refresh 失败 | 官方 API 不通时加 `--mirror` 用社区镜像（只有 Status/WarInfo，定义保留旧的）；失败不会覆盖旧文件 |
| 客机变种紫色问号或崩溃 | 确认所有人填的是同一个 War server；中途加入的玩家重进游戏；把可疑 ID 单独挂到一颗星上，主机和客机一起测 |
| 证书申请失败 | DNS 要是灰色云朵并指向 140.245.88.249；看现有代理的日志 |
| `/admin` 返回 404 "admin disabled" | 没设置令牌或令牌不足 16 位；检查 `/etc/hf-war-server/admin.env` 后重启服务 |
| 后台保存失败（OSError / Errno 30） | 保存时会在同目录写 `config.json.tmp` 再改名，所以 systemd 单元的 `ReadWritePaths` 必须包含整个 `/opt/hf-war-server` 目录（只列 config.json 不够），属主要是 hfwar |
| 后台 429 | 输错令牌太多次，等 15 分钟或重启服务 |
| 开了战役还是不出任务 | 面板「战役」里看有没有黄色「服务器」提示（来源阵营不符、分区不可用等）；再试 `"liberationRace": "superEarth"`（第 7.3 节） |
| 防守一直不出现 | 看面板是否提示「防守已到期」，点「重新开始防守」；或这颗星已有官方防守事件 |

日志：`sudo journalctl -u hf-war-server -f`，或者 `/var/log/hf-war-server/war-server.log`。

---

## 10. 许可与数据

`data/war-data.json` 和 `data/galactic-war-effects.json` 来自 HellForge（GPL-3.0），本目录按 GPL-3.0 分发。`data/official/` 是官方公开接口的只读副本。来源见 `data/SOURCES.txt`。

### 下拉框搜索

面板里所有下拉框（地形模板、星球、分区模板、任务组、阵营、战役类型、底图等）点开后都是可搜索列表：直接打字筛选（中文名 / 英文名 / 编号 / hash / 分组名都能匹配，空格分隔多个词同时满足），↑↓ / PageUp / PageDown 移动，Enter 选中，Esc 关闭；聚焦下拉框时直接打字也会打开并带入该字。分组（optgroup）保留为分组标题；一次最多显示 300 条，多出的提示继续输入缩小。原生 `<select>` 仍是数据来源，选中后照常触发 change，行为不变。

### 编辑已有的自创星球

`POST /admin/api/custom-planet`（也可用 `PUT`）：面板编辑时总是带 `oldIndex`（当前这一条的编号），同号即原地更新，改号即重编号（撞到已有自创条目或底图编号会被拒；该星的战役 / 效果设置、其他自创星球 waypoints / copyRegionsFrom 里的旧编号一起跟过去）；`oldIndex` 指向已不存在的条目返回 400「请刷新后重试」。「新建」表单带 `create: true`，不会覆盖已有条目。两者都不带时按编号新增或更新（旧脚本兼容）。

修复：之前面板保存已有条目时同号不发 `oldIndex`，服务器当成重复新建返回 400（「已经有一条自创星球设置」），表现为「自创星球创建后不能修改」。城市分区在「列表」页该星的「城市分区」框里编辑（自创星球页「编辑战役与变种」跳过去）。
