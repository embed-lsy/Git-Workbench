# Git 工作台

Git 工作台（Git Workbench）是一个面向 Windows 的本地 Git 桌面客户端，用于查看仓库状态、提交历史、协作者活动和远程操作。它同时关注人与 Agent 混合协作的场景，可以区分不同 Agent 的提交，维护本机共享的协作者名单，并在统计页按周、协作者和模块查看提交分布。

项目目前处于早期开发阶段，界面和功能仍会持续调整。欢迎通过 Issue 和 Pull Request 参与改进。

## 功能亮点

- **本地 Git 工作区** 查看文件状态和差异，按文件选择并提交，保留其他文件的暂存状态。
- **自动身份与 Agent 协作** 独立 worktree 自动归属唯一 Agent，主工作区按文件登记自动写入 `Assisted-by: <显示名>:<模型>`，作者保持本人，并按协作者为提交图节点着色。
- **多 worktree 任务面板** 在侧边栏查看各 Agent、模块、分支、改动、领先落后、最近提交和待提交登记，支持创建、切换、改派、清理及路径冲突提醒。
- **命令行入口** `git workbench collaborators` 读取本机身份和当前 worktree 归属，`git workbench claim` 登记文件，`git workbench commit` 提交已暂存文件并自动归属，`git workbench report` 导出审计报告。
- **分支与提交图** 显示本地分支、标签、分叉和合并关系，支持切换、合并、删除分支及恢复历史版本。
- **统计视图** 每周提交柱状图与热力图并排展示，下方集中显示模块改动和普通提交明细。
- **远程仓库操作** 配置多个远程、选择项目级推送目标，执行拉取和推送。
- **桌面体验** 资源管理器、语法着色、自动刷新、开机动画、页面过渡和操作音效。
- **编辑器扩展** Trae / VS Code 扩展在侧栏保留多 worktree 任务状态和跨任务路径重叠提醒，并新增按桌面端配色的提交图、提交文件并排对比、按身份提交、提交节点右键安全回退/分支操作/本机归类和打开桌面客户端；合并冲突编辑和远程操作仍交给 IDE 内置 Git 或桌面端，桌面端冲突也支持选择外部编辑器打开。
- **界面语言** 桌面端在 **设置 → 启动 → 语言** 切换简体中文 / English（重启后生效），编辑器扩展用 `gitWorkBench.language` 设置切换；默认跟随系统 / IDE 语言。
- **本机配置** 最近项目、协作者名单、手动归类、界面偏好和语言偏好保存在当前用户的 Qt 设置中。

## 快速开始

### 使用 Windows 发行包

从项目发布页下载并解压 Windows 发行包，运行 `GitWorkbench.exe`。请保留 `GitWorkbench` 目录及其中附带的运行库。若发行包自带 Git，工作台会优先使用随包 Git。否则使用系统 PATH 中的 Git for Windows。

把发行目录加入 PATH 后，还可以使用同目录中的 `git-workbench.exe`。它与窗口程序共用协作者配置，供 Agent 和命令行调用。

更多说明见 [安装与启动](docs/install.md)。

### 从源码运行

准备 Git for Windows 和 Python，然后在仓库根目录执行下面的命令。

```powershell
python -m pip install -r requirements.txt
python -m git_workbench
```

也可以双击 `launch.cmd`。首次启动后点击 **打开仓库…** 选择本地仓库，或点击 **新建仓库…** 创建项目。

当前验证基线为 Git 2.52、Python 3.13 和 PySide6 6.10。

## 文档

| 文档 | 内容 |
| --- | --- |
| [安装与启动](docs/install.md) | 发行包、源码运行、Git 运行时选择 |
| [用户指南](docs/user-guide.md) | 工作区、提交图、协作者、统计、远程操作和设置 |
| [编辑器扩展](docs/extension.md) | Trae / VS Code 扩展安装、侧车配置、多 worktree 任务面板、提交图与对比、身份提交、节点右键操作和桌面端外部编辑器 |
| [归属元数据规范](docs/attribution.md) | `Assisted-by` 格式、识别顺序、未标记补录、统计口径、审计报告和 skill 协议 |
| [开发指南](docs/development.md) | 环境准备、测试、分支协作和桌面打包 |
| [架构说明](docs/architecture.md) | 模块职责、数据流、后台任务和安全边界 |
| [手动验收清单](docs/acceptance.md) | 发布前需要覆盖的界面与 Git 操作 |
| [发布流程](docs/releasing.md) | 版本整理、构建、检查和发布步骤 |
| [隐私说明](docs/privacy.md) | 本机保存的数据、Git 凭据和对外分享注意事项 |
| [贡献指南](CONTRIBUTING.md) | 问题反馈、功能建议、开发流程和 PR 要求 |
| [安全策略](SECURITY.md) | 漏洞的私密报告方式和支持范围 |
| [行为准则](CODE_OF_CONDUCT.md) | 社区交流与协作规范 |
| [更新日志](CHANGELOG.md) | 面向用户的功能变化 |

## 参与贡献

报告问题前请先搜索已有 Issue，并提供复现步骤、预期结果、实际结果和去除敏感信息后的环境说明。提交代码前请阅读 [贡献指南](CONTRIBUTING.md)，从独立分支开始工作，并运行自动化测试和相关的手动验收步骤。

反馈问题时不要粘贴访问令牌、密码、私人仓库地址、本机用户目录或未脱敏的截图。安全漏洞请按照 [安全策略](SECURITY.md) 私密报告。

## 许可证

本项目采用 [MIT License](LICENSE)。除非另有明确说明，提交的贡献将按同一许可证发布。
