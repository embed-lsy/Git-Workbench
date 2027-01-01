import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";
import { BackendClient } from "./backend";
import { launchDesktop } from "./desktop";
import { DiffContentProvider } from "./diff";
import type {
  CommitActionHead,
  HostToWebviewMessage,
  LocalBranch,
  TaskItem,
  TaskPanelState,
  WebviewToHostMessage,
} from "./protocol";

const TASK_POLL_INTERVAL_MS = 20_000;

interface ActionOutcome {
  message: string;
  resetCommit: boolean;
  refreshTasks: boolean;
}

function workspaceRoot(): string | undefined {
  const folders = vscode.workspace.workspaceFolders ?? [];
  if (folders.length === 0) {
    return undefined;
  }
  const withGit = folders.find((folder) => {
    try {
      return fs.existsSync(path.join(folder.uri.fsPath, ".git"));
    } catch {
      return false;
    }
  });
  return (withGit ?? folders[0]).uri.fsPath;
}

function isInside(root: string, candidate: string): boolean {
  const resolvedRoot = path.resolve(root);
  const resolved = path.resolve(candidate);
  return resolved === resolvedRoot || resolved.startsWith(resolvedRoot + path.sep);
}

function describeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

class WorkbenchProvider implements vscode.WebviewViewProvider, vscode.Disposable {
  private view?: vscode.WebviewView;
  private backend?: BackendClient;
  private backendRoot?: string;
  private lastState: TaskPanelState | null = null;
  private refreshing = false;
  private refreshQueued = false;
  private actionBusy = false;
  private refreshTimer?: NodeJS.Timeout;
  private pollTimer?: NodeJS.Timeout;
  private gitDisposables: vscode.Disposable[] = [];
  private readonly disposables: vscode.Disposable[] = [];

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly output: vscode.OutputChannel,
    private readonly diffs: DiffContentProvider,
  ) {
    this.disposables.push(
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("gitWorkBench")) {
          this.resetBackend();
          this.post({ type: "state", state: null });
          void this.refresh();
        }
      }),
      vscode.workspace.onDidChangeWorkspaceFolders(() => {
        this.resetBackend();
        this.lastState = null;
        this.gitDisposables.forEach((item) => item.dispose());
        this.gitDisposables = [];
        void this.attachGit();
        void this.refresh();
      }),
    );
  }

  resolveWebviewView(webviewView: vscode.WebviewView): void {
    this.view = webviewView;
    webviewView.webview.options = {
      enableScripts: true,
      localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, "dist", "webview")],
    };
    webviewView.webview.html = this.renderHtml(webviewView.webview);
    this.disposables.push(
      webviewView.webview.onDidReceiveMessage((message: WebviewToHostMessage) => {
        void this.handleMessage(message);
      }),
      webviewView.onDidChangeVisibility(() => {
        if (webviewView.visible) {
          this.startPolling();
          void this.refresh();
        } else {
          this.stopPolling();
        }
      }),
      webviewView.onDidDispose(() => {
        this.stopPolling();
        if (this.view === webviewView) {
          this.view = undefined;
        }
      }),
    );
  }

  async attachGit(): Promise<void> {
    const extension = vscode.extensions.getExtension("vscode.git");
    if (!extension) {
      return;
    }
    try {
      const exports = extension.isActive ? extension.exports : await extension.activate();
      const api = (exports as { getAPI?: (version: number) => unknown } | undefined)?.getAPI?.(1) as {
        repositories?: Array<{ state: { onDidChange: (listener: () => void) => vscode.Disposable } }>;
        onDidOpenRepository?: (listener: (repository: { state: { onDidChange: (listener: () => void) => vscode.Disposable } }) => void) => vscode.Disposable;
      } | undefined;
      if (!api) {
        return;
      }
      const watch = (repository: { state: { onDidChange: (listener: () => void) => vscode.Disposable } }) => {
        this.gitDisposables.push(repository.state.onDidChange(() => this.scheduleRefresh()));
      };
      (api.repositories ?? []).forEach(watch);
      if (api.onDidOpenRepository) {
        this.gitDisposables.push(api.onDidOpenRepository(watch));
      }
    } catch (error) {
      this.output.appendLine(`监听内置 Git 状态失败：${describeError(error)}`);
    }
  }

  private startPolling(): void {
    this.stopPolling();
    if (!this.view?.visible) {
      return;
    }
    this.pollTimer = setInterval(() => {
      void this.refresh();
    }, TASK_POLL_INTERVAL_MS);
  }

  private stopPolling(): void {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = undefined;
    }
  }

  private scheduleRefresh(): void {
    if (!this.view?.visible) {
      return;
    }
    if (this.refreshTimer) {
      clearTimeout(this.refreshTimer);
    }
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = undefined;
      void this.refresh();
    }, 250);
  }

  private resetBackend(): void {
    this.backend?.dispose();
    this.backend = undefined;
    this.backendRoot = undefined;
  }

  private post(message: HostToWebviewMessage): void {
    void this.view?.webview.postMessage(message);
  }

  private postError(error: unknown): void {
    this.post({ type: "error", message: describeError(error) });
  }

  private async ensureBackend(): Promise<BackendClient> {
    const root = workspaceRoot();
    if (!root) {
      throw new Error("请先打开一个 Git 仓库文件夹。");
    }
    if (this.backend && this.backend.alive && this.backendRoot === root) {
      return this.backend;
    }
    const changedRoot = this.backendRoot !== root;
    this.resetBackend();
    if (changedRoot) {
      this.lastState = null;
    }
    const config = vscode.workspace.getConfiguration("gitWorkBench");
    const client = new BackendClient({
      command: config.get<string>("backendCommand", ""),
      pythonPath: config.get<string>("pythonPath", "python"),
      repoRoot: root,
      log: (line) => this.output.appendLine(line),
    });
    try {
      const state = await client.open(root);
      this.backend = client;
      this.backendRoot = root;
      this.lastState = state;
      return client;
    } catch (error) {
      client.dispose();
      throw error;
    }
  }

  async refresh(): Promise<void> {
    if (!this.view) {
      return;
    }
    if (this.refreshing) {
      this.refreshQueued = true;
      return;
    }
    this.refreshing = true;
    this.post({ type: "busy", busy: true });
    try {
      const backend = await this.ensureBackend();
      const state = await backend.tasks();
      this.lastState = state;
      this.post({ type: "state", state });
    } catch (error) {
      const root = workspaceRoot();
      const keepState = this.backendRoot && this.backendRoot === root ? this.lastState : null;
      this.post({ type: "state", state: keepState, error: describeError(error) });
    } finally {
      this.post({ type: "busy", busy: false });
      this.refreshing = false;
      if (this.refreshQueued) {
        this.refreshQueued = false;
        void this.refresh();
      }
    }
  }

  private async loadHistory(limit: number): Promise<void> {
    try {
      const backend = await this.ensureBackend();
      const history = await backend.history(limit);
      this.post({ type: "history", history });
    } catch (error) {
      this.post({ type: "history", history: null, error: describeError(error) });
    }
  }

  private async loadCommitFiles(oid: string): Promise<void> {
    try {
      const backend = await this.ensureBackend();
      const files = await backend.commitFiles(oid);
      this.post({ type: "commitFiles", oid, files });
    } catch (error) {
      this.post({ type: "commitFiles", oid, files: null, error: describeError(error) });
    }
  }

  private async openCommitDiff(oid: string, relativePath: string): Promise<void> {
    try {
      const backend = await this.ensureBackend();
      const content = await backend.commitFileContent(oid, relativePath);
      if (content.before.binary || content.after.binary) {
        throw new Error("二进制文件不支持文本对比。");
      }
      if (content.before.tooLarge || content.after.tooLarge) {
        throw new Error("文件内容过大，无法在编辑器中展开对比。");
      }
      const before = content.before.exists ? content.before.text : "";
      const after = content.after.exists ? content.after.text : "";
      const [beforeUri, afterUri] = this.diffs.createPair(content.path, before, after);
      const title = `${content.path}（${content.oid.slice(0, 7)}：${content.statusName}）`;
      await vscode.commands.executeCommand("vscode.diff", beforeUri, afterUri, title, { preview: false });
    } catch (error) {
      this.postError(error);
    }
  }

  private async loadCommitContext(paths: string[]): Promise<void> {
    try {
      const backend = await this.ensureBackend();
      const context = await backend.commitContext(paths);
      this.post({ type: "commitContext", paths, context });
    } catch (error) {
      this.post({ type: "commitContext", paths, context: null, error: describeError(error) });
    }
  }

  private async commit(message: Extract<WebviewToHostMessage, { type: "commit" }>): Promise<void> {
    try {
      const backend = await this.ensureBackend();
      const result = await backend.commit({
        paths: message.paths,
        message: message.message,
        identity: message.identity,
        expectedHead: message.expectedHead,
      });
      this.post({ type: "committed", result });
      const label = result.identity.name ? `（${result.identity.name}）` : "";
      this.post({ type: "notice", message: `已提交 ${result.head.oid.slice(0, 7)}${label}` });
      await this.refresh();
    } catch (error) {
      this.postError(error);
    }
  }

  private async actionSnapshot(backend: BackendClient, expectedHead: CommitActionHead) {
    const snapshot = await backend.history(1);
    if (!expectedHead.oid || snapshot.head !== expectedHead.oid || (snapshot.branch || null) !== expectedHead.branch) {
      throw new Error("当前分支或提交已变化，请刷新后重试。");
    }
    return snapshot;
  }

  private async chooseBranch(branches: LocalBranch[], title: string, placeHolder: string): Promise<LocalBranch | null> {
    if (branches.length === 1) {
      return branches[0];
    }
    const picked = await vscode.window.showQuickPick(
      branches.map((branch) => ({ label: branch.name, description: "本地分支", branch })),
      { title, placeHolder },
    );
    return picked?.branch ?? null;
  }

  private async runCommitAction(
    backend: BackendClient,
    message: Extract<WebviewToHostMessage, { type: "commitAction" }>,
  ): Promise<ActionOutcome | null> {
    const snapshot = await this.actionSnapshot(backend, message.expectedHead);
    const expectedHead = message.expectedHead;
    const short = message.oid.slice(0, 7);
    switch (message.action) {
      case "restore": {
        const plan = await backend.restorePlan({ oid: message.oid, expectedHead });
        if (plan.files.length === 0) {
          return { message: `当前文件已与提交 ${short} 一致，无需回退`, resetCommit: false, refreshTasks: false };
        }
        const listed = plan.files.slice(0, 30).map((file) => `${file.statusName}  ${file.path}`);
        if (plan.files.length > 30) {
          listed.push(`… 其余 ${plan.files.length - 30} 个文件`);
        }
        const detail = [
          `将工作区内容恢复为提交 ${short}（${plan.target.subject}），并新增一条恢复提交，不改写已有历史。`,
          `以下 ${plan.files.length} 个文件将变动：`,
          ...listed,
        ].join("\n");
        const choice = await vscode.window.showWarningMessage(
          `回退工作区到提交 ${short}？`,
          { modal: true, detail },
          "回退并创建恢复提交",
        );
        if (!choice) {
          return null;
        }
        const result = await backend.restoreCommit({ oid: message.oid, expectedHead });
        if (!result.changed) {
          return { message: `当前文件已与提交 ${short} 一致，无需回退`, resetCommit: false, refreshTasks: false };
        }
        return {
          message: `已回退到提交 ${short}，并创建恢复提交 ${result.head.oid.slice(0, 7)}`,
          resetCommit: true,
          refreshTasks: true,
        };
      }
      case "createBranch": {
        const name = await vscode.window.showInputBox({
          title: "从此提交新建分支",
          prompt: `基于提交 ${short} 创建分支`,
          placeHolder: "例如 feature/driver",
          validateInput: (value) => {
            const trimmed = value.trim();
            if (!trimmed) {
              return "请输入分支名";
            }
            if (trimmed.startsWith("-")) {
              return "分支名不能以 - 开头";
            }
            return undefined;
          },
        });
        if (name === undefined) {
          return null;
        }
        const branchName = name.trim();
        const choice = await vscode.window.showInformationMessage(
          `基于提交 ${short} 创建分支「${branchName}」？`,
          {
            modal: true,
            detail: "创建并切换会立即检出该提交的工作区内容；仅创建不会改动当前工作区和 HEAD。",
          },
          "创建并切换",
          "仅创建",
        );
        if (!choice) {
          return null;
        }
        const switchBranch = choice === "创建并切换";
        const result = await backend.createBranch({
          name: branchName,
          startOid: message.oid,
          switch: switchBranch,
          expectedHead,
        });
        return {
          message: switchBranch ? `已创建并切换到分支 ${result.name}` : `已创建分支 ${result.name}`,
          resetCommit: switchBranch,
          refreshTasks: true,
        };
      }
      case "switchBranch": {
        const branches = snapshot.localBranches.filter((branch) => branch.oid === message.oid && !branch.current);
        if (branches.length === 0) {
          throw new Error("该提交没有可切换的其他本地分支。");
        }
        const branch = await this.chooseBranch(branches, "切换分支", "选择要切换到的本地分支");
        if (!branch) {
          return null;
        }
        const context = await backend.commitContext([]);
        if (context.attribution.pending.length > 0) {
          const pending = context.attribution.pending.map((item) => `${item.agentId} ${item.count}`).join("、");
          const confirm = await vscode.window.showWarningMessage(
            `当前分支还有 Agent 文件登记（${pending}）`,
            {
              modal: true,
              detail: `切换到分支 ${branch.name} 后，这些登记会保留在原分支但不生效；切回后会重新检查文件内容。`,
            },
            "继续切换",
          );
          if (!confirm) {
            return null;
          }
        }
        const result = await backend.switchBranch({ name: branch.name, expectedHead });
        return {
          message: `已切换到分支 ${result.head.branch ?? result.name}`,
          resetCommit: true,
          refreshTasks: true,
        };
      }
      case "mergeBranch": {
        if (!snapshot.branch || snapshot.detached) {
          throw new Error("当前 HEAD 未指向分支，无法合并分支。");
        }
        const branches = snapshot.localBranches.filter((branch) => branch.oid === message.oid && !branch.current);
        if (branches.length === 0) {
          throw new Error("该提交没有可合并到当前分支的其他本地分支。");
        }
        const branch = await this.chooseBranch(branches, "合并分支", "选择要合并到当前分支的本地分支");
        if (!branch) {
          return null;
        }
        const confirm = await vscode.window.showWarningMessage(
          `将分支 ${branch.name} 合并到当前分支 ${snapshot.branch}？`,
          {
            modal: true,
            detail: "合并前要求工作区干净。若发生冲突，请到 IDE 内置 Git 或桌面端处理冲突，或取消合并。",
          },
          "合并",
        );
        if (!confirm) {
          return null;
        }
        const result = await backend.mergeBranch({ name: branch.name, expectedHead });
        return {
          message: `已将分支 ${branch.name} 合并到 ${result.head.branch ?? snapshot.branch}`,
          resetCommit: true,
          refreshTasks: true,
        };
      }
      case "deleteBranch": {
        if (!snapshot.branch || snapshot.detached) {
          throw new Error("当前 HEAD 未指向分支，无法删除本地分支。");
        }
        const branches = snapshot.localBranches.filter((branch) => branch.oid === message.oid && !branch.current);
        if (branches.length === 0) {
          throw new Error("该提交没有可删除的其他本地分支。");
        }
        const branch = await this.chooseBranch(branches, "删除分支", "选择要删除的本地分支");
        if (!branch) {
          return null;
        }
        const confirm = await vscode.window.showWarningMessage(
          `删除本地分支 ${branch.name}？`,
          {
            modal: true,
            detail: `仅删除已合并到当前分支 ${snapshot.branch} 的本地分支；未合并或正在其他 worktree 中检出的分支不会被删除。`,
          },
          "删除分支",
        );
        if (!confirm) {
          return null;
        }
        const result = await backend.deleteBranch({ name: branch.name, expectedHead });
        return {
          message: `已删除本地分支 ${result.name}`,
          resetCommit: false,
          refreshTasks: true,
        };
      }
      case "classify": {
        if (snapshot.roleOptions.length === 0) {
          throw new Error("当前没有可用的归属角色。");
        }
        const picked = await vscode.window.showQuickPick(
          snapshot.roleOptions.map((role) => ({
            label: role.name,
            description: role.role === "mine"
              ? "本人提交"
              : role.role.startsWith("agent:")
                ? "Agent"
                : role.role === "other"
                  ? "其他"
                  : "待归类",
            role,
          })),
          { title: `归类提交 ${short}`, placeHolder: "选择该提交的归属" },
        );
        if (!picked) {
          return null;
        }
        const result = await backend.classifyCommit({ oid: message.oid, role: picked.role.role });
        return {
          message: `已将提交 ${short} 归类为 ${result.roleName}`,
          resetCommit: false,
          refreshTasks: false,
        };
      }
      case "clearClassification": {
        await backend.classifyCommit({ oid: message.oid, role: "" });
        return {
          message: `已清除提交 ${short} 的本机归类`,
          resetCommit: false,
          refreshTasks: false,
        };
      }
    }
  }

  private async handleCommitAction(
    message: Extract<WebviewToHostMessage, { type: "commitAction" }>,
  ): Promise<void> {
    if (this.actionBusy) {
      this.post({ type: "error", message: "正在处理其他提交操作，请稍候。" });
      return;
    }
    this.actionBusy = true;
    try {
      const backend = await this.ensureBackend();
      const outcome = await this.runCommitAction(backend, message);
      if (!outcome) {
        return;
      }
      if (outcome.refreshTasks) {
        await this.refresh();
      }
      this.post({ type: "workspaceChanged", resetCommit: outcome.resetCommit });
      this.post({ type: "notice", message: outcome.message });
    } catch (error) {
      await this.refresh();
      this.postError(error);
      this.post({ type: "workspaceChanged", resetCommit: false });
    } finally {
      this.actionBusy = false;
    }
  }

  async openDesktop(): Promise<void> {
    try {
      const root = workspaceRoot();
      if (!root) {
        throw new Error("请先打开一个 Git 仓库文件夹。");
      }
      const config = vscode.workspace.getConfiguration("gitWorkBench");
      await launchDesktop({
        root,
        desktopCommand: config.get<string>("desktopCommand", ""),
        backendCommand: config.get<string>("backendCommand", ""),
        pythonPath: config.get<string>("pythonPath", "python"),
      });
      this.post({ type: "notice", message: "已启动 Git 工作台桌面客户端。" });
    } catch (error) {
      this.postError(error);
    }
  }

  private async handleMessage(message: WebviewToHostMessage): Promise<void> {
    switch (message.type) {
      case "ready":
        this.startPolling();
        await this.refresh();
        return;
      case "refresh":
        await this.refresh();
        return;
      case "openFile":
        await this.openTaskFile(message.taskPath, message.relativePath);
        return;
      case "openWorktree":
        await this.openWorktree(message.taskPath);
        return;
      case "loadHistory":
        await this.loadHistory(message.limit);
        return;
      case "loadCommitFiles":
        await this.loadCommitFiles(message.oid);
        return;
      case "openCommitDiff":
        await this.openCommitDiff(message.oid, message.path);
        return;
      case "loadCommitContext":
        await this.loadCommitContext(message.paths);
        return;
      case "commit":
        await this.commit(message);
        return;
      case "commitAction":
        await this.handleCommitAction(message);
        return;
      case "openDesktop":
        await this.openDesktop();
        return;
    }
  }

  private requireTask(taskPath: string): TaskItem {
    const task = this.lastState?.tasks.find((item) => item.path === taskPath);
    if (!task) {
      throw new Error("任务已不存在，请刷新后重试。");
    }
    return task;
  }

  private async openTaskFile(taskPath: string, relativePath: string): Promise<void> {
    try {
      const task = this.requireTask(taskPath);
      if (task.missing) {
        throw new Error("该工作树目录不存在。");
      }
      const rootPath = path.resolve(task.path);
      const target = path.resolve(rootPath, relativePath);
      if (!isInside(rootPath, target)) {
        throw new Error("文件路径超出该工作树范围。");
      }
      await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(target));
    } catch (error) {
      this.postError(error);
    }
  }

  private async openWorktree(taskPath: string): Promise<void> {
    try {
      const task = this.requireTask(taskPath);
      if (task.missing) {
        throw new Error("该工作树目录不存在。");
      }
      // 与内置 Git 打开工作树的行为一致：在新窗口中打开该工作树目录。
      await vscode.commands.executeCommand("vscode.openFolder", vscode.Uri.file(task.path), { forceNewWindow: true });
    } catch (error) {
      this.postError(error);
    }
  }

  private renderHtml(webview: vscode.Webview): string {
    const base = vscode.Uri.joinPath(this.extensionUri, "dist", "webview");
    const scriptUri = webview.asWebviewUri(vscode.Uri.joinPath(base, "main.js"));
    const styleUri = webview.asWebviewUri(vscode.Uri.joinPath(base, "style.css"));
    const nonce = randomBytes(16).toString("base64");
    return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}'; img-src ${webview.cspSource} data:;">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <link rel="stylesheet" href="${styleUri}">
</head>
<body>
  <div id="app"></div>
  <script nonce="${nonce}" type="module" src="${scriptUri}"></script>
</body>
</html>`;
  }

  dispose(): void {
    if (this.refreshTimer) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = undefined;
    }
    this.stopPolling();
    this.gitDisposables.forEach((item) => item.dispose());
    this.gitDisposables = [];
    this.disposables.forEach((item) => item.dispose());
    this.disposables.length = 0;
    this.resetBackend();
  }
}

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("Git 工作台");
  const diffs = new DiffContentProvider();
  const provider = new WorkbenchProvider(context.extensionUri, output, diffs);
  context.subscriptions.push(
    output,
    diffs,
    vscode.workspace.registerTextDocumentContentProvider(DiffContentProvider.scheme, diffs),
    provider,
    vscode.window.registerWebviewViewProvider("gitWorkBench.sidebar", provider, {
      webviewOptions: { retainContextWhenHidden: true },
    }),
    vscode.commands.registerCommand("gitWorkBench.refresh", () => provider.refresh()),
    vscode.commands.registerCommand("gitWorkBench.openDesktop", () => provider.openDesktop()),
  );
  void provider.attachGit();
}

export function deactivate(): void {
  // 资源由扩展上下文订阅统一释放。
}
