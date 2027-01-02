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
  UpdateFrequency,
  WebviewToHostMessage,
} from "./protocol";
import { UPDATE_FREQUENCIES, checkForUpdates, isCheckDue } from "./updates";
import { language as activeLanguage, t } from "./i18n";

type SettingsAction = Extract<WebviewToHostMessage, {
  type: "remoteAdd" | "defaultRemote" | "fetchRemote" | "setUpstream" | "pushBranch"
    | "collaboratorsSave" | "identitySave";
}>;

const DEFAULT_REFRESH_INTERVAL_S = 15;
const MIN_REFRESH_INTERVAL_S = 2;
const MAX_REFRESH_INTERVAL_S = 600;
const UPDATE_POLL_INTERVAL_MS = 30 * 60 * 1000;
const UPDATE_START_DELAY_MS = 1_500;
const UPDATE_LAST_CHECK_KEY = "gitWorkBench.updateLastCheck";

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

function clampRefreshInterval(seconds: number): number {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return 0;
  }
  return Math.min(MAX_REFRESH_INTERVAL_S, Math.max(MIN_REFRESH_INTERVAL_S, Math.round(seconds)));
}

function refreshIntervalMs(): number {
  const seconds = vscode.workspace.getConfiguration("gitWorkBench")
    .get<number>("refreshInterval", DEFAULT_REFRESH_INTERVAL_S);
  return clampRefreshInterval(seconds) * 1000;
}

function pendingChangeCount(state: TaskPanelState | null): number {
  const main = state?.tasks.find((task) => task.isMain);
  return main?.changed ?? 0;
}

