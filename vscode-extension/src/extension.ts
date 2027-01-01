import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";
import { BackendClient } from "./backend";
import { launchDesktop } from "./desktop";
import { DiffContentProvider } from "./diff";
import type { HostToWebviewMessage, TaskItem, TaskPanelState, WebviewToHostMessage } from "./protocol";

const TASK_POLL_INTERVAL_MS = 20_000;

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
