# Codex Channels · 手选 API 渠道

在 Codex 原生模型菜单里直接选择 **模型 · 渠道**。首次启用后重新加载一次 Codex，以后切换列表里的已有选项无需重启。插件自动同步模型目录。请求失败时，由你决定是否重试或换渠道。

[下载插件 ZIP](https://github.com/1720491553-web/codex-channels/releases/download/v3.0.0/codex-channels-v3.0.0.zip) · [发布记录](https://github.com/1720491553-web/codex-channels/releases) · [运行脚本](scripts/) · [MIT 许可](LICENSE)

## 选中哪一行，请求就发到哪一个渠道

假设两个渠道都提供 Example Pro，只有渠道 B 提供 Example Mini。菜单会显示以下三个选项。

| 模型菜单中的选项 | 发送到 | 上游收到的模型 ID |
| --- | --- | --- |
| Example Pro · 渠道 A | 渠道 A | `example-pro` |
| Example Pro · 渠道 B | 渠道 B | `example-pro` |
| Example Mini · 渠道 B | 渠道 B | `example-mini` |

如果渠道 A 下架 Example Pro，下次成功同步后只移除第一行。即使旧菜单里还看得到它，插件也会在发送前拦截。如果目录超时，插件会保留上次清单并标记过期。

> **切换渠道前请注意**　同一会话的下一轮请求可能包含之前的对话、文件内容、工具结果和会话标识。只选择你信任的服务商。希望隔离历史上下文时，请先新建会话。

## 安装前检查

这是一个第三方 Codex 技能，包含本机 MCP 服务和 HTTP 适配器。已在 Windows 与 Codex CLI 0.180.0 上验证。运行时使用 Python 3.11 或更高版本的标准库。其他客户端和版本的菜单、缓存行为可能不同。

- 已有可用的自定义渠道。主配置 `config.toml` 顶层包含 `model`、`model_provider` 和 `model_catalog_json`。其中 `model_provider` 指向已有的自定义渠道，`model_catalog_json` 指向包含非空 `models` 数组的本机模型模板文件，建议使用绝对路径。
- 客户端支持并启用了 API 模型发现，`[features]` 下的 `api_key_model_discovery` 未设为 `false`。如果只有默认登录配置或没有模板文件，请先完成这些准备再安装。
- 每个渠道提供 HTTPS Responses 接口及模型目录。请为各渠道单独设置密钥环境变量。变量名以 `KEY` 或 `TOKEN` 结尾，可带数字后缀。使用额外鉴权头、查询参数或仅支持 Chat Completions 的渠道会被跳过。

以下片段只展示渠道字段。域名和模型均为虚构示例，请使用自己的可信地址和环境变量名，保留主配置中的其他设置。

```toml
[model_providers.alpha]
name = "渠道 A"
base_url = "https://alpha.example.invalid/v1"
wire_api = "responses"
env_key = "ALPHA_API_KEY"

[model_providers.beta]
name = "渠道 B"
base_url = "https://beta.example.invalid/v1"
wire_api = "responses"
env_key = "BETA_API_KEY"
```

## 首次启用

1. 保存工作，关闭 Codex 客户端，在单独的 PowerShell 窗口中操作。先在本机妥善备份配置。
2. 从 [Releases](https://github.com/1720491553-web/codex-channels/releases) 下载 `codex-channels-v3.0.0.zip`，在下载目录中执行下列命令。已有同名安装目录时请先查看[升级说明](references/local.md)，保留私有数据。

```powershell
$codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$skills = Join-Path $codexHome 'skills'
$scripts = Join-Path $skills 'codex-channels/scripts'
python --version
Expand-Archive -LiteralPath './codex-channels-v3.0.0.zip' -DestinationPath $skills -ErrorAction Stop
python -B "$scripts/install.py" enable --home "$codexHome"
```

3. 重新打开 Codex，新建会话，在模型菜单中选中完整的「模型 · 渠道」。安装时会优先匹配原渠道和模型。如果只有其他一个渠道列出了该模型，安装脚本可能将它设为初始选项。**首次发送前请确认渠道名称**。

安装脚本会备份原配置，写入 `codex_picker` 本机提供商及同名 MCP 服务，改用本机动态目录，并记录 Python 和脚本路径。启用后请保留安装目录和原始模型模板。

## 目录怎么更新

| 事件 | 插件的处理 |
| --- | --- |
| 在主配置增删渠道 | 运行中约每 3 秒检查一次，更新可用渠道与 MCP 环境变量名 |
| 渠道更新模型 | 正常情况下约每 5 分钟读取一次目录。新模型使用本机模板，确认下架的选项会移除 |
| 目录为空、超时或损坏 | 合法空列表会清空该渠道。超时、格式错误或分页未完成时保留旧列表，约 90 秒后重试 |
| 发送失败、限流或输出中断 | 停止本次请求，不自动换渠道、不重放、不调整推理等级 |

目录同步只读取模型清单，不发送测试对话。目录中列出模型并不保证实际推理、工具调用或所有推理等级均可用。已打开的菜单可能暂时显示客户端缓存。

## 实现方式

1. [安装脚本](scripts/install.py) 把 Codex 的服务入口固定在本机。Codex 通过标准输入输出启动 [MCP 服务](scripts/bridge.py)，后者仅在 `127.0.0.1` 监听 HTTP 请求，并校验随机生成的本机令牌。
2. [目录管理器](scripts/native.py) 从主配置的 `model_providers` 读取兼容渠道，通过 `/models` 或同源 `model_catalog_url` 获取清单。它为每个组合生成独立 ID，例如 `example-pro__via__alpha`，并通过 `ETag` 和 `x-models-etag` 提示客户端刷新。远端目录中的提示词不会导入本机模板。
3. [请求转发器](scripts/route.py) 对照当前目录校验所选组合，将本机 ID 还原为上游模型 ID，使用选定渠道的密钥发送一次请求。未选渠道、渠道已删除、模型已下架时停止转发。

## 查看状态与停用

可以在 Codex 中输入 `$codex-channels 查看各渠道列出的模型和最近同步状态`，也可以在上面的 PowerShell 窗口执行以下命令。

```powershell
python -B "$scripts/bridge.py" health  --home "$codexHome"
python -B "$scripts/bridge.py" status  --home "$codexHome"
python -B "$scripts/bridge.py" refresh --home "$codexHome"
python -B "$scripts/bridge.py" offline --home "$codexHome"
```

`refresh` 将刷新请求加入队列。稍后用 `status` 查看各渠道的同步时间、错误和跳过原因。`offline` 仅读取本机快照。首次菜单为空时，新建会话使 MCP 启动后再打开菜单。仅在新进程中可见的环境变量可能需要重新加载 MCP。

停用前先关闭 Codex，确认仍有可用的直连渠道，然后执行以下命令并重新打开客户端。

```powershell
python -B "$scripts/install.py" rollback --home "$codexHome"
```

回滚会恢复直连并保留后续增删的渠道。请核实恢复后的默认渠道和模型。更多说明见[本机操作指南](references/local.md)。

## 本机数据与测试

配置备份可能含有凭据。运行目录 `channel-router/` 或旧安装中的 `.local/channel-router/manual/` 保存目录快照、渠道和模型标识、最近的请求状态等信息。不要上传这些目录、配置原文或未经脱敏的诊断输出。提交问题时请用虚构渠道和模型复现。

在源码仓库根目录运行 `python -B -m unittest discover -s tests -v`。测试使用临时配置和模拟渠道，不需要真实密钥或付费请求。

本项目使用 [MIT License](LICENSE)。
