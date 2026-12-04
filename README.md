# hf-war-server

為 [HellForge](https://github.com/SkyeShade/HellForge) 提供自架戰況的《絕地戰兵 2》社群工具。玩家在 HellForge 啟動器填入同一個 War server 網址，就能讀取同一份銀河戰爭快照。

- 網頁後台可編輯星球歸屬、戰役、星球詞條、城市分區、指令和新聞。
- 星球名稱和常見戰況術語支援簡中、繁中和英文搜尋。
- 提供 REST、OpenAPI 和 MCP，可用唯讀權限查詢戰況，也可用編輯權限預覽及提交修改。

Self-hosted Galactic War server for HellForge, with a web editor for planets, campaigns, modifiers, regions, orders and news. Includes multilingual catalogue search and an MCP adapter.

## 開始使用 · Getting started

1. 下載 [Release 安裝包](https://github.com/cainiao524/hf-war-server/releases) 或取得原始碼。
2. 在專案目錄執行 `python server.py`。本機戰況快照位於 `http://127.0.0.1:5093/v1/snapshot`。
3. 按[中文部署與操作文件](README_zh.md)設定 HellForge、遠端部署及管理後台。AI 客戶端請見 [OpenAPI 與 MCP 接入](docs/ai-api.md)。

[GPL-3.0 授權與資料來源](LICENSE) · [資料清單](data/SOURCES.txt)
