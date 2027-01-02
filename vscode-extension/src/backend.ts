import * as cp from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import * as readline from "node:readline";
import type {
  BranchActionResult,
  ClassifyResult,
  CommitActionHead,
  CommitContextState,
  CommitFileContentState,
  CommitFilesState,
  CommitIdentity,
  CommitResult,
  HistoryState,
  RestorePlan,
  RestoreResult,
  SettingsState,
  TaskPanelState,
} from "./protocol";
import { t } from "./i18n";

interface PendingRequest {
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}

export interface BackendOptions {
  command: string;
  pythonPath: string;
  repoRoot: string;
  log: (line: string) => void;
}

const REQUEST_TIMEOUT_MS = 300_000;

export function splitCommand(value: string): string[] {
  const tokens: string[] = [];
  let current = "";
  let quote = "";
  for (const char of value.trim()) {
    if (quote) {
      if (char === quote) {
        quote = "";
      } else {
        current += char;
      }
    } else if (char === '"' || char === "'") {
      quote = char;
    } else if (/\s/.test(char)) {
      if (current) {
        tokens.push(current);
        current = "";
      }
    } else {
      current += char;
    }
  }
  if (current) {
    tokens.push(current);
  }
  return tokens;
}

export function findOnPath(name: string): string | undefined {
  const directories = (process.env.PATH ?? "").split(path.delimiter).filter(Boolean);
  const extensions = process.platform === "win32"
    ? (process.env.PATHEXT ?? ".EXE;.CMD;.BAT;.COM").split(";").filter(Boolean)
    : [""];
  for (const directory of directories) {
    for (const suffix of name.toLowerCase().endsWith(".exe") ? [""] : extensions) {
      const candidate = path.join(directory, name + suffix);
      try {
        if (fs.statSync(candidate).isFile()) {
          return candidate;
        }
      } catch {
        // Try the next PATH entry.
      }
    }
  }
  return undefined;
}

function resolveCommand(options: BackendOptions): string[] {
  const configured = splitCommand(options.command);
  if (configured.length > 0) {
    return configured;
  }
  const executable = findOnPath("git-workbench.exe") ?? findOnPath("git-workbench") ?? findOnPath("git-workbench.cmd");
  if (executable) {
    return [executable, "serve"];
  }
  return [options.pythonPath, "-m", "git_workbench.serve"];
}

export class BackendClient {
  private readonly child: cp.ChildProcessWithoutNullStreams;
  private readonly pending = new Map<number, PendingRequest>();
  private nextId = 1;
  private closed = false;

