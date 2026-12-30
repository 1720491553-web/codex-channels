# 本机操作指南

在 Codex 模型菜单选「模型 · 渠道」。同一会话切换渠道后，下一轮请求可能将历史上下文发给新的服务商。要隔离上下文，请新建会话。未选渠道、选项已下架或请求中断时，插件不会代选或重发。

## 查询和刷新

下列命令适用于 PowerShell 和 Python 3.11 以上版本。在配置了 CODEX_HOME 时使用该目录，否则使用用户主目录下的 .codex。

```powershell
$codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$s = Join-Path $codexHome 'skills/codex-channels/scripts'
python -B "$s/bridge.py" health --home "$codexHome"
python -B "$s/bridge.py" status --home "$codexHome"
python -B "$s/bridge.py" refresh --home "$codexHome"
python -B "$s/bridge.py" offline --home "$codexHome"
```

- `health` 检查服务与后台同步状态。`status` 查看在线目录、跳过的渠道和错误。`offline` 仅读本机快照。
- `refresh` 通知在线服务重取目录，稍后再查看状态。服务关闭时可用 `sync` 更新本机快照。同步只读取模型目录。
- 配置约每 3 秒检查一次，成功的目录约每 5 分钟更新一次，失败后约 90 秒重试。合法空列表会移除该渠道的所有选项。超时或目录不完整时会沿用上次清单。已打开的菜单可能有缓存。

## 添加渠道

在主配置的 `model_providers` 中增删渠道。每个渠道使用独立 ID、名称、HTTPS 地址、Responses 接口和专用密钥变量。渠道 ID 不能包含 `__via__`。默认读取 `/models`，也可指定同源的 `model_catalog_url`。变量名以 KEY 或 TOKEN 结尾，可带数字后缀。更换主机时请使用新的专用变量。Windows 支持读取用户环境变量。只在新进程中可见的变量可能需要重新加载 MCP。

## 升级和停用

升级前关闭客户端，保留原目录的 `.local` 和 `channel-router`，仅替换发布包中的文件。从旧版自动路由迁移时需要原始备份和模型模板。首次启用执行一次 `enable`，已启用手选版时无需重复安装。详见[安装说明](../README.md)。

停用时先关闭客户端，确认仍有直连渠道，再执行以下命令。重新加载 Codex 后检查默认渠道和模型。

```powershell
python -B "$s/install.py" rollback --home "$codexHome"
```

回滚保留后续增删的渠道。请勿直接覆盖为升级前的 `before-manual.toml`，其中可能含有旧版自动路由、已删除的渠道和私有凭据。不要公开配置、缓存、日志或备份。
