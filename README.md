# respire × WorkBuddy

本插件通过 Runtime `/mcp` 和 `/v1/*` 为 WorkBuddy 提供记忆能力，迁移跟踪
[respire#221](https://github.com/risense-ai/respire/issues/221)。需要 Python 3.10+
和已运行的 Respire Runtime；不会安装或启动记忆 CLI，也不需要 npm 包。

## 安装

仓根是 WorkBuddy 市场，`plugins/respire` 是钩子插件。安装脚本调用 WorkBuddy
自带的 `codebuddy` 工具；非标准安装位置可设置 `CODEBUDDY_BIN`。

```sh
bash install.sh
bash install.sh --github
bash install.sh --uninstall
```

连接器是独立包，名为 `respire-connector`，避免与钩子插件重名：

```sh
python3 connector/install_local.py
python3 connector/install_local.py --uninstall
```

连接器安装器先检查真实账户状态，再备份 WorkBuddy 注册表并更新缓存、市场卡片和启用态。
包根目录包含 MCP 配置，并携带独立 Python 助手及 Runtime 客户端。安装后完全退出并重开
WorkBuddy。官方市场刷新可能覆盖本地镜像，届时重跑安装器。

## Runtime 连接

先在 Runtime 宿主应用中登录并解锁。连接器直连 `http://127.0.0.1:15169/mcp`，
Bearer 头使用 WorkBuddy 进程环境中的 `RSRS_RPC_TOKEN`。不要把令牌写进源码或聊天。
若部署端口不同，调整部署包中的 `mcp.json`。

钩子使用 vendored RuntimeClient：按 `RSRS_DATA_DIR`（默认 `~/.rsrs`）查找
`runtime/endpoint.json`，通过 `/v1/health` 验证身份，并按共享客户端契约读取 Runtime
令牌。客户端原样来自 `respire/packages/plugin-runtime-clients/py/respire_runtime.py`，
没有旧传输或配置文件回退。

## 钩子行为与写权限

| 事件 | 行为 |
| --- | --- |
| SessionStart | 注入政策，读取 Runtime 账户及条目数量 |
| UserPromptSubmit | 通过 `/v1/memories/recall` 注入标题，正文按需读取 |
| 显式存储前缀 | 返回 pending，不写库，不执行事实中描述的任务 |
| PreToolUse | 拒绝 remember/update/attach/extract/forget/restore，以及全部 Shell 执行 |
| Stop | 每请求至多提醒一次存储审查，不查询或写入记忆 |

钩子无法把原生写工具或任意 Shell 程序绑定到确定的账户、记忆库和 generation，因此写守卫
保持关闭。**启用此守卫会阻止全部 Shell 执行，包括与记忆无关的终端操作**；读取工具仍可用。
需要写入时在 Runtime 宿主中完成，不得换接口绕过拒绝。`enabled` 只控制读取钩子及提醒，
不会关闭写守卫。

读取失败会报告 Runtime 不可用，并放行用户主任务；写守卫出错则返回 deny。
疑似凭据在发现端点和召回前被拒绝，但检测属于启发式检查，不能替代用户移除秘密。
`/nomem` 只跳过本轮召回；内部 `skip_prefixes` 不会重新武装 Stop 锁。

本地配置使用 `hooks/respire.config.json`，相邻 example 列出支持项：`enabled`、
`session_rules`、`recall_threshold`、`recall_limit`、`min_prompt_chars`、`budget_chars`、
`store_nudge_every`、`log`、`skip_prefixes`。日志和轮次状态使用 `RESPITE_DATA` 或
`CODEBUDDY_PLUGIN_DATA`，也可通过现有环境变量分别指定路径。

## 认证尚有上游阻塞

Python 助手提供 version、check、status、auth、logout 动作。只有账户已登录、没有待确认
事务且 `/v1/status/light` 可读时才输出 `User PASS`；连接成功不等于获得写权限。

所检查 Runtime 的公开浏览器登录路由仅返回 `pending_confirmation`，没有设备码 URL 或令牌
交接接口；logout 还要求本插件无法提供的原生宿主证明。因此当前 Runtime 上的 auth/logout
会明确失败，需要用户在 Runtime 宿主完成。完整设备码 OAuth 仍依赖公开接口补齐，不能宣称
本轮已实现。详见 [连接器文档](connector/README.md) 和两个记忆技能。

## 检查与发布

```sh
python3 connector/validate_connector.py
python3 connector/validate_connector.py --offline
python3 plugins/respire/scripts/validate_plugin.py
python3 -m unittest discover -s plugins/respire/tests -p 'test_*.py' -v
bash plugins/respire/tests/test_hooks.sh
```

连接器全检会执行真实的只读 status 探活。离线检查和 Python 测试使用回环 HTTP fixture
和临时目录，不能证明真实 OAuth 或 WorkBuddy GUI 已验收。Shell 入口运行同一套隔离测试，
不再提供真实写库探针。

CI 保留 Linux/Windows/macOS 矩阵及精确 tag/SHA 发布规则。引用 Runtime 客户端的钩子必须
携带 vendored 模块和认证助手；发布包只归档已提交源码。本地验证不包含提交或发布。

许可证：MIT，详见 [LICENSE](LICENSE)。
