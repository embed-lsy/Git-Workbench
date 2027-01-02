# 开发指南

## 环境准备

推荐使用 Windows、Git for Windows 和 Python 3.13。项目运行依赖声明在 `requirements.txt` 中，桌面打包依赖声明在 `requirements-dev.txt` 中。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

安装开发依赖时会同时安装 PySide6、Pygments 和 PyInstaller。

## 启动和测试

运行应用。

```powershell
python -m git_workbench
```

也可以传入仓库目录，便于调试特定项目。

```powershell
python -m git_workbench "path/to/repository"
```

运行全部自动化测试。

```powershell
python -m unittest discover -s tests -v
```

当前测试基线为 124 项。Git 操作用例在系统临时目录创建独立仓库，界面用例使用测试数据和临时配置。真实仓库验证应使用专门的测试仓库，不要指向正在工作的项目。

测试文件按职责划分如下。

| 文件 | 覆盖范围 |
| --- | --- |
| `tests/test_gitrepo.py` | Git 启动环境、仓库读取、提交、分支、合并、恢复、增量历史、引用缓存和增量统计 |
| `tests/test_project_sync.py` | 新建和初始化仓库、拉取与远程同步 |
| `tests/test_push.py` | 推送选择、输出脱敏和错误处理 |
| `tests/test_activity.py` | 协作者归类、`Assisted-by` 解析、共同提交和未标记统计、周范围与模块聚合 |
| `tests/test_report.py` | 审计报告数据、Markdown 渲染、文件导出和归类表校验 |
| `tests/test_ui.py` | 主窗口流程、设置、页面布局、未标记筛选、报告导出、刷新控制和外部编辑器入口 |
| `tests/test_boot.py` | 开机动画状态和偏好判断 |
| `tests/test_collaboration_upgrade.py` | 结构化身份、正式邮箱迁移、文件登记、worktree、命令行入口和自动归属提交 |
| `tests/test_serve.py` | 编辑器扩展侧车协议、多 worktree 任务、跨任务路径重叠、待提交登记、提交图配色与协作者归属、变更文件和前后内容校验、身份提交、提交节点安全回退与分支操作、本机归类持久化、清理登记和命令行 `serve` 入口 |
| `tests/test_external_editor.py` | 外部编辑器检测、自定义命令占位符和启动失败处理 |
| `tests/test_updates.py` | 发布版本比较、检查频率与到期判断、发布源回退、未发布版本和无效响应处理 |

## 分支协作

本项目采用独立任务分支和小步验收的方式工作。

1. 开始前查看当前分支、工作区和最近提交，保留用户已有改动。
2. 从项目默认分支创建独立任务分支，例如 `feature/...`、`fix/...` 或 `docs/...`。
3. 先明确影响范围和验收标准，再修改代码或文档。
4. 界面变化需要实际启动检查。Git 写操作需要在独立测试仓库验证。
5. 提交前检查差异，运行自动化测试和 [手动验收清单](acceptance.md) 的相关项目。
6. 未经明确授权，不提交、推送、合并或改写共享历史。

内部自动化协作者还应遵守根目录的 [AGENTS.md](../AGENTS.md)。

## 修改代码时

- 先阅读 [架构说明](architecture.md)，确认改动应落在 Git 访问层、协作者逻辑、统计聚合还是界面层。
- 复用现有数据模型和 Git 调用，避免在界面线程直接执行阻塞式 Git 操作。
- 涉及 Git 写操作时，继续使用预期 HEAD 或工作区检查，避免覆盖并发变化。
- 涉及远程输出时，确认凭据脱敏逻辑仍然生效。
- 涉及旧版协作者配置时，保留解码迁移路径和各项目独立的手动归类。
- 涉及界面时，保持系统关闭动画效果后的降级行为。

## 文档维护

- 用户操作变化更新 [用户指南](user-guide.md)。
- 模块边界、数据流或配置格式变化更新 [架构说明](architecture.md)。
- 面向用户的显著变化更新 [更新日志](../CHANGELOG.md)。
- 发布步骤变化更新 [发布流程](releasing.md)。
- 所有文档使用项目相对路径和相对链接，不写入本机绝对路径、个人邮箱、账号或真实项目地址。

## 构建 Windows 桌面版

安装 `requirements-dev.txt` 后运行下面的命令。

```powershell
.\build-desktop.ps1
```

发行文件位于 `dist/GitWorkbench`，其中同时包含窗口程序 `GitWorkbench.exe` 和控制台程序 `git-workbench.exe`。编译记录分别位于 `build/desktop` 和 `build/cli`。安装或更新发行包后，应同步桌面快捷方式到新的 `GitWorkbench.exe`。

构建带独立 Git 运行库的桌面包时，传入已解包的 Git for Windows 目录。

```powershell
.\build-desktop.ps1 -GitRuntime "path/to/git-for-windows"
```

脚本会检查目标目录是否包含完整的 Git for Windows 结构，并将运行库放入发行目录。不要把构建产物或本机路径提交到仓库。

## 构建编辑器扩展

`vscode-extension/` 使用 Node.js 和 npm 构建，依赖和产物目录已加入忽略规则。安装依赖后执行类型检查、构建和 VSIX 打包。

```powershell
cd vscode-extension
npm install
npm run typecheck
npm run package:vsix
```

VSIX 输出在 `vscode-extension/` 目录下。扩展 0.5.0 继续使用侧车协议版本 4；使用发行包作为侧车时，需要先重新运行 `build-desktop.ps1` 更新 `git-workbench.exe`，或把 `gitWorkBench.backendCommand` 指向包含新接口的源码/可执行文件。完整说明见 [编辑器扩展](extension.md)。

桌面端版本号位于 `git_workbench/version.py`，扩展版本号位于 `vscode-extension/package.json`。发布时将两者的版本与发布标签 `vX.Y.Z` 保持一致，更新检查会读取最新发布记录的 `tag_name`。桌面端可用环境变量 `GIT_WORKBENCH_UPDATE_FEED` 指向本地或测试发布源，扩展可用设置项 `gitWorkBench.updateFeedUrl`。
