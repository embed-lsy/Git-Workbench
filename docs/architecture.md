# 架构说明

Git 工作台采用单进程 Qt 桌面应用结构。界面层负责展示和用户交互，`git_workbench.gitrepo` 负责所有 Git 子进程调用，`git_workbench.collaboration` 负责协作者归类和统计聚合，配置由 Qt `QSettings` 保存在本机。

## 目录结构

```text
git_workbench/
  __main__.py          应用入口、Qt 初始化和启动动画
  ui.py                主窗口、页面导航、任务调度和自动刷新
  gitrepo.py           Git 启动环境、数据模型和读写操作
  collaboration.py     Agent 配置、作者归类和统计聚合
  report.py            审计报告和归类表导出
  committing.py        窗口和命令行共用的提交归属规则
  claims.py            主工作区按文件登记、哈希校验和分支隔离
  worktrees.py         worktree 创建、分配、清理、状态和冲突检测
  local_state.py       仓库本地 Git 元数据的原子读写和锁
  updates.py           读取发布源并比较版本，供桌面端检查更新
  version.py           桌面端版本号
  cli.py               控制台命令入口
  cli_entry.py         控制台发行程序启动脚本
  serve.py             编辑器扩展使用的 JSON 行侧车服务（历史、对比、归属和提交）
  external_editor.py   外部编辑器检测和启动
  task_panel.py        侧边栏任务与工作区面板
  statistics_page.py   柱状图、热力图、模块与提交明细
  files_page.py        资源管理器目录树
  widgets.py           通用控件、差异视图、代码视图和提交图绘制
  commit_dialog.py     提交确认窗口
  remote_dialogs.py    远程配置、拉取和推送确认窗口
  recent_projects.py   最近项目、共享协作者和项目级设置
  source_syntax.py     源码语法高亮
  motion.py            页面过渡和辅助功能判断
  boot.py              开机动画
  button_sound.py      操作音效生成与播放
  icons.py             应用、工具栏和文件图标
tests/                 自动化测试
docs/                  使用、开发、架构、验收和发布文档
vscode-extension/      Trae / VS Code 扩展（TypeScript + Vite Webview）
```

## 启动流程

`__main__.py` 创建 `QApplication`，设置深色主题、应用名称、图标和默认字体，然后创建 `QSettings("GitWorkbench", "GitWorkbench")` 与 `Workbench` 主窗口。

启动动画由 `BootAnimation` 控制。动画结束后调用打开项目的回调。命令行传入一个仓库目录时直接打开该目录，否则尝试打开最近一次成功打开的项目。系统关闭动画效果或用户在设置中禁用开机动画时，会直接进入主窗口。

## 主窗口与后台任务

`ui.py` 中的 `Workbench` 负责组织资源管理器、源代码管理、分支与历史、统计、远程和设置页面。源代码管理侧边栏包含可折叠的“任务与工作区”区域，列出主工作区和全部独立 worktree。

界面通过多个 `QThreadPool` 执行打开仓库、状态读取、任务状态、远程操作、统计读取和音效播放等任务，避免阻塞界面线程。当前工作区每 3 秒刷新一次，其他 worktree 约每 10 秒刷新一次，切换工作区和手动刷新会立即更新。顶部 **暂停刷新** 暂停自动刷新，窗口失去激活时工作区和任务刷新按时间门限降频（约 15 秒和 30 秒），重新激活后立即补刷；手动刷新不受暂停影响。

分支和标签只向前推进时采用增量刷新：提交历史只读取新增提交，重新计算保留提交的引用装饰后合并进已有快照；统计只读取新增提交及其变更文件并复用已有缓存。遇到分支回退、删除、标签改写或提交历史变化时自动回退为全量读取，保证结果与全量刷新一致。工作区轮询在引用目录和仓库配置未变化时复用上一次 `for-each-ref` 结果，通常每轮只执行一次状态读取。

Git 写操作会携带预期的 HEAD 或工作区状态。执行前若检测到仓库已经变化，操作会被拒绝，避免覆盖并发修改。

## Git 访问层

`gitrepo.py` 封装了全部 Git 子进程调用。

- `_git_executable` 决定使用配置指定的 Git、发行包内 Git 还是 PATH 中的 Git，并维护对应的 shell、SSH 和辅助工具路径。
- `_run` 使用参数列表启动 Git，不经过 shell，设置 `GIT_TERMINAL_PROMPT=0`，并区分读取和写入超时。
- `Repository` 提供仓库打开、初始化、创建、快照、差异、提交、分支、合并、恢复、远程和拉取推送等操作。
- `Snapshot`、`WorkState`、`Commit`、`Branch`、`Remote`、`CommitActivity` 等不可变数据对象承载界面所需信息。
- `_redact_remote_urls` 会移除 HTTP、HTTPS、SSH 和 Git 地址中的用户名、密码或查询参数凭据，再用于操作详情。

