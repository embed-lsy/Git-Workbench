# 编辑器扩展（Trae / VS Code）

编辑器扩展把 Git 工作台带进 Trae 和 VS Code，桌面端继续保留。两边共用同一套 Python 核心逻辑：`git_workbench` 负责 Git 访问、协作者归属、文件登记、worktree、统计和报告；桌面端和扩展都只是它的界面。

扩展只做 IDE 内置 Git 没有的能力：**多 worktree 任务面板与跨任务路径重叠提醒**。单仓库的状态、差异、暂存、提交、合并冲突处理、分支和远程操作都交给 IDE 内置 Git，不在扩展里重复实现。

## 当前功能

- 活动栏新增 **Git 工作台** 入口，Webview 列出主工作区和所有已注册 worktree 任务。
- 每个任务卡片显示：
  - 主工作区或 Agent 模块名称、本地分支、最近提交
  - 未提交变更数、领先/落后基线提交数
  - 主工作区中已登记给 Agent、等待提交的文件数
  - 对应工作树的完整路径
- **跨任务路径重叠提醒**：以任务各自的 `merge-base` 为基准，比较两个任务“已提交改动 + 未提交改动”涉及的路径，列出重叠路径和对方任务名称。点击重叠路径可以直接打开对应工作树中的文件。
- 非主工作树提供 **打开工作树**，用 IDE 的打开文件夹能力在新窗口打开该工作树目录。
- 当前工作树正在发生 Git 冲突时显示状态提示，冲突处理仍在 IDE 内置 Git 的 SCM 和合并编辑器中完成。
- 工作树目录缺失、任务读取错误和侧车失败都会显示错误提示。
- 视图可见时每 20 秒刷新一次任务数据；内置 Git 仓库状态变化也会触发去抖刷新，也可以手动点击 **刷新**。视图隐藏时停止定时刷新。

扩展不提供以下功能（由 IDE 内置 Git 负责）：

- 单仓库变更列表、暂存/取消暂存、提交和分支操作
- 合并冲突编辑、标记已解决、完成合并和取消合并
- 远程 fetch / pull / push
- 提交图和提交历史

## 安装

扩展以 `.vsix` 本地包形式提供，不发布到扩展市场。在 `vscode-extension` 目录执行 `npm install` 和 `npm run package:vsix` 后，使用 IDE 的“从 VSIX 安装…”或命令行安装生成的 `git-workbench-0.2.0.vsix`。

- VS Code：`code --install-extension vscode-extension/git-workbench-0.2.0.vsix`
- Trae：使用“扩展 → 从 VSIX 安装…”选择同一份 VSIX；安装后打开仓库，在活动栏点击 **Git 工作台**。如果之前装过 `0.1.0`，升级到 `0.2.0` 后确认旧版本没有同时启用。

## 侧车服务配置

扩展通过本机子进程启动 Python 侧车服务（`git_workbench.serve`），以 JSON 行协议请求任务数据和操作，不额外开放网络端口。扩展只和本机侧车通信，不上传仓库数据。

侧车启动命令按以下顺序选择：

1. 设置项 `gitWorkBench.backendCommand` 中配置的命令（推荐填写发行包中的 `git-workbench.exe serve` 或 `git-workbench serve`）。
2. 自动查找 `PATH` 中的 `git-workbench.exe` / `git-workbench`。
3. 回退到 `gitWorkBench.pythonPath` 加上 `-m git_workbench.serve`（需要当前仓库根目录可以导入 `git_workbench`，适合开发调试）。

侧车运行日志在 **输出 → Git 工作台** 中查看。修改配置后扩展会自动重启侧车并刷新。

侧车协议版本为 `2`，方法包括：

- `hello`：返回协议版本。
- `open { path }`：打开仓库并返回任务面板数据。
- `tasks`：重新读取当前仓库的多 worktree 任务数据。

## 桌面端外部编辑器

桌面端合并产生冲突时，操作栏提供 **用外部编辑器打开…** 按钮，只对当前选中的冲突文件可用：

- 自动列出本机检测到的 VS Code、Trae CN，以及 **系统默认程序**。
- 支持配置自定义命令，使用 `{file}` 表示文件路径、`{root}` 表示仓库根目录；不写占位符时自动追加文件路径。
- 每次点击都弹出菜单，由用户选择打开方式；自定义命令保存在应用级设置 `app/externalEditorCommand` 中。

在 IDE 中解决冲突并保存后，回到工作台点击 **标记已解决** 即可继续合并。

## 构建与开发

前端使用 TypeScript + Vite 原生 DOM/CSS，扩展宿主使用 TypeScript 编译到 CommonJS：

```powershell
cd vscode-extension
npm install
npm run typecheck
npm run build
npm run package:vsix
```

目录职责：

- `git_workbench/serve.py`：侧车服务和 JSON 行协议，复用 `worktrees` 的任务状态、跨任务冲突检测和 `claims` 的待提交统计。
- `git_workbench/external_editor.py`：桌面端外部编辑器检测、自定义命令解析和启动。
- `vscode-extension/src/extension.ts`：扩展激活、Webview 视图、消息分发、打开任务文件/工作树、定时刷新和内置 Git 状态监听。
- `vscode-extension/src/backend.ts`：启动侧车、请求超时、日志转发和进程生命周期管理。
- `vscode-extension/src/protocol.ts`：扩展宿主与 Webview 共享的消息类型。
- `vscode-extension/src/webview/`：Webview 页面逻辑和样式。

扩展和桌面端修改后都应重新运行相关测试；界面变化需要实际启动检查，Git 写操作使用独立测试仓库验证。
