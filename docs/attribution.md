# 归属元数据规范

本文是 Git 工作台与 `dev-collaboration` skill 之间归属协议的唯一定义处，说明提交元数据格式、识别顺序、未标记提交的处理、统计口径和审计报告格式。其他文档只引用本文。

## 提交元数据

- 提交的 author 和 committer 永远是操作 Git 的真人，工作台不再用 `--author` 改写作者。
- Agent 的参与信息只写入提交说明末尾的 trailer：`Assisted-by: <显示名>:<模型>`，每个参与 Agent 一行。
- 不传模型时写 `Assisted-by: <显示名>`；模型版本由 Agent 在提交时通过 `--model` 显式传入，不设配置默认值。
- 显示名不能为空，也不能包含冒号、尖括号、换行或控制字符。模型版本不能包含换行、尖括号或控制字符。
- 一个提交只允许一个 Agent：提交说明里已有其他 Agent 的 `Assisted-by` 或旧 `Agent:` 标记时，工作台拒绝追加并要求修改说明。
- 重复追加同一个 Agent 的标记是幂等的；说明中已有同名 `Assisted-by` 或同一 Agent 的旧 `Agent: <id>` 时保持原样。
- 不使用 `refs/notes`，也不写入 prompt、会话或任务内容。

示例：

```text
调整电机加速度

Assisted-by: Claude Code:claude-sonnet-4-6
```

## 协作者配置

每个 Agent 有三层信息：

- 稳定 ID（slug）：只用于工作台内部、worktree 归属和文件登记，不写进提交。
- 显示名：写入 `Assisted-by`，必须唯一，且不能与其他 Agent 的名称或历史名称冲突。
- 正式邮箱与历史标记：只用于兼容旧提交和平台展示，不再决定新提交的作者。多个 Agent 可以共用同一正式邮箱；共用时旧提交按邮箱无法唯一匹配，归为待归类。

改名时，旧显示名自动保留为历史别名，继续用于识别历史提交。旧配置中的其他邮箱和旧文字标记同样保留为历史识别信息。

## 识别顺序

工作台按以下顺序决定一个提交的归属：

1. 当前项目保存的本地手动归类。
2. `Assisted-by` trailer：按显示名或历史别名匹配 Agent；名称未知、命中多个 Agent，或同一提交出现多个不同 Agent 时保留全部匹配结果，任一名称无法唯一解析则归为“待归类”。
3. 旧 `Agent: <id>` trailer：ID 不存在或出现多个有效 ID 时归为“待归类”。
4. 旧提交中的文字标记。多个旧标记同时出现时，只有末尾唯一标记可以确定作者。
5. 提交作者邮箱与本人或 Agent 正式邮箱、历史别名的匹配关系。
6. 无法确定时归为“其他”或“待归类”。

多行 `Assisted-by` 是合法的共同提交声明：提交图、历史列表和模块视图按第一行着色，统计时每个参与 Agent 各计 1 次并在明细标注“共同提交”。

## 未标记提交与补录

**未标记提交**指没有有效 `Assisted-by` 或旧 `Agent:` 标记、也没有本地手动归类，且不是本人邮箱确认的普通提交。包括：

- 只靠旧文字标记或邮箱识别出 Agent 的提交；
- 归为“其他”或“待归类”的提交；
- trailer 指向未知 Agent、无法唯一解析的提交。

本人邮箱确认的提交和已有有效结构化标记的提交不计入未标记。统计页显示未标记数量和比例，并提供“未标记”筛选；提交明细和提交图右键都可以把任意提交归类到某个角色。

补录只写本地归类表，不改写 Git 历史。归类表保存在当前项目的本机设置中，可以导出和导入：

```json
{
  "schemaVersion": 1,
  "overrides": {
    "0123456789abcdef0123456789abcdef01234567": "agent:codex"
  }
}
```

导入时提交 ID 必须是 40 位十六进制，归类必须是当前有效的角色键；导入的记录覆盖同提交的旧归类，其余保留。补录后统计和未标记比例立即重算。

## 统计口径

- 统计对象是普通提交数，合并提交单独列出，不进入合计。
- 按周一归入周，按文件路径的一级目录归入模块，根目录文件归入“根目录”。
- 多个本地分支可达的同一提交只计一次。
- 多行 `Assisted-by` 的提交按每个参与 Agent 各计 1 次，并计入共同提交数；因此各角色合计可能大于普通提交总数。
- 不统计行数和文件数；共同改动文件数只用于展示自己和 Agent 都改过的路径数。
- rebase、cherry-pick 和 amend 不改变口径，按最终提交内容重新识别。

## 审计报告

统计页的“导出报告…”和 `git workbench report` 使用同一份数据，同时写出 JSON 和 Markdown 两份文件。JSON 字段：

| 字段 | 含义 |
| --- | --- |
| `schemaVersion` | 报告结构版本 |
| `caliberVersion` | 统计口径版本，口径变化时递增 |
| `generatedAt` | 生成时间（带时区） |
| `scope` | 起止日期、天数、分支范围 |
| `caliber` | 口径文字说明 |
| `roleNames` | 角色键到显示名的映射 |
| `totals` | 各角色普通提交数 |
| `sharedCommits` | 共同提交数 |
| `merges` | 合并提交数 |
| `unmarked` | 未标记数量、总数、比例和提交列表 |
| `commits` | 每个普通提交的日期、主题、作者、角色、是否共同提交、是否未标记、模块 |

Markdown 由同一份数据渲染，包含各协作者提交数、共同提交列表和未标记提交列表。

## Skill 协议

`dev-collaboration` skill 通过以下命令与工作台协作：

```powershell
git workbench collaborators --json
git workbench collaborators --json --current
git workbench claim --agent <id> --path <file>
git workbench commit -m "<说明>" --model <模型>
git workbench report --days 30 --output <目录>
```

- 独立 worktree 的 Agent 身份从 `collaborators --json --current` 读取，返回 `{"schemaVersion": 1, "agent": {...} | null}`；主工作区返回 `null`，由用户在任务开头写明 ID。
- 工作台不再把 Agent 身份写入 worktree 的 Git 配置，worktree 的 author 和 committer 与主工作区一致，都是真人。
- 主工作区的文件登记规则不变：一个文件只属于一个 Agent，混有多个 Agent 或未登记文件时拒绝自动归属。
- 提交时 `--model` 填写 Agent 实际使用的模型版本；省略时只写显示名。
- 非同步模式仍由用户通过工作台提交；工作台在提交时写入 `Assisted-by`。

## 从旧 `Agent: <id>` 迁移

- 旧提交不需要改写：`Agent: <id>`、旧文字标记和邮箱继续按识别顺序兼容读取。
- 新提交统一写 `Assisted-by`，不再写 `Agent:`，也不再修改 author。
- 旧版本曾把 Agent 身份写入 worktree 的本地 Git 配置。升级后不再写入；如果仓库本地 `user.name`、`user.email` 已被改成某个 Agent，请在“设置 → 提交身份”改回本人，或执行 `git config --local --unset user.name` 和 `git config --local --unset user.email` 回退到全局身份。
- 旧提交的未标记比例会偏高，属于预期：它们没有结构化标记，可以通过本地归类表补录。