`build-desktop.ps1` 可以把 Git for Windows 运行库打入发行目录。随包 Git 仍会读取本机 Git for Windows 的系统配置，并保留用户已有的 SSH 和凭据设置。

## 协作者与统计

`collaboration.py` 定义 `Agent`、`Collaborators`、`ActivityEntry` 和 `ActivityReport`。协作者归类按以下顺序决定，完整规范见 [归属元数据规范](attribution.md)。

1. 当前项目保存的手动归类。
2. `Assisted-by` trailer：按显示名或历史别名匹配 Agent，支持多行共同提交；任一名称无法唯一匹配或指向多个不同 Agent 时保留匹配结果或归为“待归类”。
3. 旧 `Agent: <id>` 标记。ID 不存在或出现多个有效 ID 时归为“待归类”。
4. 旧提交中的文字标记。多个旧标记同时出现时，只有末尾唯一标记可以确定作者。
5. 提交作者邮箱与本人或 Agent 正式邮箱、历史别名的匹配关系。
6. 无法确定时归为“其他”或“待归类”。

每个 Agent 有稳定 ID、唯一显示名、一个正式邮箱和历史标记；旧配置中的其他邮箱和改名前的显示名作为历史别名继续参与识别。多个 Agent 可以共用同一正式邮箱，按邮箱匹配到多个 Agent 时归为待归类。新提交只写 `Assisted-by: <显示名>:<模型>`，author 和 committer 保持真人。共享协作者名单保存在应用级设置中，切换项目时继续使用。每个项目只保存自己的手动归类，项目标识使用规范化路径的 SHA-256 摘要，避免在设置键中直接暴露路径。

`ActivityEntry` 保存主角色、全部参与角色和未标记标记。多行 `Assisted-by` 在周、模块和合计中各参与 Agent 各计 1 次，并计入 `shared_commits`。`report.py` 从 `ActivityReport` 生成审计报告数据，渲染 Markdown 并写出 JSON/Markdown 两份文件，同时负责本机归类表的导出和导入校验。

## 文件登记、提交和 worktree

`local_state.py` 把 worktree 归属和待提交文件登记保存在仓库公共 Git 目录的本地工作台状态中。这些信息不进入提交，也不推送到远端。写入使用本地锁和原子替换。

主工作区允许不同 Agent 分别登记文件，一个文件只能属于一个 Agent。登记记录工作区、分支、文件是否存在和内容 SHA-256。文件变化、删除状态变化或不再产生差异时登记自动失效。登记按分支保留，切换分支后原登记暂不生效。

`committing.py` 是窗口和 `git workbench commit` 共用的归属入口。独立 worktree 自动使用所属 Agent。主工作区中，选中文件全部属于同一个 Agent 时自动写入 `Assisted-by` 标记；混有多个 Agent 或未登记内容时拒绝自动归属。只有未登记文件时按用户本人提交。提交成功后清除已提交文件的登记。提交不传 `--author`，author 和 committer 都是 Git 当前配置的真人身份。

`worktrees.py` 管理同级目录中的独立 worktree。每个 worktree 只分配给一个 Agent 并记录一个完整模块，归属信息保存在仓库公共 Git 目录的本地状态中，不再写入 worktree 的 Git `user.name` 和 `user.email`。Agent 通过 `git workbench collaborators --json --current` 读取当前 worktree 的归属。外部创建的 worktree 会显示为未分配。清理默认要求工作区干净且分支已合入主工作区，强制清理需要用户再次确认。

任务状态包含分支、路径、改动、领先落后、最近提交和待提交登记。冲突提醒按共同基线比较各任务的分支改动，再合并各自未提交路径，发现路径重叠时只提示，不阻止 Git 操作。

统计聚合从提交活动数据中区分普通提交和合并提交。普通提交按周一分组到周，并按文件路径的一级目录归入模块，根目录文件归为“根目录”。同一提交的共享祖先只计数一次。

`statistics_page.py` 使用自定义 Qt 绘制每周提交柱状图和热力图，并在同一面板下方展示模块列表与普通提交明细。周日期根据当前筛选范围裁剪，明细保留每个提交的实际日期。

## 本机设置

`recent_projects.py` 管理 `QSettings` 中的最近项目、项目级远程选择、共享协作者名单和项目手动归类。`ui.py` 还保存启动偏好、开机动画开关和操作音效设置。

