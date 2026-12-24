# 架构说明

Git 工作台采用单进程 Qt 桌面应用结构。界面层负责展示和用户交互，`git_workbench.gitrepo` 负责所有 Git 子进程调用，`git_workbench.collaboration` 负责协作者归类和统计聚合，配置由 Qt `QSettings` 保存在本机。

## 目录结构

```text
git_workbench/
  __main__.py          应用入口、Qt 初始化和启动动画
  ui.py                主窗口、页面导航、任务调度和自动刷新
  gitrepo.py           Git 启动环境、数据模型和读写操作
  collaboration.py     Agent 配置、作者归类和统计聚合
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
```

## 启动流程

`__main__.py` 创建 `QApplication`，设置深色主题、应用名称、图标和默认字体，然后创建 `QSettings("GitWorkbench", "GitWorkbench")` 与 `Workbench` 主窗口。

启动动画由 `BootAnimation` 控制。动画结束后调用打开项目的回调。命令行传入一个仓库目录时直接打开该目录，否则尝试打开最近一次成功打开的项目。系统关闭动画效果或用户在设置中禁用开机动画时，会直接进入主窗口。

## 主窗口与后台任务

`ui.py` 中的 `Workbench` 负责组织资源管理器、源代码管理、分支与历史、统计、远程和设置页面。

界面通过多个 `QThreadPool` 执行打开仓库、状态读取、远程操作、统计读取和音效播放等任务，避免阻塞界面线程。`QTimer` 每 1.5 秒触发一次状态刷新，让外部 Git 工具或 Agent 对文件、分支和提交的修改能够自动反映到界面。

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

`collaboration.py` 定义 `Agent`、`Collaborators`、`ActivityEntry` 和 `ActivityReport`。协作者归类按以下顺序决定。

1. 当前项目保存的手动归类。
2. 提交说明中的 Agent 标记。多个标记同时出现时，只有末尾唯一标记可以确定作者。
3. 提交作者邮箱与本人或 Agent 邮箱的匹配关系。
4. 无法确定时归为“其他”或“待归类”。

共享协作者名单保存在应用级设置中，切换项目时继续使用。每个项目只保存自己的手动归类，项目标识使用规范化路径的 SHA-256 摘要，避免在设置键中直接暴露路径。

统计聚合从提交活动数据中区分普通提交和合并提交。普通提交按周一分组到周，并按文件路径的一级目录归入模块，根目录文件归为“根目录”。同一提交的共享祖先只计数一次。

`statistics_page.py` 使用自定义 Qt 绘制每周提交柱状图和热力图，并在同一面板下方展示模块列表与普通提交明细。周日期根据当前筛选范围裁剪，明细保留每个提交的实际日期。

## 本机设置

`recent_projects.py` 管理 `QSettings` 中的最近项目、项目级远程选择、共享协作者名单和项目手动归类。`ui.py` 还保存启动偏好、开机动画开关和操作音效设置。

Qt 在 Windows 上使用当前用户配置存储这些数据。应用不保存 Git 远程凭据，拉取和推送由系统 Git 的凭据管理器或 SSH 配置完成。

## 界面与动效

`widgets.py` 提供共享样式、渐变背景、任务对象、代码和差异视图，以及按分支或协作者布局的提交图绘制。`motion.py` 检测系统动画偏好并控制页面淡入。`boot.py` 绘制提交连线生长和标志收束动画。`button_sound.py` 在内存中生成短音效，不依赖外部音频文件。

所有动效都需要在系统关闭动画效果时降级为直接显示或静音。