  constructor(private readonly options: BackendOptions) {
    const [program, ...args] = resolveCommand(options);
    options.log(t("Starting sidecar: {0} {1} (cwd {2})", program, args.join(" "), options.repoRoot));
    this.child = cp.spawn(program, args, {
      cwd: options.repoRoot,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: "utf-8" },
    });
    this.child.on("error", (error) => this.failAll(new Error(t("Could not start the sidecar service: {0}", error.message))));
    this.child.on("exit", (code, signal) => {
      if (!this.closed) {
        this.options.log(t("Sidecar exited (code={0}, signal={1})", code ?? "null", signal ?? "null"));
      }
      this.failAll(new Error(t("The sidecar service exited; click Refresh to retry.")));
    });
    this.child.stderr.on("data", (chunk: Buffer) => {
      const text = chunk.toString("utf-8").trim();
      if (text) {
        this.options.log(text);
      }
    });
    const lines = readline.createInterface({ input: this.child.stdout });
    lines.on("line", (line) => this.handleLine(line));
  }

  get alive(): boolean {
    return !this.closed && this.child.exitCode === null && !this.child.killed;
  }

  private handleLine(line: string): void {
    const raw = line.trim();
    if (!raw) {
      return;
    }
    let response: { id?: number | null; ok?: boolean; result?: unknown; error?: string; details?: string };
    try {
      response = JSON.parse(raw);
    } catch {
      this.options.log(t("Could not parse sidecar output: {0}", raw));
      return;
    }
    if (typeof response.id !== "number") {
      return;
    }
    const pending = this.pending.get(response.id);
    if (!pending) {
      return;
    }
    clearTimeout(pending.timer);
    this.pending.delete(response.id);
    if (response.ok) {
      pending.resolve(response.result);
    } else {
      const details = response.details ? `\n${response.details}` : "";
      pending.reject(new Error(t("{0}{1}", response.error ?? t("Sidecar operation failed"), details)));
    }
  }

  private failAll(error: Error): void {
    const entries = [...this.pending.values()];
    this.pending.clear();
    for (const pending of entries) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
  }

  request<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    if (!this.alive) {
      return Promise.reject(new Error(t("The sidecar service is unavailable; click Refresh to retry.")));
    }
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(t("Sidecar request timed out: {0}", method)));
      }, REQUEST_TIMEOUT_MS);
      this.pending.set(id, { resolve: resolve as (value: unknown) => void, reject, timer });
      const payload = JSON.stringify({ id, method, params });
      this.options.log(`-> ${payload}`);
      this.child.stdin.write(`${payload}\n`, "utf-8", (error) => {
        if (error) {
          const pending = this.pending.get(id);
          if (pending) {
            clearTimeout(pending.timer);
            this.pending.delete(id);
            pending.reject(new Error(t("Could not send sidecar request: {0}", error.message)));
          }
        }
      });
    });
  }

  async open(pathname: string): Promise<TaskPanelState> {
    await this.request("hello");
    return this.request<TaskPanelState>("open", { path: pathname });
  }

  tasks(): Promise<TaskPanelState> {
    return this.request<TaskPanelState>("tasks");
  }

  history(limit: number): Promise<HistoryState> {
    return this.request<HistoryState>("history", { limit });
  }

  commitFiles(oid: string): Promise<CommitFilesState> {
    return this.request<CommitFilesState>("commit_files", { oid });
  }

  commitFileContent(oid: string, filePath: string): Promise<CommitFileContentState> {
    return this.request<CommitFileContentState>("commit_file_content", { oid, path: filePath });
  }

  commitContext(paths: string[]): Promise<CommitContextState> {
    return this.request<CommitContextState>("commit_context", { paths });
  }

  commit(args: {
    paths: string[];
    message: string;
    identity: CommitIdentity;
    expectedHead: CommitActionHead;
  }): Promise<CommitResult> {
    return this.request<CommitResult>("commit", args);
  }

  createBranch(args: {
    name: string;
    startOid: string;
    switch: boolean;
    expectedHead: CommitActionHead;
  }): Promise<BranchActionResult> {
    return this.request<BranchActionResult>("branch_create", args);
  }

  switchBranch(args: { name: string; expectedHead: CommitActionHead }): Promise<BranchActionResult> {
    return this.request<BranchActionResult>("branch_switch", args);
  }

  mergeBranch(args: { name: string; expectedHead: CommitActionHead }): Promise<BranchActionResult> {
    return this.request<BranchActionResult>("branch_merge", args);
  }

  deleteBranch(args: { name: string; expectedHead: CommitActionHead }): Promise<BranchActionResult> {
    return this.request<BranchActionResult>("branch_delete", args);
  }

  restorePlan(args: { oid: string; expectedHead: CommitActionHead }): Promise<RestorePlan> {
    return this.request<RestorePlan>("restore_plan", args);
  }

  restoreCommit(args: { oid: string; expectedHead: CommitActionHead }): Promise<RestoreResult> {
    return this.request<RestoreResult>("restore_commit", args);
  }

  classifyCommit(args: { oid: string; role: string }): Promise<ClassifyResult> {
    return this.request<ClassifyResult>("classify_commit", args);
  }

  settings(): Promise<SettingsState> {
    return this.request<SettingsState>("settings");
  }

  remoteAdd(name: string, url: string): Promise<unknown> {
    return this.request("remote_add", { name, url });
  }

  defaultRemote(name: string): Promise<unknown> {
    return this.request("default_remote", { name });
  }

  fetchRemote(remote: string, prune = false): Promise<unknown> {
    return this.request("fetch", { remote, prune });
  }

  setUpstream(args: { remote: string; branch: string; expectedHead: CommitActionHead }): Promise<unknown> {
    return this.request("set_upstream", args);
  }

  pushBranch(args: {
    remote: string;
    branch: string;
    source: string;
    setUpstream: boolean;
    expectedHead: CommitActionHead;
  }): Promise<unknown> {
    return this.request("push", args);
  }

  collaboratorsSave(collaborators: Record<string, unknown>): Promise<unknown> {
    return this.request("collaborators_save", { collaborators });
  }

  identitySave(name: string, email: string): Promise<unknown> {
    return this.request("identity_save", { name, email });
  }

  dispose(): void {
    if (this.closed) {
      return;
    }
    this.closed = true;
    this.failAll(new Error(t("The sidecar service has closed.")));
    this.child.stdin.end();
    this.child.kill();
  }
}
