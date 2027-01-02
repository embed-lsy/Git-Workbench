<div align="center">

<img src="vscode-extension/media/icon.svg" width="80" alt="Git 工作台" />

# Git 工作台

**让多个 AI Agent 和你一起在同一个仓库里写代码，而不必互相踩到。**

Windows 本地 Git 客户端 · VS Code / Trae 扩展 · `git workbench` 命令行

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Version 0.5.0](https://img.shields.io/badge/version-0.5.0-brightgreen.svg)](CHANGELOG.md)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6.svg)](docs/install.md)

[快速开始](#快速开始) · [它解决什么](#它解决什么) · [与 dev-collaboration 的关系](#与-dev-collaboration-的关系) · [文档](#文档)

</div>

## 它解决什么

一个 Agent 写代码时，Git 就够了。等到几个 Agent 同时开工：谁在改哪些文件、哪次提交该算到谁头上、两个 worktree 碰到同一处代码，Git 本身都不回答——它只记录 author 和 committer，不记录「哪个 Agent 参与了」。

于是协作规则散落在提示词里，提交历史越来越难读，冲突往往要到合并时才被发现。

`dev-collaboration` skill 把这些规则写成了一份可执行的协作约定：工作模式、任务分支、独立 worktree、按文件登记、提交归属、外派提示词。**Git 工作台是这份约定的工具层**——把约定变成 Git 能执行、界面能看见、统计能回答的东西。

> Skill 规定「人和 Agent 应该怎么协作」，工作台让这套协作真的落在仓库里。

两者通过 `git workbench` 的命令行接口和一份归属协议对接，协议的唯一定义见 [归属元数据规范](docs/attribution.md)。

## 与 dev-collaboration 的关系

| 约定（skill） | 工作台提供的能力 |
| --- | --- |
| 读取当前身份与协作者配置 | `git workbench collaborators --json [--current]`；协作者名单本机共享，各项目可覆盖 |
| 每个 Agent 一个独立 worktree | 任务面板创建、分配、切换、清理 worktree，提前提示跨任务路径重叠 |
| 主工作区按文件登记，一个文件只属于一个 Agent | `git workbench claim`；登记带哈希校验和分支隔离，归属混杂时拒绝自动提交 |
| 提交写入 `Assisted-by`，作者仍是真人 | `git workbench commit -m "<说明>" --model <模型>`；提交图按协作者着色，统计按 Agent 聚合 |
| 交付前验收与审计 | `git workbench report`，导出 JSON 与 Markdown 归属审计报告 |

桌面端看状态和统计，编辑器扩展把同一份状态带到 VS Code / Trae 侧栏，命令行供 skill 和脚本调用——三者共用本机协作者配置与仓库 `.git/config`。

这个仓库自己也按这套约定开发：协作规则写在 [AGENTS.md](AGENTS.md)，贡献流程见 [贡献指南](CONTRIBUTING.md)。

## 功能亮点

- **多 worktree 任务面板** — 一个视图看清每个 Agent 的分支、改动、领先落后和待提交登记，冲突在动手前就提示。
- **归属清晰** — `Assisted-by` 写进提交说明，作者始终是你本人；提交图按协作者着色，旧提交可手动归类补录。
- **安全提交** — 按文件勾选提交、保留其他文件的暂存状态；写操作携带预期 HEAD，仓库状态变了就拒绝执行。
- **分支与提交图** — 本地与远程分支分色、标签、分叉与合并关系，节点右键可切换、合并、推送、设置上游和恢复历史版本。
- **统计与审计** — 每周柱状图、热力图、模块改动明细，以及可导出的归属审计报告。
- **编辑器扩展** — VS Code / Trae 侧栏提供任务、提交、设置三页，支持按身份提交、并排对比、远程操作和手动检查更新。
- **中英双语与本机配置** — 桌面端和扩展独立切换语言；最近项目、协作者、界面偏好保存在本机，不上传仓库数据。

## 快速开始

### Windows 发行包

从发布页下载并解压，运行 `GitWorkbench.exe`，保留整个 `GitWorkbench` 目录。把发行目录加入 PATH 后，同目录的 `git-workbench.exe` 就是给 skill 和脚本使用的命令行入口。

### 从源码运行

```powershell
python -m pip install -r requirements.txt
python -m git_workbench
```

也可以双击 `launch.cmd`。首次启动后点击 **打开仓库…** 选择本地仓库，或 **新建仓库…** 创建项目。

### 编辑器扩展

在 `vscode-extension` 目录执行 `npm install` 和 `npm run package:vsix`，再用 IDE 的「从 VSIX 安装…」安装生成的包。扩展通过 `git workbench serve` 侧车读取同一个仓库的状态，安装、侧车配置与设置页见 [编辑器扩展](docs/extension.md)。

完整的系统要求、Git 运行时选择和启动故障排查见 [安装与启动](docs/install.md)。

## 文档

| 想了解 | 看这里 |
| --- | --- |
| 安装、Git 运行时、启动排查 | [安装与启动](docs/install.md) |
| 界面操作与快捷键 | [用户指南](docs/user-guide.md) |
| VS Code / Trae 扩展 | [编辑器扩展](docs/extension.md) |
| `Assisted-by` 与 skill 协议 | [归属元数据规范](docs/attribution.md) |
| 开发、测试与打包 | [开发指南](docs/development.md) |
| 模块职责与数据流 | [架构说明](docs/architecture.md) |
| 发布前验收 | [手动验收清单](docs/acceptance.md) |
| 版本整理与发布 | [发布流程](docs/releasing.md) |
| 本机数据与隐私 | [隐私说明](docs/privacy.md) |
| 功能变化 | [更新日志](CHANGELOG.md) |

## 参与贡献

报告问题前先搜索已有 Issue，附上复现步骤和脱敏后的环境说明；提交代码前阅读 [贡献指南](CONTRIBUTING.md)，从独立任务分支开始，并运行自动化测试和相关验收项。

反馈时不要粘贴访问令牌、私人仓库地址、本机用户目录或未脱敏的截图。安全漏洞请按 [安全策略](SECURITY.md) 私密报告，社区交流遵守 [行为准则](CODE_OF_CONDUCT.md)。

## 许可证

[MIT License](LICENSE)。除非另有说明，贡献按同一许可证发布。