Qt 在 Windows 上使用当前用户配置存储这些数据。仓库级 worktree 归属和文件登记保存在对应仓库的公共 Git 目录中。应用不保存 Git 远程凭据，拉取和推送由系统 Git 的凭据管理器或 SSH 配置完成。

## 控制台入口

发行包同时包含窗口程序 `GitWorkbench.exe` 和控制台程序 `git-workbench.exe`。控制台程序与窗口程序共用协作者配置和归属规则，提供 `collaborators`（含 `--current`）、`claim`、`commit`（含 `--model`）、`report` 和 `serve` 子命令。`git workbench` 由 Git 自动调用 PATH 中同名的 `git-workbench` 程序。

## 编辑器扩展

`vscode-extension/` 是 Trae / VS Code 扩展，界面由 Vite 打包的 Webview（TypeScript 原生 DOM/CSS）承载。扩展宿主负责启动侧车、定时和事件刷新、打开任务文件及工作树窗口、创建对比虚拟文档和启动桌面客户端。Webview 只通过 `postMessage` 与扩展宿主通信，不直接访问文件系统或 Git。

Webview 保留 **任务** 页的多 worktree 任务卡片和跨任务路径重叠提醒，并包含 **提交** 页；扩展配置统一由 IDE 原生扩展设置管理，不占用侧栏页签。更新检查由扩展宿主直接请求发布源（`releases/latest`），默认每天自动检查一次，结果通过 IDE 通知提示；任务面板通过 5 秒轮询和保存事件触发刷新。这些逻辑不经过侧车，也不发送仓库数据。提交页：工作区文件勾选与身份选择提交、提交图与按角色着色、展开提交文件、并排差异对比、提交节点右键菜单（安全回退、新建/切换/合并/删除节点本地分支、本机归类）、加载更多和打开桌面客户端。提交图布局和颜色由侧车计算后返回，Webview 只按返回的泳道、连线和节点颜色绘制 SVG，不重复实现归属或图布局算法；提交上下文为每个变更返回归属 `agentId`（独立 worktree 取所属 Agent，主工作区取当前有效登记），Webview 据此在全选旁生成按 Agent / 未登记分组的批量选择按钮。右键菜单只发送操作意图，分支名输入、分支选择和危险操作确认使用 IDE 原生对话框，由扩展宿主调用侧车。

侧车 `git_workbench.serve` 由扩展宿主以子进程启动，通过 stdin/stdout 读写 JSON 行协议（当前协议版本 5，方法 `hello`、`open`、`tasks`、`history`、`commit_files`、`commit_file_content`、`commit_context`、`commit`、`classify_commit`、`branch_create`、`branch_switch`、`branch_merge`、`branch_delete`、`restore_plan`、`restore_commit`、`settings`、`remote_add`、`default_remote`、`push`、`fetch`、`set_upstream`、`collaborators_save`、`identity_save`）。侧车复用 `worktrees` 的多任务状态和路径重叠检测、`claims` 的文件登记、`committing` 的提交归属规则、`collaboration` 的角色颜色和 `gitrepo` 的历史、分支、恢复、提交与远程操作，并通过与桌面端相同的 `QSettings` 项目级配置读取和保存手动归类、协作者名单与默认推送目标；所有写操作都校验预期 HEAD 并复用桌面端的安全检查。`python -m git_workbench.serve`、`python -m git_workbench.cli serve` 和发行版 `git-workbench serve` 提供同一入口。

变更文件对比通过扩展注册的 `git-workbench-diff` 虚拟文档内容提供器实现，扩展宿主读取第一父提交和该提交两侧内容，再调用 IDE 差异编辑器打开新标签页；虚拟 URI 只含内部序号和文件名，不包含本机绝对路径，内容仅保存在扩展宿主内存中。二进制和超大文件返回标记后由宿主提示，不展开对比。合并冲突编辑仍由 IDE 内置 Git 与桌面端负责；远程分支展示、抓取、推送和上游设置由侧车通过 `gitrepo` 提供，配置落在仓库 `.git/config` 与共享的本机设置。桌面端合并操作栏的 **用外部编辑器打开…** 复用 `external_editor.py` 检测本机 VS Code / Trae 并支持自定义命令。

## 界面与动效

`widgets.py` 提供共享样式、渐变背景、任务对象、代码和差异视图，以及按分支或协作者布局的提交图绘制。`motion.py` 检测系统动画偏好并控制页面淡入。`boot.py` 绘制提交连线生长和标志收束动画。`button_sound.py` 在内存中生成短音效，不依赖外部音频文件。

所有动效都需要在系统关闭动画效果时降级为直接显示或静音。