class WorkbenchProvider implements vscode.WebviewViewProvider, vscode.Disposable {
  private view?: vscode.WebviewView;
  private backend?: BackendClient;
  private backendRoot?: string;
  private lastState: TaskPanelState | null = null;
  private refreshChain: Promise<void> = Promise.resolve();
  private actionBusy = false;
  private updateBusy = false;
  private refreshTimer?: NodeJS.Timeout;
  private pollTimer?: NodeJS.Timeout;
  private updateStartTimer?: NodeJS.Timeout;
  private updatePollTimer?: NodeJS.Timeout;
  private gitDisposables: vscode.Disposable[] = [];
  private readonly disposables: vscode.Disposable[] = [];

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly version: string,
    private readonly storage: vscode.Memento,
    private readonly output: vscode.OutputChannel,
    private readonly diffs: DiffContentProvider,
  ) {
    this.disposables.push(
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("gitWorkBench.language")) {
          this.post({ type: "language", language: activeLanguage() });
        }
        if (event.affectsConfiguration("gitWorkBench.updateCheckFrequency")) {
          void this.autoCheckUpdates();
        }
        if (event.affectsConfiguration("gitWorkBench.refreshInterval")) {
          this.startPolling();
        }
        if (["language", "updateCheckFrequency", "showRemoteBranches", "refreshInterval"].some(
          (key) => event.affectsConfiguration(`gitWorkBench.${key}`))) {
          this.postConfig();
        }
        if (["backendCommand", "pythonPath", "desktopCommand"].some((key) => event.affectsConfiguration(`gitWorkBench.${key}`))) {
          this.resetBackend();
          this.post({ type: "state", state: null });
          void this.refresh();
        }
      }),
      vscode.workspace.onDidChangeWorkspaceFolders(() => {
        this.resetBackend();
        this.lastState = null;
        this.updateBadge(null);
        this.gitDisposables.forEach((item) => item.dispose());
        this.gitDisposables = [];
        void this.attachGit();
        void this.refresh();
      }),
      vscode.workspace.onDidSaveTextDocument(() => this.scheduleRefresh()),
    );
    this.updateStartTimer = setTimeout(() => {
      this.updateStartTimer = undefined;
      void this.autoCheckUpdates();
    }, UPDATE_START_DELAY_MS);
    this.updatePollTimer = setInterval(() => {
      void this.autoCheckUpdates();
    }, UPDATE_POLL_INTERVAL_MS);
  }

  resolveWebviewView(webviewView: vscode.WebviewView): void {
    this.view = webviewView;
    webviewView.webview.options = {
      enableScripts: true,
      localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, "dist", "webview")],
    };
    webviewView.webview.html = this.renderHtml(webviewView.webview);
    this.startPolling();
    this.updateBadge(this.lastState);
    this.disposables.push(
      webviewView.webview.onDidReceiveMessage((message: WebviewToHostMessage) => {
        void this.handleMessage(message);
      }),
      webviewView.onDidChangeVisibility(() => {
        if (webviewView.visible) {
          this.startPolling();
          void this.refresh();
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
      this.output.appendLine(t("Could not watch built-in Git status: {0}", describeError(error)));
    }
  }

  private startPolling(): void {
    this.stopPolling();
    const interval = refreshIntervalMs();
    if (!this.view || interval === 0) {
      return;
    }
    this.pollTimer = setInterval(() => {
      void this.refresh();
    }, interval);
  }

  private stopPolling(): void {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = undefined;
    }
  }

  private scheduleRefresh(): void {
    if (!this.view) {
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

  private updateBadge(state: TaskPanelState | null): void {
    if (!this.view) {
      return;
    }
    const count = pendingChangeCount(state);
    if (count > 0) {
      this.view.badge = { value: count, tooltip: t("{0} uncommitted changes", count) };
      return;
    }
    // The WebviewView badge setter skips the RPC when old and new values are
    // both undefined. After a reload the new view instance starts with an
    // undefined badge while the activity bar still shows the old one, so a
    // value change is needed before the clear reaches the host.
    this.view.badge = { value: 0, tooltip: "" };
    this.view.badge = undefined;
  }

  private postConfig(): void {
    const config = vscode.workspace.getConfiguration("gitWorkBench");
    this.post({
      type: "config",
      language: config.get<string>("language", "auto"),
      updateCheckFrequency: this.updateFrequency(),
      showRemoteBranches: config.get<boolean>("showRemoteBranches", true),
      refreshInterval: clampRefreshInterval(config.get<number>("refreshInterval", DEFAULT_REFRESH_INTERVAL_S)),
    });
  }

  private async loadSettings(): Promise<void> {
    try {
      const backend = await this.ensureBackend();
      this.post({ type: "settings", settings: await backend.settings() });
    } catch (error) {
      this.post({ type: "settings", settings: null, error: describeError(error) });
    }
  }

  private async setConfig(key: "language" | "updateCheckFrequency" | "showRemoteBranches" | "refreshInterval",
                          value: string | number | boolean): Promise<void> {
    try {
      const next = key === "refreshInterval" && typeof value === "number"
        ? clampRefreshInterval(value)
        : value;
      await vscode.workspace.getConfiguration("gitWorkBench").update(key, next, vscode.ConfigurationTarget.Global);
      this.postConfig();
      this.post({ type: "operationDone" });
    } catch (error) {
      this.postError(error);
    }
  }

  private async handleSettingsAction(message: SettingsAction): Promise<void> {
    if (this.actionBusy) {
      this.post({ type: "error", message: t("Another operation is in progress; please wait.") });
      return;
    }
    this.actionBusy = true;
    try {
      const backend = await this.ensureBackend();
      let notice: string;
      switch (message.type) {
        case "remoteAdd":
          await backend.remoteAdd(message.name, message.url);
          notice = t("Added remote {0}.", message.name);
          break;
        case "defaultRemote":
          await backend.defaultRemote(message.name);
          notice = t("Default push remote: {0}", message.name);
          break;
        case "fetchRemote":
          await backend.fetchRemote(message.remote, message.prune ?? false);
          notice = t("Fetched from {0}.", message.remote);
          break;
        case "setUpstream":
          await backend.setUpstream({ remote: message.remote, branch: message.branch, expectedHead: message.expectedHead });
          notice = t("Upstream set to {0}/{1}.", message.remote, message.branch);
          break;
        case "pushBranch":
          await backend.pushBranch({
            remote: message.remote, branch: message.branch, source: message.source,
            setUpstream: message.setUpstream, expectedHead: message.expectedHead,
          });
          notice = t("Pushed {0} to {1}.", message.branch, message.remote);
          break;
        case "collaboratorsSave":
          await backend.collaboratorsSave(message.collaborators);
          notice = t("Collaborator settings saved.");
          break;
        case "identitySave":
          await backend.identitySave(message.name, message.email);
          notice = t("Commit identity saved.");
          break;
      }
      await this.loadSettings();
      await this.refresh();
      this.post({ type: "workspaceChanged", resetCommit: false });
      this.post({ type: "notice", message: notice });
    } catch (error) {
      this.postError(error);
    } finally {
      this.actionBusy = false;
    }
  }

  private async ensureBackend(): Promise<BackendClient> {
    const root = workspaceRoot();
    if (!root) {
      throw new Error(t("Open a Git repository folder first."));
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
    // Serialize every refresh instead of dropping concurrent ones. A commit
    // awaits this call, so it must read the post-commit state before resolving.
    this.refreshChain = this.refreshChain
      .catch(() => undefined)
      .then(() => this.performRefresh());
    return this.refreshChain;
  }

  private async performRefresh(): Promise<void> {
    if (!this.view) {
      return;
    }
    this.post({ type: "busy", busy: true });
    try {
      const backend = await this.ensureBackend();
      const state = await backend.tasks();
      this.lastState = state;
      this.updateBadge(state);
      this.post({ type: "state", state });
    } catch (error) {
      const root = workspaceRoot();
      const keepState = this.backendRoot && this.backendRoot === root ? this.lastState : null;
      this.updateBadge(keepState);
      this.post({ type: "state", state: keepState, error: describeError(error) });
    } finally {
      this.post({ type: "busy", busy: false });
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
        throw new Error(t("Binary files do not support text comparison."));
      }
      if (content.before.tooLarge || content.after.tooLarge) {
        throw new Error(t("The file is too large to open as a diff in the editor."));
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
      this.post({ type: "notice", message: t("Committed {0}{1}", result.head.oid.slice(0, 7), label) });
      await this.refresh();
    } catch (error) {
      this.postError(error);
    }
  }

  private async actionSnapshot(backend: BackendClient, expectedHead: CommitActionHead) {
    const snapshot = await backend.history(1);
    if (!expectedHead.oid || snapshot.head !== expectedHead.oid || (snapshot.branch || null) !== expectedHead.branch) {
      throw new Error(t("The current branch or commit has changed; refresh and retry."));
    }
    return snapshot;
  }

  private async chooseBranch(branches: LocalBranch[], title: string, placeHolder: string): Promise<LocalBranch | null> {
    if (branches.length === 1) {
      return branches[0];
    }
    const picked = await vscode.window.showQuickPick(
      branches.map((branch) => ({ label: branch.name, description: t("Local branch"), branch })),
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
          return { message: t("The current files already match commit {0}; no restore needed", short), resetCommit: false, refreshTasks: false };
        }
        const listed = plan.files.slice(0, 30).map((file) => `${file.statusName}  ${file.path}`);
        if (plan.files.length > 30) {
          listed.push(t("… and {0} more files", plan.files.length - 30));
        }
        const detail = [
          t("Restore working tree contents to commit {0} ({1}) and add a restore commit without rewriting existing history.", short, plan.target.subject),
          t("The following {0} files will change:", plan.files.length),
          ...listed,
        ].join("\n");
        const choice = await vscode.window.showWarningMessage(
          t("Restore the working tree to commit {0}?", short),
          { modal: true, detail },
          t("Restore and create a restore commit"),
        );
        if (!choice) {
          return null;
        }
        const result = await backend.restoreCommit({ oid: message.oid, expectedHead });
        if (!result.changed) {
          return { message: t("The current files already match commit {0}; no restore needed", short), resetCommit: false, refreshTasks: false };
        }
        return {
          message: t("Restored to commit {0} and created restore commit {1}", short, result.head.oid.slice(0, 7)),
          resetCommit: true,
          refreshTasks: true,
        };
      }
      case "createBranch": {
        const name = await vscode.window.showInputBox({
          title: t("Create branch from this commit"),
          prompt: t("Create branch based on commit {0}", short),
          placeHolder: t("e.g. feature/driver"),
          validateInput: (value) => {
            const trimmed = value.trim();
            if (!trimmed) {
              return t("Enter a branch name");
            }
            if (trimmed.startsWith("-")) {
              return t("A branch name cannot start with -");
            }
            return undefined;
          },
        });
        if (name === undefined) {
          return null;
        }
        const branchName = name.trim();
        const choice = await vscode.window.showInformationMessage(
          t("Create branch \"{1}\" based on commit {0}?", short, branchName),
          {
            modal: true,
            detail: t("Create and switch checks out this commit's working tree immediately; Create only leaves the current working tree and HEAD untouched."),
          },
          t("Create and switch"),
          t("Create only"),
        );
        if (!choice) {
          return null;
        }
        const switchBranch = choice === t("Create and switch");
        const result = await backend.createBranch({
          name: branchName,
          startOid: message.oid,
          switch: switchBranch,
          expectedHead,
        });
        return {
          message: switchBranch ? t("Created and switched to branch {0}", result.name) : t("Created branch {0}", result.name),
          resetCommit: switchBranch,
          refreshTasks: true,
        };
      }
      case "switchBranch": {
        const branches = snapshot.localBranches.filter((branch) => branch.oid === message.oid && !branch.current);
        if (branches.length === 0) {
          throw new Error(t("This commit has no other local branch to switch to."));
        }
        const branch = await this.chooseBranch(branches, t("Switch branch"), t("Select the local branch to switch to"));
        if (!branch) {
          return null;
        }
        const context = await backend.commitContext([]);
        if (context.attribution.pending.length > 0) {
          const pending = context.attribution.pending.map((item) => `${item.agentId} ${item.count}`).join("、");
          const confirm = await vscode.window.showWarningMessage(
            t("The current branch still has Agent file claims ({0})", pending),
            {
              modal: true,
              detail: t("After switching to branch {0}, these claims stay on the original branch but are inactive; coming back re-checks the file contents.", branch.name),
            },
            t("Switch anyway"),
          );
          if (!confirm) {
            return null;
          }
        }
        const result = await backend.switchBranch({ name: branch.name, expectedHead });
        return {
          message: t("Switched to branch {0}", result.head.branch ?? result.name),
          resetCommit: true,
          refreshTasks: true,
        };
      }
      case "mergeBranch": {
        if (!snapshot.branch || snapshot.detached) {
          throw new Error(t("HEAD is not on a branch; branches cannot be merged."));
        }
        const branches = snapshot.localBranches.filter((branch) => branch.oid === message.oid && !branch.current);
        if (branches.length === 0) {
          throw new Error(t("This commit has no other local branch to merge into the current branch."));
        }
        const branch = await this.chooseBranch(branches, t("Merge branch"), t("Select the local branch to merge into the current branch"));
        if (!branch) {
          return null;
        }
        const confirm = await vscode.window.showWarningMessage(
          t("Merge branch {0} into the current branch {1}?", branch.name, snapshot.branch),
          {
            modal: true,
            detail: t("Merging requires a clean working tree. If conflicts occur, resolve them in the IDE's built-in Git or the desktop client, or abort the merge."),
          },
          t("Merge"),
        );
        if (!confirm) {
          return null;
        }
        const result = await backend.mergeBranch({ name: branch.name, expectedHead });
        return {
          message: t("Merged branch {0} into {1}", branch.name, result.head.branch ?? snapshot.branch),
          resetCommit: true,
          refreshTasks: true,
        };
      }
      case "deleteBranch": {
        if (!snapshot.branch || snapshot.detached) {
          throw new Error(t("HEAD is not on a branch; local branches cannot be deleted."));
        }
        const branches = snapshot.localBranches.filter((branch) => branch.oid === message.oid && !branch.current);
        if (branches.length === 0) {
          throw new Error(t("This commit has no other local branch to delete."));
        }
        const branch = await this.chooseBranch(branches, t("Delete branch"), t("Select the local branch to delete"));
        if (!branch) {
          return null;
        }
        const confirm = await vscode.window.showWarningMessage(
          t("Delete local branch {0}?", branch.name),
          {
            modal: true,
            detail: t("Only local branches merged into the current branch {0} are deleted; unmerged branches or branches checked out in another worktree are kept.", snapshot.branch),
          },
          t("Delete branch"),
        );
        if (!confirm) {
          return null;
        }
        const result = await backend.deleteBranch({ name: branch.name, expectedHead });
        return {
          message: t("Deleted local branch {0}", result.name),
          resetCommit: false,
          refreshTasks: true,
        };
      }
      case "classify": {
        if (snapshot.roleOptions.length === 0) {
          throw new Error(t("No attribution roles are available."));
        }
        const picked = await vscode.window.showQuickPick(
          snapshot.roleOptions.map((role) => ({
            label: role.name,
            description: role.role === "mine"
              ? t("Personal commit")
              : role.role.startsWith("agent:")
                ? "Agent"
                : role.role === "other"
                  ? t("Other")
                  : t("Pending attribution"),
            role,
          })),
          { title: t("Attribute commit {0}", short), placeHolder: t("Select the attribution of this commit") },
        );
        if (!picked) {
          return null;
        }
        const result = await backend.classifyCommit({ oid: message.oid, role: picked.role.role });
        return {
          message: t("Attributed commit {0} to {1}", short, result.roleName),
          resetCommit: false,
          refreshTasks: false,
        };
      }
      case "clearClassification": {
        await backend.classifyCommit({ oid: message.oid, role: "" });
        return {
          message: t("Cleared the local attribution of commit {0}", short),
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
      this.post({ type: "error", message: t("Another commit operation is in progress; please wait.") });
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

  private updateFrequency(): UpdateFrequency {
    const value = vscode.workspace.getConfiguration("gitWorkBench").get<string>("updateCheckFrequency", "daily");
    return UPDATE_FREQUENCIES.includes(value as UpdateFrequency) ? value as UpdateFrequency : "daily";
  }

  private async autoCheckUpdates(): Promise<void> {
    if (this.updateBusy) {
      return;
    }
    const frequency = this.updateFrequency();
    if (frequency === "never") {
      return;
    }
    const last = this.storage.get<number>(UPDATE_LAST_CHECK_KEY, 0) ?? 0;
    if (!isCheckDue(last, frequency, Date.now())) {
      return;
    }
    await this.checkUpdates(false, true);
  }

  async checkUpdates(notify = false, auto = false): Promise<void> {
    if (this.updateBusy) {
      return;
    }
    this.updateBusy = true;
    try {
      const config = vscode.workspace.getConfiguration("gitWorkBench");
      const result = await checkForUpdates(this.version, config.get<string>("updateFeedUrl", ""));
      if (notify || (auto && result.available)) {
        if (result.available) {
          const choice = await vscode.window.showInformationMessage(
            t("New version {0} is available (current {1}).", result.latest, result.current),
            t("Open release page"),
          );
          if (choice && result.url) {
            await this.openUpdateUrl(result.url);
          }
        } else if (notify) {
          void vscode.window.showInformationMessage(t("You are up to date ({0}).", result.current));
        }
      }
    } catch (error) {
      const message = t("Could not check for updates: {0}", describeError(error));
      if (notify) {
        void vscode.window.showErrorMessage(message);
      } else if (auto) {
        this.output.appendLine(message);
      }
    } finally {
      this.updateBusy = false;
      void this.storage.update(UPDATE_LAST_CHECK_KEY, Date.now());
    }
  }

  private async openUpdateUrl(value: string): Promise<void> {
    const target = vscode.Uri.parse(value);
    if (target.scheme !== "http" && target.scheme !== "https") {
      throw new Error(t("Invalid update information."));
    }
    await vscode.env.openExternal(target);
  }

  async openDesktop(): Promise<void> {
    try {
      const root = workspaceRoot();
      if (!root) {
        throw new Error(t("Open a Git repository folder first."));
      }
      const config = vscode.workspace.getConfiguration("gitWorkBench");
      await launchDesktop({
        root,
        desktopCommand: config.get<string>("desktopCommand", ""),
        backendCommand: config.get<string>("backendCommand", ""),
        pythonPath: config.get<string>("pythonPath", "python"),
      });
      this.post({ type: "notice", message: t("Launched the Git Workbench desktop client.") });
    } catch (error) {
      this.postError(error);
    }
  }

  private async handleMessage(message: WebviewToHostMessage): Promise<void> {
    switch (message.type) {
      case "ready":
        this.startPolling();
        this.postConfig();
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
      case "loadSettings":
        await this.loadSettings();
        return;
      case "setConfig":
        await this.setConfig(message.key, message.value);
        return;
      case "checkUpdates":
        await this.checkUpdates(true);
        this.post({ type: "operationDone" });
        return;
      case "remoteAdd":
      case "defaultRemote":
      case "fetchRemote":
      case "setUpstream":
      case "pushBranch":
      case "collaboratorsSave":
      case "identitySave":
        await this.handleSettingsAction(message);
        return;
    }
  }

  private requireTask(taskPath: string): TaskItem {
    const task = this.lastState?.tasks.find((item) => item.path === taskPath);
    if (!task) {
      throw new Error(t("The task no longer exists; refresh and retry."));
    }
    return task;
  }

  private async openTaskFile(taskPath: string, relativePath: string): Promise<void> {
    try {
      const task = this.requireTask(taskPath);
      if (task.missing) {
        throw new Error(t("This worktree directory does not exist."));
      }
      const rootPath = path.resolve(task.path);
      const target = path.resolve(rootPath, relativePath);
      if (!isInside(rootPath, target)) {
        throw new Error(t("The file path is outside this worktree."));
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
        throw new Error(t("This worktree directory does not exist."));
      }
      // Like built-in Git "open worktree": open the worktree directory in a new window.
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
<html lang="${activeLanguage() === "zh" ? "zh-CN" : "en"}">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}'; img-src ${webview.cspSource} data:;">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <link rel="stylesheet" href="${styleUri}">
</head>
<body>
  <div id="app"></div>
  <script nonce="${nonce}">window.__GIT_WORKBENCH_LANGUAGE__ = ${JSON.stringify(activeLanguage())};</script>
  <script nonce="${nonce}" type="module" src="${scriptUri}"></script>
</body>
</html>`;
  }

  dispose(): void {
    if (this.refreshTimer) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = undefined;
    }
    if (this.updateStartTimer) {
      clearTimeout(this.updateStartTimer);
      this.updateStartTimer = undefined;
    }
    if (this.updatePollTimer) {
      clearInterval(this.updatePollTimer);
      this.updatePollTimer = undefined;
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
  const output = vscode.window.createOutputChannel(t("Git Workbench"));
  const diffs = new DiffContentProvider();
  const version = String(context.extension.packageJSON.version ?? "0");
  const provider = new WorkbenchProvider(context.extensionUri, version, context.globalState, output, diffs);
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
    vscode.commands.registerCommand("gitWorkBench.checkUpdates", () => provider.checkUpdates(true)),
  );
  void provider.attachGit();
}

export function deactivate(): void {
  // Resources are released by the extension context subscriptions.
}
