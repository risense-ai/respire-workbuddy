# Respire WorkBuddy MCP 连接器

`connector-meta.json` 声明 `type: mcp`。包根目录的 `mcp.json` 使用
`streamableHttp` 直连 `http://127.0.0.1:15169/mcp`，不启动传输子进程。
WorkBuddy 环境须提供 `RSRS_RPC_TOKEN`；MCP 包不使用 CLI 预认证，也不包含 `cli.json`。

布局已与本机 WorkBuddy 官方市场的 `canva-ai` MCP 包核对：连接配置位于包根目录，
传输类型为 `streamableHttp`，没有 `cli.json` 或 `preAuth`。

安装包携带独立助手 `hooks/connector_auth.py` 与 `hooks/respire_runtime.py`，
需要 Python 3.10+ 及现有 Runtime。安装器用助手检查账户，WorkBuddy 不会自动调度
这些认证动作。status 检查真实账户及记忆库可读状态。

```sh
python3 connector/install_local.py
python3 connector/install_local.py --uninstall
python3 connector/validate_connector.py
python3 connector/validate_connector.py --offline
```

安装器先检查账户，再备份注册表，更新插件缓存和市场镜像。安装后重启 WorkBuddy。
校验器检查布局、元数据、MCP 传输、助手版本、真实 status（离线模式除外）、编译及 ZIP
内容；ZIP 顶层含 meta、mcp、icon、skills、hooks，hooks 中含两个 Python 模块。
校验器不会对真实账户发起登录或注销。

## 当前 Runtime 尚不能完成设备码 OAuth

auth 向 `/v1/host/transactions/login` 提交 `{mode:"browser_oauth"}`，发现端点超时
为 2 秒，请求超时为 5 秒。如果服务器返回 `pending_browser` 及受信任的
`https://dash.rsrs.rs` 授权链接，助手立即输出并 flush；输出链接只表示 pending。
`User\s+PASS` 只匹配已登录、无待确认事务且 `/v1/status/light` 可读的账户状态。

但所检查服务器实际只返回 `pending_confirmation`。公开登录 schema 不接收云端设备码令牌，
logout 还要求原生宿主证明。现有 CLI 的 `/oauth/device/code`、`/oauth/token` 流程最终
通过私有宿主控制接口完成登录，不属于本次允许的接口范围。

因此助手明确报告失败，不伪造 OAuth 或注销成功。要满足完整连接器认证要求，需要 Runtime
公开设备授权、完成交接及可授权的注销契约。当前请在 Runtime 宿主登录并解锁，不得增加
私有路由、记忆 CLI 子进程或直接配置文件回退。技能 `skills/respire-memory/SKILL.md`
说明读取接口、证据规则、pending 存储及关闭的写守卫。
