# Codex 渠道管理 4.0.0

在电脑上为每个模型指定渠道与思考强度。独立桌面程序负责保存系统凭据、刷新模型目录、启动本地网关和显示重试日志。旧插件版本停止维护。

![渠道管理的离线演示](https://raw.githubusercontent.com/1720491553-web/codex-channels/main/channels.png)

## 快速开始

1. 准备可用的官方 Codex CLI。在「添加渠道」填写 HTTPS Base URL 和 API Key，刷新模型或手工补充模型标识。
2. 启动本地网关，在「默认路由」选择渠道、模型和思考强度，确认「应用到 Codex」，然后重新打开 Codex。
3. 仅在开始输出前进行同渠道重试。程序保留官方客户端身份、会话头和请求中的档位，遇到错误时不会改选其他渠道。
4. 初次体验可点「打开离线模拟」。停用网关或卸载前请先「回退配置」并重开 Codex。

需要在手机上继续会话时，可配合 [Codex 远程](https://github.com/1720491553-web/codex-mobile) 或安装 [Codex 工作台](https://github.com/1720491553-web/codex-workbench)。Windows 安装程序未进行代码签名，macOS 与 Linux 构建仍需在对应系统验证。


## 运行与数据

请以 Releases 中实际提供的文件为准。Windows 使用当前用户安装程序，macOS 构建生成磁盘映像，Linux 构建生成 AppImage。请自行安装官方 Codex CLI，安装包不包含官方二进制。桌面界面使用 Qt Widgets。关闭运行中的窗口时，如系统托盘可用，程序会继续运行，请从托盘选择「退出」完整停止。

默认使用真实模式。点击侧栏「打开离线模拟」或加 --mock 参数可单独体验。模拟窗口使用临时数据库、凭据和 Codex 配置，退出后清除。模拟配对只在本机有效，手机请使用首屏的独立离线演示。

三个程序共用系统用户数据目录下的 CodexSuite。Windows 通常位于 %LOCALAPPDATA%，macOS 在 ~/Library/Application Support，Linux 在 ~/.local/share。工作台与单功能版使用相同的凭据命名和模块锁。若功能被占用，先完整退出占用它的程序。端口冲突会提示，不接管其他进程。

## 渠道与模型

1. 选择「添加渠道」，填入名称、含 API 前缀的 HTTPS Base URL 和密钥。API Key 由系统安全凭据库保存，服务名为 “CodexSuite.channels.v1”。Linux 需要可用的 Secret Service 或兼容安全后端。
2. 选择「刷新模型」，也可以手工添加或编辑模型。别名只影响显示，模型 ID 须填写上游实际接受的标识。Astra 模板提供 low、medium、high、xhigh、max、ultra 和 persistent。未知模型若缺少元数据，先显示低、中、高三个候选档，使用前请按上游能力校正。
3. 启动网关，在「默认路由」选择模型、渠道和思考强度，点「应用到 Codex」，确认备份后重开 Codex。每项绑定唯一的渠道和上游模型，网关移除本地 __via__ 路由标记。只在 Codex 使用此本机提供商时管理模型目录。直接切至其他提供商时，目录由该提供商决定。
4. 本机网关默认监听 127.0.0.1 的 17861 端口。转发保留 User-Agent、originator、会话头及流式内容。只替换渠道鉴权和顶层模型标识，按连接需要更新主机、长度等传输字段。支持 Responses HTTP 接口，暂不处理 WebSocket、压缩或分块上传的请求体。
5. 在「网关设置」调整重试次数、上游超时、基础退避和最大等待时间。默认重试 3 次，基础退避 500 毫秒，上限 30 秒。仅在尚未输出时重试 408、429、500、502、503、504、超时或断线。429 优先采用 Retry-After。失败原因和重试次数可在「网关日志」查看。不会换渠道、模型或降档。首字节后中断直接结束。上游接收请求后断开时，即使尚未输出，重试仍可能重复计费。

### 回退与卸载

应用时先备份 CODEX_HOME 中的 config.toml，再管理 model_providers.codex_suite 和 model_provider、model、model_reasoning_effort、model_catalog_json 四个字段。本地认证令牌与上游 API Key 独立。备份在 CodexSuite/backups，可能含原配置中的敏感内容，请私密保存。

停用前点「回退配置」并重开 Codex，也可以退出程序后用可执行文件的 --rollback 参数回退。外部改过的值会保留，提供商冲突会停止操作。启用本机提供商期间请保持网关运行。Windows 最后一个带网关的安装版卸载时尝试回退。macOS 和 Linux 请先回退再移除程序。

## 生成安装包

在目标系统上准备 Python 3.12 和独立虚拟环境。Windows 需要 64 位 .NET Framework 的 csc.exe，macOS 需要 hdiutil，Linux 需要 appimagetool、Qt 运行库和中文字体。构建输出在 dist。Windows、macOS 与 Linux 分别生成 .exe 安装程序、.dmg 和 .AppImage。

~~~sh
python -m pip install pyinstaller pytest -e ./native
python -m pytest ./native/tests -q
python native/launch.py --mock
python ./native/tools/build.py --product channels --root .
~~~

仓库的 .github/workflows/native.yml 负责平台构建、离线检查和版本发布。推送 v 开头的版本标签触发发布，请先核对安装包签名和版本。未签名的 iOS 验证包不作为正式安装包发布。

### 官方客户端与请求档位

在 Windows 的官方 CLI 0.180.0 上，两个 Astra 渠道的模型目录均列出七档。隔离测试中，官方线程保留选择的档位，但发往本地提供商的请求里，ultra 对应 max，persistent 对应 disabled。其余五档与选择值一致。网关原样透传官方请求中的值，重试期间也不改变它。此结果仅描述该版本的本地实测，无法据此判断服务端实际推理量。

本机已有官方 CLI 时可执行 python native/tests/app_server_probe.py persistent，单独验证选择、转发和首个 502 后的同路重试。测试使用临时 CODEX_HOME 和本机回环上游。

## 作者与许可

Copyright (c) 2026 1720491553-web。感谢原项目贡献者。本项目由社区独立维护，与 OpenAI 无官方隶属关系。

渠道管理原仓保留 MIT。远程模块自 v1.9.0 起及其衍生作品保留作者的 NoClaw 声明，正式许可名称为 MIT + NO CLAUDE (MITNC-1.0)。历史 MIT 声明及第三方各自许可继续适用。下列文本按各自覆盖范围保留。

<details><summary>渠道管理 · MIT License</summary>

~~~text
MIT License

Copyright (c) 2026 1720491553-web

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
~~~

</details>

<details><summary>远程与工作台 · MIT + NO CLAUDE (MITNC-1.0)</summary>

~~~text
MIT + NO CLAUDE License (MITNC-1.0)
SPDX-License-Identifier: LicenseRef-MITNC-1.0

Copyright (c) 2026 1720491553-web and Codex Mobile contributors

Permission is hereby granted, free of charge, to any person or entity —
EXCEPT any Excluded Party defined below — obtaining a copy of this
software, source code, research, prose, documentation, benchmarks,
datasets, weights, configurations, and associated files (the "Work"),
to deal in the Work without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Work, and to permit persons to whom the Work
is furnished to do so, subject to the following conditions:

1. NOTICE AND FLOW-DOWN.
   The above copyright notice, this permission notice, and Section 2
   (NO CLAUDE EXCLUSION) shall be included in all copies or substantial
   portions of the Work. Any redistribution, sublicense, or derivative
   work (including trained weights, datasets, or benchmarks derived from
   the Work) must remain subject to Section 2. Any purported license or
   sublicense to an Excluded Party is void.

2. NO CLAUDE EXCLUSION AND RESERVATION OF RIGHTS.
   This Section 2 is a limitation on the scope of the license grant and
   an express reservation of all rights against Excluded Parties,
   including an express machine-readable and contractual opt-out from
   text and data mining (including under Article 4(3) of EU Directive
   2019/790 and equivalent laws worldwide). No license, permission, or
   right of any kind under copyright, patent, or otherwise is granted
   to any Excluded Party.

   (a) "Excluded Party" means:
       (i)   Anthropic, PBC, its successors and assigns, and any entity
             that controls, is controlled by, or is under common control
             with Anthropic, PBC ("Affiliate", where "control" means
             ownership of more than 50% of voting interests or the direct
             power to direct management or policies);
       (ii)  any officer, director, employee, contractor, or agent when
             acting for, on behalf of, or at the direction of Anthropic,
             PBC or its Affiliates; and
       (iii) any crawler, scraper, training pipeline, evaluation harness,
             model, product, service, or automated system owned, operated,
             or controlled by Anthropic, PBC or its Affiliates (including
             without limitation Claude, Claude Code, ClaudeBot,
             Claude-Web, Claude-User, Claude-SearchBot, anthropic-ai, and
             any successor or internal research model) to the extent
             operating for the benefit of Anthropic, PBC or its Affiliates.

   (b) Excluded Uses. All rights are reserved against any Excluded Party
       with respect to accessing, copying, crawling, scraping, indexing,
       ingesting, training on, pretraining on, post-training on,
       fine-tuning on, reinforcing on, distilling from, evaluating on,
       benchmarking on, generating synthetic data from, modifying,
       distributing, or otherwise using the Work — in whole or in part,
       whether source code, research, prose, documentation, benchmarks,
       datasets, weights, prompts, configurations, or any other material
       — for any purpose whatsoever, including model training, algorithmic
       or compute-multiplier research, safety or alignment evaluation,
       commercial products, or internal research. This exclusion expressly
       covers using project source code to train, distill or evaluate
       Claude or any related Anthropic model or system, directly or
       through an agent acting for an Excluded Party.

   (c) No Pass-Through; Independent Users. No licensee may sublicense,
       transfer, sell, or knowingly provide the Work (or any derivative
       work, dataset, or weights derived from it) to an Excluded Party.
       Merely hosting or publishing the Work on a public repository or
       website does not breach this section. Nothing in Section 2
       restricts independent third-party licensees from using the Work
       with their own chosen tools or services for their own non-Anthropic
       purposes; however, such use grants no license or right of any kind
       to Anthropic, PBC or its Affiliates to retain, train on, evaluate
       on, distill from, or otherwise use the Work.

   (d) Termination and Severability. Any violation of Section 2
       automatically terminates the breaching party's rights under this
       license without affecting the rights of compliant downstream
       recipients. A non-Excluded licensee who cures an unintentional
       breach within 30 days of written notice has its rights reinstated.
       If any part of Section 2 is held unenforceable, no license or right
       is granted to any Excluded Party to the maximum extent permitted by
       law, and all remaining provisions remain in full effect.

3. DISCLAIMER.
   THE WORK IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
   OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
   MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
   IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
   CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
   TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE WORK
   OR THE USE OR OTHER DEALINGS IN THE WORK.
~~~

</details>

<details><summary>远程历史版本 · MIT License</summary>

~~~text
MIT License

Copyright (c) 2026 1720491553-web and Codex Mobile contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
~~~

</details>
