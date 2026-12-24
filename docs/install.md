# 安装与启动

Git 工作台当前面向 Windows 桌面环境。发行包已经包含 Python 和 Qt 运行库，源码运行则需要本机 Python 环境。

## 系统要求

- Windows 10 或 Windows 11。
- Git for Windows。使用带独立 Git 运行库的发行包时，可以不安装系统 Git。
- 从源码运行时需要 Python 3.10 或更高版本。
- 当前验证基线为 Git 2.52、Python 3.13 和 PySide6 6.10。

## 使用 Windows 发行包

1. 从项目发布页下载并解压发行包。
2. 保留 `GitWorkbench` 整个目录，不要只复制 `GitWorkbench.exe`。
3. 双击 `GitWorkbench.exe` 启动应用。
4. 点击 **打开仓库…** 选择已有仓库，或点击 **新建仓库…** 创建项目。

桌面版自带 Python 与 Qt。包含 Git 运行库的桌面包会优先使用随包 Git，同时读取本机 Git for Windows 的系统配置。其他情况下会通过 PATH 查找 Git。

### 指定本机 Git

工作台按以下顺序选择 Git。

1. 程序同级目录下 `git-runtime-path.txt` 中指定的 `git.exe`。
2. 发行包内附带的 Git 运行库。
3. 系统 PATH 中的 Git for Windows。

需要覆盖默认选择时，在 `GitWorkbench.exe` 同级目录创建 `git-runtime-path.txt`，写入本机 `git.exe` 的完整路径。目标不存在时会继续尝试随包 Git 和 PATH。该文件属于本机配置，反馈问题时不要上传其内容。

## 从源码运行

先确认 `git` 和 `python` 已加入 PATH。在仓库根目录执行下面的命令。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m git_workbench
```

也可以直接双击 `launch.cmd`。该脚本会在命令窗口中显示启动信息，启动失败时保留 Python 的原始报错和退出码。

启动时可以直接传入仓库目录。

```powershell
python -m git_workbench "path/to/repository"
```

`launch.cmd` 使用当前 PATH 中的 `python.exe`。如果 PowerShell 无法激活虚拟环境，可以直接使用 `.venv\Scripts\python.exe -m git_workbench`。

## 启动故障排查

- 找不到 Git 时，确认 Git for Windows 已加入 PATH，或在桌面版同级目录配置 `git-runtime-path.txt`。
- 缺少 PySide6 或 Pygments 时，重新执行 `python -m pip install -r requirements.txt`。
- Git 读取超时时，查看窗口底部的 **操作详情**，确认实际使用的 Git 程序和等待时间，然后点击顶部 **刷新** 重试。
- 启动后没有自动打开项目时，在 **设置** 中检查自动打开最近项目的选项，也可以从顶部 **最近项目** 下拉框选择其他仓库。

需要构建新的 Windows 发行包时，请阅读 [开发指南](development.md) 和 [发布流程](releasing.md)。
