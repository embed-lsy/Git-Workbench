import "./style.css";
import { translate, type Language } from "./messages";
import type {
  ChangeItem,
  CommitAction,
  CommitActionHead,
  CommitContextState,
  CommitFile,
  CommitFilesState,
  CommitIdentity,
  HistoryCommit,
  HistoryState,
  HostToWebviewMessage,
  SettingsState,
  TaskItem,
  TaskPanelState,
  WebviewToHostMessage,
} from "../protocol";

declare global {
  interface Window {
    __GIT_WORKBENCH_LANGUAGE__?: Language;
  }
}

function t(text: string, ...args: Array<string | number>): string {
  return translate(window.__GIT_WORKBENCH_LANGUAGE__ ?? "en", text, ...args);
}

declare function acquireVsCodeApi(): {
  postMessage(message: WebviewToHostMessage): void;
};

const vscode = acquireVsCodeApi();
const app = document.getElementById("app") as HTMLElement;

type Tab = "tasks" | "commit" | "settings";

interface SettingsAgentDraft {
  id: string;
  name: string;
  email: string;
  aliases: string[];
  marker: string;
  nameAliases: string[];
}

interface SettingsDraft {
  defaultRemote: string;
  newRemoteName: string;
  newRemoteUrl: string;
  upstreamRemote: string;
  upstreamBranch: string;
  mine: string;
  agents: SettingsAgentDraft[];
  identityName: string;
  identityEmail: string;
}

interface FocusInfo {
  key: string;
  start?: number;
  end?: number;
}

interface CommitFileEntry {
  loading: boolean;
  files: CommitFilesState | null;
  error: string;
}

interface ContextMenuState {
  oid: string;
  x: number;
  y: number;
}

const HISTORY_PAGE = 60;
const HISTORY_MAX = 200;

let panel: TaskPanelState | null = null;
let error: string | null = null;
let notice: string | null = null;
let tasksBusy = false;
let activeTab: Tab = "tasks";
let lastRoot: string | null = null;
let lastMainHead: string | null = null;
let lastWorkspaceSignature = "";
let commitContextStale = false;
let resetScroll = false;
let noticeTimer: number | undefined;

let history: HistoryState | null = null;
let historyError: string | null = null;
let historyLoading = false;
let historyLimit = HISTORY_PAGE;
let expandedOid: string | null = null;
let contextMenu: ContextMenuState | null = null;
const filesCache = new Map<string, CommitFileEntry>();

let commitContext: CommitContextState | null = null;
let contextError: string | null = null;
let contextLoading = false;
let attributionReady = false;
let pendingContextKey = "";
let lastForcedId: string | null = null;
let selectedPaths = new Set<string>();
let commitMessage = "";
let commitBusy = false;
let desktopBusy = false;
let dialogOpen = false;
let dialogKind: "me" | "agent" | "push" | "upstream" | null = null;
let dialogAgentId: string | null = null;
let showRemoteBranches = true;
let remoteDialogBranch = "";
let remoteDialogRemote = "";
let remoteDialogTarget = "";
let remoteDialogUpstream = false;
let settings: SettingsState | null = null;
let settingsError: string | null = null;
let settingsBusy = false;
let configLanguage = "auto";
let configFrequency: "daily" | "weekly" | "monthly" | "never" = "daily";
let configRefreshInterval = 15;
let settingsDraft: SettingsDraft | null = null;
let settingsDirty = false;

interface MessageTrailers {
  assisted: string[];
  legacy: string[];
}

function send(message: WebviewToHostMessage): void {
  vscode.postMessage(message);
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

const REF_ICONS: Record<string, string> = {
  local:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3" fill="currentColor" stroke="none"/></svg>',
  remote:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/></svg>',
  tag:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><circle cx="7" cy="7" r="1" fill="currentColor" stroke="none"/></svg>',
};

function refIcon(kind: string): HTMLSpanElement {
  const icon = el("span", "ref-badge-icon");
  icon.innerHTML = REF_ICONS[kind] ?? "";
  icon.setAttribute("aria-hidden", "true");
  return icon;
}

function button(text: string, className: string, action: () => void, disabled = false): HTMLButtonElement {
  const control = el("button", className, text);
  control.type = "button";
  control.disabled = disabled;
  control.addEventListener("click", () => action());
  return control;
}

function basename(value: string): string {
  const parts = value.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? value;
}

function sameId(left: string, right: string): boolean {
  return left.toLowerCase() === right.toLowerCase();
}

function pathsKey(list: string[]): string {
  return JSON.stringify([...new Set(list)].sort());
}

function taskLabel(task: TaskItem): string {
  if (task.isMain) {
    return t("Main worktree");
  }
  return task.module || basename(task.path) || task.path;
}

function pendingText(task: TaskItem): string {
  if (task.pending.length === 0) {
    return "";
  }
  return task.pending.map((item) => `${item.agentId} ${item.count}`).join("、");
}

function captureFocus(): FocusInfo | null {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement)) {
    return null;
  }
  const key = active.dataset.focusKey;
  if (!key) {
    return null;
  }
  if (active instanceof HTMLTextAreaElement) {
    return { key, start: active.selectionStart ?? undefined, end: active.selectionEnd ?? undefined };
  }
  return { key };
}

function restoreFocus(info: FocusInfo | null): boolean {
  if (!info) {
    return false;
  }
  let target: HTMLElement | undefined;
  app.querySelectorAll<HTMLElement>("[data-focus-key]").forEach((node) => {
    if (!target && node.dataset.focusKey === info.key) {
      target = node;
    }
  });
  if (!target) {
    return false;
  }
  target.focus({ preventScroll: true });
  if (target instanceof HTMLTextAreaElement && info.start !== undefined && info.end !== undefined) {
    try {
      target.setSelectionRange(info.start, info.end);
    } catch {
      // Ignore ranges rejected by the browser.
    }
  }
  return true;
}

function setNotice(message: string): void {
  notice = message;
  if (noticeTimer !== undefined) {
    window.clearTimeout(noticeTimer);
  }
  noticeTimer = window.setTimeout(() => {
    notice = null;
    noticeTimer = undefined;
    render();
  }, 4500);
}

function resetCommitState(): void {
  history = null;
  historyError = null;
  historyLoading = false;
  historyLimit = HISTORY_PAGE;
  expandedOid = null;
  contextMenu = null;
  filesCache.clear();
  commitContext = null;
  contextError = null;
  contextLoading = false;
  attributionReady = false;
  pendingContextKey = "";
  lastForcedId = null;
  selectedPaths = new Set<string>();
  commitMessage = "";
  commitBusy = false;
  dialogOpen = false;
  dialogKind = null;
  dialogAgentId = null;
  lastMainHead = null;
  lastWorkspaceSignature = "";
  commitContextStale = false;
}

function workspaceSignature(state: TaskPanelState | null): string {
  if (!state) {
    return "";
  }
  return state.tasks.map((task) =>
    `${task.key}:${task.head}:${task.changed}:${task.clean ? 1 : 0}:${task.conflict ? 1 : 0}`).join("|");
}

function pendingChangeCount(): number {
  return panel?.tasks.find((task) => task.isMain)?.changed ?? 0;
}

function selectedPathList(): string[] {
  if (commitContext) {
    return commitContext.changes.map((change) => change.path).filter((path) => selectedPaths.has(path));
  }
  return [...selectedPaths];
}

function requestContext(): void {
  const paths = selectedPathList();
  pendingContextKey = pathsKey(paths);
  contextLoading = true;
  contextError = null;
  attributionReady = false;
  commitContextStale = false;
  send({ type: "loadCommitContext", paths });
}

function requestHistory(): void {
  historyLoading = true;
  historyError = null;
  send({ type: "loadHistory", limit: historyLimit });
}

function parseTrailers(message: string): MessageTrailers {
  const assisted: string[] = [];
  const legacy: string[] = [];
  const seenAssisted = new Set<string>();
  const seenLegacy = new Set<string>();
  for (const rawLine of message.split(/\r?\n/)) {
    const line = rawLine.replace(/\s+$/, "");
    const assistedMatch = /^Assisted-by:\s*([^\r\n]+?)\s*$/i.exec(line);
    if (assistedMatch) {
      const raw = assistedMatch[1].trim();
      const name = raw.split(":")[0].trim();
      const key = name.toLowerCase();
      if (name && !seenAssisted.has(key)) {
        seenAssisted.add(key);
        assisted.push(name);
      }
    }
    const legacyMatch = /^Agent:\s*([^\r\n]+?)\s*$/i.exec(line);
    if (legacyMatch) {
      const value = legacyMatch[1].trim();
      const key = value.toLowerCase();
      if (value && !seenLegacy.has(key)) {
        seenLegacy.add(key);
        legacy.push(value);
      }
    }
  }
  return { assisted, legacy };
}

function dialogMessageConflict(
  kind: "me" | "agent",
  agentId: string | null,
  ctx: CommitContextState,
): boolean {
  const trailers = parseTrailers(commitMessage);
  if (kind === "me") {
    return trailers.assisted.length > 0 || trailers.legacy.length > 0;
  }
  const agent = ctx.identities.agents.find((item) => agentId !== null && sameId(item.id, agentId));
  if (!agent) {
    return false;
  }
  if (trailers.assisted.length > 0) {
    const allowed = agent.name.trim().toLowerCase();
    return !trailers.assisted.every((name) => name.trim().toLowerCase() === allowed);
  }
  if (trailers.legacy.length > 0) {
    const allowed = agent.id.trim().toLowerCase();
    return !trailers.legacy.every((value) => value.trim().toLowerCase() === allowed);
  }
  return false;
}

function applyAttribution(ctx: CommitContextState): void {
  if (!dialogOpen) {
    return;
  }
  const forced = ctx.attribution.forcedAgent;
  if (forced) {
    dialogKind = "agent";
    dialogAgentId = forced.id;
    lastForcedId = forced.id;
    return;
  }
  if (lastForcedId) {
    dialogKind = null;
    dialogAgentId = ctx.identities.agents.length === 1 ? ctx.identities.agents[0].id : null;
    lastForcedId = null;
    return;
  }
  if (dialogKind === "agent" && dialogAgentId) {
    if (!ctx.identities.agents.some((agent) => sameId(agent.id, dialogAgentId ?? ""))) {
      dialogAgentId = ctx.identities.agents.length === 1 ? ctx.identities.agents[0].id : null;
    }
  }
}

function canOpenCommitDialog(): boolean {
  if (commitBusy || !attributionReady || !commitContext) {
    return false;
  }
  const ctx = commitContext;
  if (!ctx.head.branch || ctx.operation || ctx.changes.some((change) => change.conflicted)) {
    return false;
  }
  return selectedPathList().length > 0 && commitMessage.trim().length > 0;
}

function syncCommitButton(): void {
  const submit = document.getElementById("commit-submit");
  if (submit instanceof HTMLButtonElement) {
    submit.disabled = !canOpenCommitDialog();
  }
}

function dialogAgent(ctx: CommitContextState) {
  if (!dialogAgentId) {
    return null;
  }
  return ctx.identities.agents.find((agent) => sameId(agent.id, dialogAgentId ?? "")) ?? null;
}

function dialogCanSubmit(): boolean {
  if (!dialogOpen || commitBusy || !attributionReady || !commitContext) {
    return false;
  }
  const ctx = commitContext;
  if (ctx.attribution.error) {
    return false;
  }
  if (!ctx.head.branch || ctx.operation || ctx.changes.some((change) => change.conflicted)) {
    return false;
  }
  if (selectedPathList().length === 0 || commitMessage.trim().length === 0) {
    return false;
  }
  const forced = ctx.attribution.forcedAgent;
  let kind: "me" | "agent";
  if (forced) {
    if (dialogKind !== "agent" || !dialogAgentId || !sameId(dialogAgentId, forced.id)) {
      return false;
    }
    kind = "agent";
  } else if (dialogKind === "me") {
    kind = "me";
  } else if (dialogKind === "agent") {
    if (!dialogAgent(ctx)) {
      return false;
    }
    kind = "agent";
  } else {
    return false;
  }
  return !dialogMessageConflict(kind, dialogAgentId, ctx);
}

function dialogDetail(ctx: CommitContextState): { text: string; error: boolean } {
  const forced = ctx.attribution.forcedAgent;
  const agent = dialogAgent(ctx);
  const trailers = parseTrailers(commitMessage);
  const hasTrailer = trailers.assisted.length > 0 || trailers.legacy.length > 0;
  const conflict = dialogKind === "agent" && agent !== null
    && dialogMessageConflict("agent", agent.id, ctx);
  if (ctx.attribution.error) {
    return { text: ctx.attribution.error, error: true };
  }
  if (forced) {
    return {
      text: t("Automatically used \"{0}\" from file claims or worktree assignment; the commit message will include Assisted-by: {1}. The author is still you.", forced.name, forced.name),
      error: false,
    };
  }
  if (dialogKind === "me" && hasTrailer) {
    return { text: t("The commit message has an Agent marker that conflicts with a personal commit. Remove it."), error: false };
  }
  if (ctx.identities.agents.length === 0) {
    return { text: t("You can add an Agent under Settings → Collaborators."), error: false };
  }
  if (dialogKind === "agent" && agent === null) {
    return { text: t("Select the Agent for this commit."), error: false };
  }
  if (conflict) {
    return { text: t("The commit message already contains another or conflicting Agent marker; edit it before committing."), error: false };
  }
  if (dialogKind === "agent" && agent !== null) {
    return {
      text: t("Assisted-by: {0} will be appended to the commit message. Author and committer still record your own Git identity.", agent.name),
      error: false,
    };
  }
  if (dialogKind === "me") {
    return { text: t("Both author and committer record your own Git identity."), error: false };
  }
  return { text: t("Choose the attribution for this commit: yourself or an Agent."), error: false };
}

function openCommitDialog(): void {
  if (!canOpenCommitDialog() || !commitContext) {
    return;
  }
  const ctx = commitContext;
  const forced = ctx.attribution.forcedAgent;
  contextMenu = null;
  dialogOpen = true;
  if (forced) {
    dialogKind = "agent";
    dialogAgentId = forced.id;
    lastForcedId = forced.id;
  } else {
    dialogKind = null;
    dialogAgentId = ctx.identities.agents.length === 1 ? ctx.identities.agents[0].id : null;
    lastForcedId = null;
  }
  render();
}

function closeCommitDialog(): void {
  if (commitBusy) {
    return;
  }
  dialogOpen = false;
  dialogKind = null;
  dialogAgentId = null;
  lastForcedId = null;
}

function submitCommit(): void {
  if (!dialogCanSubmit() || !commitContext) {
    return;
  }
  const ctx = commitContext;
  const forced = ctx.attribution.forcedAgent;
  const paths = selectedPathList();
  const expectedHead = ctx.head;
  const message = commitMessage.trim();
  let chosen: CommitIdentity;
  if (forced) {
    chosen = { kind: "agent", id: forced.id };
  } else if (dialogKind === "me") {
    chosen = { kind: "me" };
  } else {
    chosen = { kind: "agent", id: dialogAgentId ?? "" };
  }
  dialogOpen = false;
  dialogKind = null;
  dialogAgentId = null;
  lastForcedId = null;
  commitBusy = true;
  render();
  send({ type: "commit", paths, message, identity: chosen, expectedHead });
}

function toggleCommit(oid: string): void {
  contextMenu = null;
  if (expandedOid === oid) {
    expandedOid = null;
    render();
    return;
  }
  expandedOid = oid;
  ensureFiles(oid);
  render();
}

function ensureFiles(oid: string, force = false): void {
  const existing = filesCache.get(oid);
  if (!force && existing && (existing.loading || existing.files || existing.error)) {
    return;
  }
  filesCache.set(oid, { loading: true, files: existing?.files ?? null, error: "" });
  send({ type: "loadCommitFiles", oid });
}

function openContextMenu(oid: string, x: number, y: number): void {
  if (!history || !history.commits.some((commit) => commit.oid === oid)) {
    return;
  }
  contextMenu = { oid, x, y };
  render();
}

function closeContextMenu(restoreRow = false): void {
  if (!contextMenu) {
    return;
  }
  const oid = contextMenu.oid;
  contextMenu = null;
  render();
  if (restoreRow) {
    app.querySelector<HTMLElement>(`[data-focus-key="commit:${oid}"]`)?.focus({ preventScroll: true });
  }
}

function triggerCommitAction(action: CommitAction): void {
  if (!contextMenu || !history || !history.head) {
    return;
  }
  const oid = contextMenu.oid;
  const expectedHead: CommitActionHead = { branch: history.branch || null, oid: history.head };
  contextMenu = null;
  render();
  send({ type: "commitAction", action, oid, expectedHead });
}

function renderContextMenu(state: ContextMenuState): HTMLElement | null {
  if (!history) {
    return null;
  }
  const commit = history.commits.find((item) => item.oid === state.oid);
  if (!commit) {
    return null;
  }
  const menu = el("div", "context-menu");
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", t("Commit actions"));
  menu.style.left = `${state.x}px`;
  menu.style.top = `${state.y}px`;
  menu.append(el("div", "context-menu-title", t("Commit {0}", commit.oid.slice(0, 7))));

  const addItem = (action: CommitAction, label: string, disabled = false, reason = "") => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "context-menu-item";
    item.textContent = label;
    item.disabled = disabled;
    item.setAttribute("role", "menuitem");
    item.dataset.focusKey = `context-menu:${action}`;
    if (reason) {
      item.title = reason;
    }
    item.addEventListener("click", () => triggerCommitAction(action));
    menu.append(item);
  };
  const addSeparator = () => menu.append(el("div", "context-menu-separator"));
  const addCommand = (label: string, onClick: () => void, disabled = false, reason = "", key = "") => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "context-menu-item";
    item.textContent = label;
    item.disabled = disabled;
    item.setAttribute("role", "menuitem");
    item.dataset.focusKey = `context-menu:${key || label}`;
    if (reason) {
      item.title = reason;
    }
    item.addEventListener("click", () => {
      contextMenu = null;
      onClick();
      render();
    });
    menu.append(item);
  };

  const branches = history.localBranches.filter((branch) => branch.oid === commit.oid);
  const others = branches.filter((branch) => !branch.current);
  const currentBranch = history.branch && !history.detached ? history.branch : "";
  const noBranchReason = branches.length === 0 ? t("This commit has no local branches") : t("This commit only has the current branch");
  const pushRemotes = history.remotes.filter((remote) => remote.pushUrls.length > 0);
  const fetchRemotes = history.remotes.filter((remote) => remote.fetchUrls.length > 0);
  const remoteReason = pushRemotes.length === 0 ? t("Add a remote first") : "";

  addItem("restore", t("Restore to this commit…"));
  addSeparator();
  addItem("createBranch", t("Create branch from this commit…"));
  addItem("switchBranch", t("Switch branch…"), others.length === 0, others.length === 0 ? noBranchReason : "");
  addItem(
    "mergeBranch",
    t("Merge branch into current branch…"),
    others.length === 0 || !currentBranch,
    !currentBranch ? t("Current HEAD is not on a local branch") : others.length === 0 ? noBranchReason : "",
  );
  addItem(
    "deleteBranch",
    t("Delete branch…"),
    others.length === 0 || !currentBranch,
    !currentBranch ? t("Current HEAD is not on a local branch") : others.length === 0 ? noBranchReason : "",
  );
  addSeparator();
  addCommand(
    t("Push branch…"),
    () => openRemoteDialog("push", commit.oid),
    settingsBusy || branches.length === 0 || pushRemotes.length === 0,
    branches.length === 0 ? noBranchReason : remoteReason,
    "push",
  );
  addCommand(
    t("Set upstream…"),
    () => openRemoteDialog("upstream", commit.oid),
    settingsBusy || !currentBranch || pushRemotes.length === 0,
    !currentBranch ? t("Current HEAD is not on a local branch") : remoteReason,
    "upstream",
  );
  for (const remote of fetchRemotes) {
    addCommand(
      t("Fetch from {0}", remote.name),
      () => {
        settingsBusy = true;
        send({ type: "fetchRemote", remote: remote.name });
      },
      settingsBusy,
      settingsBusy ? t("Another operation is in progress; please wait.") : "",
      `fetch:${remote.name}`,
    );
  }
  addSeparator();
  addItem("classify", commit.overridden ? t("Change local attribution…") : t("Attribute to…"));
  if (commit.overridden) {
    addItem("clearClassification", t("Clear local attribution"));
  }
  return menu;
}

function openRemoteDialog(kind: "push" | "upstream", oid: string): void {
  if (!history) {
    return;
  }
  const branches = history.localBranches.filter((branch) => branch.oid === oid);
  const preferred = branches.find((branch) => branch.current) ?? branches[0];
  const choices = history.remotes.filter((remote) => kind === "push" ? remote.pushUrls.length : remote.fetchUrls.length);
  const remembered = settings?.defaultRemote || history.upstream.remote || choices[0]?.name || "";
  remoteDialogBranch = preferred?.name ?? "";
  remoteDialogRemote = choices.some((remote) => remote.name === remembered) ? remembered : (choices[0]?.name ?? "");
  remoteDialogTarget = history.upstream.branch || preferred?.name || "";
  remoteDialogUpstream = !history.upstream.remote;
  dialogKind = kind;
  dialogOpen = true;
}

function submitRemoteDialog(): void {
  if (!history || settingsBusy || (dialogKind !== "push" && dialogKind !== "upstream")) {
    return;
  }
  const branch = remoteDialogTarget.trim();
  if (!branch || !remoteDialogRemote) {
    return;
  }
  const expectedHead: CommitActionHead = { branch: history.branch || null, oid: history.head };
  if (dialogKind === "push") {
    send({
      type: "pushBranch", remote: remoteDialogRemote, branch,
      source: remoteDialogBranch, setUpstream: remoteDialogUpstream, expectedHead,
    });
  } else {
    send({ type: "setUpstream", remote: remoteDialogRemote, branch, expectedHead });
  }
  settingsBusy = true;
  dialogOpen = false;
  dialogKind = null;
  render();
}

function renderRemoteDialog(): HTMLElement {
  const backdrop = el("div", "modal-backdrop");
  const dialog = el("div", "modal-dialog");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  const kind = dialogKind === "upstream" ? "upstream" : "push";
  dialog.append(el("div", "modal-title", kind === "push" ? t("Push branch") : t("Set upstream")));
  dialog.append(el("div", "modal-meta", t("Current branch: {0}", history?.branch || t("Detached HEAD"))));

  const field = (label: string, control: HTMLElement): HTMLElement => {
    const box = el("div", "modal-field");
    box.append(el("div", "field-label", label), control);
    return box;
  };
  const remotes = history?.remotes.filter(
    (remote) => kind === "push" ? remote.pushUrls.length > 0 : remote.fetchUrls.length > 0,
  ) ?? [];
  const remoteSelect = el("select", "modal-select");
  remotes.forEach((remote) => {
    const option = el("option", "", remote.title || remote.name);
    option.value = remote.name;
    option.selected = remote.name === remoteDialogRemote;
    remoteSelect.append(option);
  });
  remoteSelect.addEventListener("change", () => { remoteDialogRemote = remoteSelect.value; });
  dialog.append(field(t("Remote"), remoteSelect));

  if (kind === "push" && history) {
    const branchSelect = el("select", "modal-select");
    history.localBranches.forEach((branch) => {
      const option = el("option", "", branch.name);
      option.value = branch.name;
      option.selected = branch.name === remoteDialogBranch;
      branchSelect.append(option);
    });
    branchSelect.addEventListener("change", () => {
      remoteDialogBranch = branchSelect.value;
      if (!remoteDialogTarget || remoteDialogTarget === history?.branch) {
        remoteDialogTarget = branchSelect.value;
      }
    });
    dialog.append(field(t("Local branch"), branchSelect));
  }

  const target = el("input", "modal-select");
  target.type = "text";
  target.value = remoteDialogTarget;
  target.placeholder = t("Remote branch name");
  target.addEventListener("input", () => { remoteDialogTarget = target.value; });
  dialog.append(field(kind === "push" ? t("Push to branch") : t("Upstream branch"), target));

  if (kind === "push") {
    const optionRow = el("label", "modal-choice");
    const check = el("input");
    check.type = "checkbox";
    check.checked = remoteDialogUpstream;
    check.addEventListener("change", () => { remoteDialogUpstream = check.checked; });
    optionRow.append(check, el("span", "", t("Set as upstream for this branch")));
    dialog.append(optionRow);
  }

  const actions = el("div", "modal-actions");
  actions.append(
    button(t("Cancel"), "btn", () => { dialogOpen = false; dialogKind = null; render(); }),
    button(kind === "push" ? t("Push") : t("Apply"), "btn primary", submitRemoteDialog,
      settingsBusy || !remoteDialogRemote || !remoteDialogTarget.trim()),
  );
  dialog.append(actions);
  backdrop.append(dialog);
  return backdrop;
}

function switchTab(tab: Tab): void {
  if (activeTab === tab) {
    return;
  }
  contextMenu = null;
  activeTab = tab;
  resetScroll = true;
  if (tab === "commit") {
    if (!history && !historyLoading) {
      requestHistory();
    }
    if ((commitContextStale || !commitContext) && !contextLoading) {
      requestContext();
    }
  }
  if (tab === "settings" && !settingsBusy) {
    settingsBusy = true;
    send({ type: "loadSettings" });
  }
  render();
}

function renderHeader(): HTMLElement {
  const header = el("header", "header");
  const title = el("div", "title-group");
  title.append(el("div", "repo-name", panel?.name ?? t("Git Workbench")));
  let subtitle = t("Waiting for a repository");
  if (panel) {
    const overlap = panel.tasks.filter((task) => task.conflictPaths.length > 0).length;
    subtitle = t("{0} tasks{1}", panel.tasks.length,
      overlap > 0 ? t(" · {0} overlapping paths", overlap) : "");
  }
  title.append(el("div", "subtitle", subtitle));
  header.append(title);

  const actions = el("div", "header-actions");
  const refreshing = tasksBusy || (activeTab === "commit" && (historyLoading || contextLoading));
  actions.append(button(desktopBusy ? t("Opening…") : t("Desktop"), "btn ghost", () => {
    desktopBusy = true;
    render();
    send({ type: "openDesktop" });
  }, desktopBusy));
  actions.append(button(refreshing ? t("Refreshing…") : t("Refresh"), "btn ghost", () => {
    send({ type: "refresh" });
    if (activeTab === "commit") {
      requestHistory();
      requestContext();
      render();
    }
  }, tasksBusy));
  header.append(actions);
  return header;
}

function renderTabs(): HTMLElement {
  const nav = el("nav", "tabs");
  const makeTab = (tab: Tab, label: string, count?: number): HTMLButtonElement => {
    const tabButton = el("button", `tab${activeTab === tab ? " active" : ""}`);
    tabButton.type = "button";
    tabButton.setAttribute("role", "tab");
    tabButton.setAttribute("aria-selected", activeTab === tab ? "true" : "false");
    tabButton.append(el("span", "tab-label", label));
    if (count !== undefined) {
      tabButton.append(el("span", "tab-count", String(count)));
    }
    tabButton.addEventListener("click", () => switchTab(tab));
    return tabButton;
  };
  nav.append(
    makeTab("tasks", t("Tasks"), panel?.tasks.length),
    makeTab("commit", t("Commit"), pendingChangeCount() || undefined),
    makeTab("settings", t("Settings")),
  );
  return nav;
}

function renderError(): HTMLElement | null {
  if (!error) {
    return null;
  }
  const banner = el("div", "banner error");
  banner.append(el("div", "banner-text", error));
  return banner;
}

function renderNotice(): HTMLElement | null {
  if (!notice) {
    return null;
  }
  const banner = el("div", "banner notice");
  banner.append(el("div", "banner-text", notice));
  return banner;
}

function renderOverlap(task: TaskItem): HTMLElement | null {
  if (task.conflictPaths.length === 0) {
    return null;
  }
  const block = el("div", "overlap");
  const others = task.conflictWith.join("、");
  block.append(el("div", "overlap-title", t("Changed the same paths as {0}", others)));
  const paths = el("div", "overlap-paths");
  task.conflictPaths.forEach((relativePath) => {
    const link = el("button", "path-link", relativePath);
    link.type = "button";
    link.title = t("Open {1} in {0}", taskLabel(task), relativePath);
    link.disabled = task.missing;
    link.addEventListener("click", () => {
      send({ type: "openFile", taskPath: task.path, relativePath });
    });
    paths.append(link);
  });
  block.append(paths);
  return block;
}

function renderTask(task: TaskItem): HTMLElement {
  const hasOverlap = task.conflictPaths.length > 0;
  const card = el("article", `task${hasOverlap || task.unresolved ? " conflict" : ""}`);

  const head = el("div", "task-head");
  const names = el("div", "task-names");
  names.append(el("div", "task-title", taskLabel(task)));
  if (task.agentId) {
    names.append(el("div", "task-owner", `Agent ${task.agentId}`));
  }
  const badges = el("div", "badges");
  if (task.missing) {
    badges.append(el("span", "badge danger", t("Directory missing")));
  }
  if (task.unresolved) {
    badges.append(el("span", "badge danger", t("Git conflicts")));
  }
  if (hasOverlap) {
    badges.append(el("span", "badge conflict-badge", t("{0} path overlaps", task.conflictPaths.length)));
  }
  head.append(names);
  if (badges.childElementCount > 0) {
    head.append(badges);
  }
  card.append(head);

  const meta = el("div", "task-meta");
  const branch = task.branch || t("Detached HEAD");
  const branchItem = el("span", "meta-item", t("Branch {0}", branch));
  if (task.head) {
    branchItem.title = `HEAD ${task.head}`;
  }
  meta.append(branchItem);
  meta.append(el("span", "meta-item", task.changed > 0 ? t("Uncommitted: {0}", task.changed) : t("Working tree clean")));
  if (task.ahead || task.behind) {
    meta.append(el("span", "meta-item", `↑${task.ahead} ↓${task.behind}`));
  }
  const pending = pendingText(task);
  if (pending) {
    const item = el("span", "meta-item", t("Pending: {0}", pending));
    item.title = t("Files claimed by an Agent in the main worktree, pending commit");
    meta.append(item);
  }
  card.append(meta);

  if (task.latest) {
    const latest = el("div", "task-latest", t("Latest commit: {0}", task.latest));
    latest.title = task.latest;
    card.append(latest);
  }
  const pathLine = el("div", "task-path", task.path);
  pathLine.title = task.path;
  card.append(pathLine);

  const overlap = renderOverlap(task);
  if (overlap) {
    card.append(overlap);
  }
  if (task.unresolved) {
    card.append(el("div", "note error-note", t("The working tree has Git conflicts; resolve them in built-in Git or the merge editor.")));
  }
  if (task.error) {
    card.append(el("div", "note error-note", task.error));
  }
  if (!task.isMain) {
    const actions = el("div", "task-actions");
    actions.append(button(t("Open worktree"), "btn ghost", () => {
      send({ type: "openWorktree", taskPath: task.path });
    }, task.missing || busyTasksOnly()));
    card.append(actions);
  }
  return card;
}

function busyTasksOnly(): boolean {
  return tasksBusy;
}

function renderTaskBody(): HTMLElement {
  const container = el("div", "body");
  if (!panel) {
    if (!error) {
      container.append(el("div", "empty", t("Open a Git repository folder in Trae or VS Code.")));
    }
    return container;
  }
  if (panel.tasks.length === 0) {
    container.append(el("div", "empty", t("No worktree tasks to display.")));
    return container;
  }
  const header = el("div", "section-header");
  header.append(el("span", "section-title", t("Worktree tasks")), el("span", "count", String(panel.tasks.length)));
  container.append(header);
  const list = el("div", "tasks");
  panel.tasks.forEach((task) => list.append(renderTask(task)));
  container.append(list);
  container.append(el("div", "hint", t("Use the Commit page for everyday work in a single repository; this view summarizes multi-worktree tasks and cross-task path overlaps.")));
  return container;
}

function renderChange(change: ChangeItem): HTMLElement {
  const label = el("label", `change-item${change.conflicted ? " conflicted" : ""}`);
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = selectedPaths.has(change.path);
  input.disabled = commitBusy;
  input.dataset.focusKey = `file:${change.path}`;
  input.addEventListener("change", () => {
    if (input.checked) {
      selectedPaths.add(change.path);
    } else {
      selectedPaths.delete(change.path);
    }
    requestContext();
    render();
  });
  const body = el("span", "change-body");
  const pathLine = el("span", "change-path", change.path);
  body.append(pathLine);
  if (change.original && change.original !== change.path) {
    body.append(el("span", "change-original", t("Original: {0}", change.original)));
  }
  body.append(el("span", `change-meta${change.conflicted ? " danger" : ""}`, change.status));
  label.append(input, body);
  return label;
}

function renderCommitForm(): HTMLElement {
  const section = el("section", "panel-section commit-section");
  if (contextError) {
    const header = el("div", "section-header");
    header.append(el("span", "section-title", t("Commit changes")));
    if (contextLoading) {
      header.append(el("span", "mini-loading", t("Checking…")));
    }
    section.append(header);
    section.append(el("div", "note error-note", contextError));
    section.append(button(t("Retry"), "btn ghost small", () => {
      requestContext();
      render();
    }));
    return section;
  }
  if (!commitContext) {
    const header = el("div", "section-header");
    header.append(el("span", "section-title", t("Commit changes")));
    header.append(el("span", "mini-loading", t("Loading…")));
    section.append(header);
    section.append(el("div", "hint-inline", t("Reading working tree and identity configuration…")));
    return section;
  }

  const ctx = commitContext;
  if (ctx.operation) {
    section.append(el("div", "note warn-note", t("A {0} operation is in progress.", ctx.operation)));
  }

  const messageLabel = el("label", "field-label", t("Commit message"));
  messageLabel.htmlFor = "commit-message";
  section.append(messageLabel);
  const textarea = el("textarea", "commit-message") as HTMLTextAreaElement;
  textarea.id = "commit-message";
  textarea.rows = 3;
  textarea.placeholder = t("Briefly describe this change");
  textarea.value = commitMessage;
  textarea.readOnly = commitBusy;
  textarea.dataset.focusKey = "commit-message";
  textarea.addEventListener("input", () => {
    commitMessage = textarea.value;
    syncCommitButton();
  });
  section.append(textarea);

  const actions = el("div", "commit-actions");
  const selectedCount = selectedPathList().length;
  const label = commitBusy ? t("Committing changes…") : selectedCount > 0 ? t("Commit {0} items…", selectedCount) : t("Committing…");
  const submit = button(label, "btn primary", () => openCommitDialog(), !canOpenCommitDialog());
  submit.id = "commit-submit";
  actions.append(submit);
  section.append(actions);

  if (attributionReady && ctx.attribution.error) {
    section.append(el("div", "note error-note", ctx.attribution.error));
  }
  const pending = ctx.attribution.pending;
  if (pending.length > 0) {
    const summary = pending.map((item) => `${item.agentId} ${item.count}`).join("、");
    const node = el("div", "note", t("Main worktree pending claims: {0}", summary));
    node.title = t("Files claimed by an Agent in the main worktree, waiting to be committed");
    section.append(node);
  }

  const header = el("div", "section-header commit-changes-header");
  header.append(el("span", "section-title", t("Commit changes")));
  header.append(el("span", "count", String(ctx.changes.length)));
  if (contextLoading) {
    header.append(el("span", "mini-loading", t("Checking…")));
  }
  const headerActions = el("div", "header-actions");
  const totalChanges = ctx.changes.length;
  const allSelected = totalChanges > 0
    && ctx.changes.every((change) => selectedPaths.has(change.path));
  const selectAll = button(
    allSelected ? t("Deselect all") : t("Select all"),
    "btn ghost small",
    () => {
      if (allSelected) {
        selectedPaths = new Set<string>();
      } else {
        selectedPaths = new Set(ctx.changes.map((change) => change.path));
      }
      requestContext();
      render();
    },
    commitBusy || totalChanges === 0,
  );
  selectAll.dataset.focusKey = "select-all";
  headerActions.append(selectAll);

  const claimedGroups = new Map<string, { id: string; name: string; paths: string[] }>();
  ctx.identities.agents.forEach((agent) => {
    const paths = ctx.changes
      .filter((change) => change.agentId.toLowerCase() === agent.id.toLowerCase())
      .map((change) => change.path);
    if (paths.length > 0) {
      claimedGroups.set(agent.id.toLowerCase(), { id: agent.id, name: agent.name, paths });
    }
  });
  ctx.changes.forEach((change) => {
    if (!change.agentId) {
      return;
    }
    const key = change.agentId.toLowerCase();
    if (claimedGroups.has(key)) {
      return;
    }
    const paths = ctx.changes
      .filter((item) => item.agentId.toLowerCase() === key)
      .map((item) => item.path);
    claimedGroups.set(key, { id: change.agentId, name: change.agentId, paths });
  });
  const unclaimedPaths = ctx.changes
    .filter((change) => !change.agentId)
    .map((change) => change.path);
  const bulkGroups: { key: string; label: string; title: string; paths: string[] }[] = [];
  claimedGroups.forEach((group) => {
    bulkGroups.push({
      key: group.id,
      label: `${group.name} (${group.paths.length})`,
      title: t("Select changes claimed by {0}", group.name),
      paths: group.paths,
    });
  });
  if (unclaimedPaths.length > 0) {
    bulkGroups.push({
      key: "__unregistered",
      label: `${t("Unregistered")} (${unclaimedPaths.length})`,
      title: t("Select unregistered changes"),
      paths: unclaimedPaths,
    });
  }
  if (bulkGroups.length > 1) {
    bulkGroups.forEach((group) => {
      const groupPaths = new Set(group.paths);
      const groupSelected = selectedPaths.size === groupPaths.size
        && group.paths.every((path) => selectedPaths.has(path));
      const bulk = button(group.label, "btn ghost small", () => {
        selectedPaths = groupSelected ? new Set<string>() : new Set(group.paths);
        requestContext();
        render();
      }, commitBusy);
      bulk.title = group.title;
      bulk.dataset.focusKey = `bulk:${group.key}`;
      headerActions.append(bulk);
    });
  }
  header.append(headerActions);
  section.append(header);

  if (ctx.changes.length === 0) {
    section.append(el("div", "hint-inline", t("There are no changes to commit in the working tree.")));
    return section;
  }

  const changes = el("div", "changes-list");
  changes.dataset.scrollKey = "changes";
  ctx.changes.forEach((change) => changes.append(renderChange(change)));
  section.append(changes);
  return section;
}

function renderCommitDialog(): HTMLElement {
  const ctx = commitContext;
  const backdrop = el("div", "modal-backdrop");
  const dialog = el("div", "modal-dialog");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-labelledby", "commit-dialog-title");
  if (!ctx) {
    return backdrop;
  }
  const title = el("div", "modal-title", t("Confirm commit"));
  title.id = "commit-dialog-title";
  const branch = ctx.head.branch || t("Detached HEAD");
  const meta = el("div", "modal-meta", t("{0} · {1} files", branch, selectedPathList().length));
  const choices = el("div", "modal-choices");
  const forced = ctx.attribution.forcedAgent;
  const locked = Boolean(forced);
  const groupName = "commit-dialog-identity";

  const addChoice = (kind: "me" | "agent", text: string, color: string): HTMLLabelElement => {
    const label = el("label", `modal-choice${locked ? " disabled" : ""}`);
    const input = document.createElement("input");
    input.type = "radio";
    input.name = groupName;
    input.value = kind;
    input.checked = dialogKind === kind;
    input.disabled = commitBusy || locked;
    input.dataset.focusKey = `dialog-identity:${kind}`;
    if (kind === "me" && dialogKind === null && !locked) {
      input.dataset.dialogAutofocus = "";
    }
    input.addEventListener("change", () => {
      if (!input.checked) {
        return;
      }
      dialogKind = kind;
      render();
    });
    input.style.setProperty("--choice-color", color);
    label.append(input, el("span", "identity-name", text));
    return label;
  };
  choices.append(addChoice("me", ctx.identities.mine.name, ctx.identities.mine.color));
  choices.append(addChoice("agent", "Agent", dialogAgent(ctx)?.color ?? "#a0a0a0"));

  dialog.append(title, meta, choices);

  if (dialogKind === "agent") {
    const field = el("div", "modal-agent-field");
    const label = el("label", "field-label", t("Select Agent"));
    label.htmlFor = "commit-dialog-agent";
    const select = document.createElement("select");
    select.className = "modal-select";
    select.id = "commit-dialog-agent";
    select.disabled = commitBusy || locked;
    select.dataset.focusKey = "dialog-agent";
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = t("Select the Agent for this commit");
    if (!dialogAgentId) {
      placeholder.selected = true;
    }
    select.append(placeholder);
    const agents = [...ctx.identities.agents];
    if (forced && !agents.some((agent) => sameId(agent.id, forced.id))) {
      agents.push({ id: forced.id, name: forced.name, role: forced.role, color: forced.color || "#a0a0a0" });
    }
    agents.forEach((agent) => {
      const option = document.createElement("option");
      option.value = agent.id;
      option.textContent = agent.name;
      if (dialogAgentId !== null && sameId(dialogAgentId, agent.id)) {
        option.selected = true;
      }
      select.append(option);
    });
    select.addEventListener("change", () => {
      if (!locked) {
        dialogAgentId = select.value || null;
      }
      render();
    });
    field.append(label, select);
    dialog.append(field);
  }

  const detail = dialogDetail(ctx);
  const detailNode = el("div", `modal-detail${detail.error ? " error" : ""}`, detail.text);
  dialog.append(detailNode);

  const actions = el("div", "modal-actions");
  const cancel = button(t("Cancel"), "btn ghost", () => {
    closeCommitDialog();
    render();
  }, commitBusy);
  cancel.dataset.focusKey = "dialog-cancel";
  if (locked) {
    cancel.dataset.dialogAutofocus = "";
  }
  const confirm = button(t("Confirm commit"), "btn primary", () => submitCommit(), !dialogCanSubmit());
  confirm.id = "commit-dialog-confirm";
  confirm.dataset.focusKey = "dialog-confirm";
  actions.append(cancel, confirm);
  dialog.append(actions);
  backdrop.append(dialog);
  backdrop.addEventListener("click", (event) => {
    if (event.target === backdrop) {
      closeCommitDialog();
      render();
    }
  });
  return backdrop;
}

function graphSvg(commit: HistoryCommit, graphWidth: number): SVGSVGElement {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const rowHeight = 44;
  const gutter = 8;
  const unit = graphWidth > 8 ? 9 : graphWidth > 5 ? 11 : 14;
  const width = gutter * 2 + Math.max(0, graphWidth - 1) * unit;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "graph-svg");
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(rowHeight));
  svg.setAttribute("viewBox", `0 0 ${width} ${rowHeight}`);
  svg.setAttribute("aria-hidden", "true");
  for (const edge of commit.edges) {
    const x1 = gutter + edge.left * unit;
    const x2 = gutter + edge.right * unit;
    const y1 = rowHeight * edge.start;
    const y2 = rowHeight * edge.end;
    const middle = (y1 + y2) / 2;
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", `M ${x1} ${y1} C ${x1} ${middle} ${x2} ${middle} ${x2} ${y2}`);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", edge.color);
    path.setAttribute("stroke-width", "1.8");
    path.setAttribute("stroke-linecap", "round");
    svg.append(path);
  }
  const circle = document.createElementNS(SVG_NS, "circle");
  circle.setAttribute("cx", String(gutter + commit.lane * unit));
  circle.setAttribute("cy", String(rowHeight / 2));
  circle.setAttribute("r", "4");
  circle.setAttribute("fill", commit.color || commit.laneColor);
  circle.setAttribute("stroke", "#111a29");
  circle.setAttribute("stroke-width", "1.4");
  svg.append(circle);
  return svg;
}

function fileClass(status: string): string {
  const map: Record<string, string> = { A: "add", D: "delete", M: "mod", R: "rename", C: "copy", T: "type" };
  return map[status.toUpperCase()] ?? "mod";
}

function renderCommitFiles(commit: HistoryCommit): HTMLElement {
  const box = el("div", "commit-files");
  const entry = filesCache.get(commit.oid);
  if (!entry || entry.loading) {
    box.append(el("div", "files-hint", t("Reading changed files…")));
    return box;
  }
  if (entry.error) {
    box.append(el("div", "note error-note", entry.error));
    box.append(button(t("Retry"), "btn ghost small", () => {
      ensureFiles(commit.oid, true);
      render();
    }));
    return box;
  }
  const files: CommitFile[] = entry.files?.files ?? [];
  if (files.length === 0) {
    box.append(el("div", "files-hint", t("This commit has no file changes.")));
    return box;
  }
  files.forEach((file) => {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "file-row";
    row.title = t("Compare the parent and this commit side by side in a new tab");
    row.dataset.focusKey = `commit-file:${commit.oid}:${file.path}`;
    const status = el("span", `status-badge status-${fileClass(file.status)}`, file.statusName || file.status);
    const pathLine = el("span", "file-path", file.path);
    row.append(status, pathLine);
    if (file.original && file.original !== file.path) {
      row.append(el("span", "file-original", t("Original: {0}", file.original)));
    }
    row.addEventListener("click", () => {
      send({ type: "openCommitDiff", oid: commit.oid, path: file.path });
    });
    box.append(row);
  });
  return box;
}

function renderCommitBlock(commit: HistoryCommit, graphWidth: number): HTMLElement {
  const expanded = expandedOid === commit.oid;
  const block = el("div", "commit-block");
  const row = document.createElement("button");
  row.type = "button";
  row.className = `commit-row${expanded ? " expanded" : ""}`;
  row.dataset.focusKey = `commit:${commit.oid}`;
  row.title = `${commit.subject}\n${commit.author} · ${commit.date}\n${commit.oid}`
    + (commit.refs ? `\n${commit.refs}` : "")
    + t("\nRight-click to restore, manage branches or attribute");
  row.addEventListener("click", () => toggleCommit(commit.oid));
  row.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    openContextMenu(commit.oid, event.clientX, event.clientY);
  });
  row.append(graphSvg(commit, graphWidth));

  const info = el("div", "commit-info");
  info.append(el("div", "commit-subject", commit.subject || t("(no commit message)")));
  const meta = el("div", "commit-meta");
  const role = el("span", "role-pill", commit.roleName || commit.role || t("Unattributed"));
  role.style.backgroundColor = commit.color || commit.laneColor;
  meta.append(role);
  if (commit.unmarked) {
    meta.append(el("span", "badge", t("Unmarked")));
  }
  const localNames = new Set((history?.localBranches ?? []).map((branch) => branch.name));
  const remoteNames = new Set((history?.remoteBranches ?? []).map((branch) => branch.name));
  commit.refs.split(",").map((item) => item.trim()).filter(Boolean).forEach((ref) => {
    const label = ref.replace("HEAD -> ", "HEAD → ");
    let kind = "";
    let extra = "";
    if (label.startsWith("HEAD →")) {
      kind = "local";
      extra = " head";
    } else if (label.startsWith("tag: ")) {
      kind = "tag";
    } else if (remoteNames.has(label)) {
      if (!showRemoteBranches) {
        return;
      }
      kind = "remote";
    } else if (localNames.has(label)) {
      kind = "local";
    }
    const badge = el("span", kind ? `ref-badge ${kind}${extra}` : "ref-badge");
    badge.title = label;
    if (kind) {
      badge.append(refIcon(kind));
    }
    badge.append(el("span", "ref-badge-label", label));
    meta.append(badge);
  });
  meta.append(el("span", "meta-text", commit.author));
  meta.append(el("span", "meta-text", commit.date));
  meta.append(el("span", "meta-text mono", commit.oid.slice(0, 7)));
  info.append(meta);
  row.append(info);
  block.append(row);
  if (expanded) {
    block.append(renderCommitFiles(commit));
  }
  return block;
}

function renderHistorySection(): HTMLElement {
  const section = el("section", "panel-section history-section");
  const header = el("div", "section-header");
  header.append(el("span", "section-title", t("Commit history")));
  if (history) {
    const branchText = history.branch || (history.detached ? t("Detached HEAD") : "");
    if (branchText) {
      const branchChip = el("span", "branch-chip", branchText);
      branchChip.title = history.head ? `HEAD ${history.head}` : "";
      header.append(branchChip);
    }
  }
  if (historyLoading) {
    header.append(el("span", "mini-loading", t("Loading…")));
  }
  section.append(header);

  if (historyError) {
    section.append(el("div", "note error-note", historyError));
  }
  if (!history) {
    if (historyLoading) {
      section.append(el("div", "hint-inline", t("Reading commit history…")));
    } else if (!historyError) {
      section.append(el("div", "hint-inline", t("Commit history loads when you switch to the Commit page.")));
    }
    return section;
  }

  const current = history;
  if (current.legend.length > 0) {
    const legend = el("div", "legend");
    current.legend.forEach((item) => {
      const entry = el("span", "legend-item");
      const dot = el("span", "color-dot");
      dot.style.backgroundColor = item.color;
      entry.append(dot, el("span", "legend-name", item.name), el("span", "legend-count", String(item.count)));
      entry.title = t("{0}: {1} commits", item.name, item.count);
      legend.append(entry);
    });
    section.append(legend);
  }

  if (current.commits.length === 0) {
    section.append(el("div", "empty", t("The current branch has no commits yet.")));
  } else {
    const list = el("div", "commit-list");
    current.commits.forEach((commit) => list.append(renderCommitBlock(commit, current.graphWidth)));
    section.append(list);
  }
  if (current.more) {
    const moreRow = el("div", "more-row");
    if (historyLimit < HISTORY_MAX) {
      moreRow.append(button(historyLoading ? t("Loading…") : t("Load more"), "btn ghost", () => {
        historyLimit = Math.min(HISTORY_MAX, historyLimit + HISTORY_PAGE);
        requestHistory();
        render();
      }, historyLoading));
    } else {
      moreRow.append(el("span", "hint-inline", t("Only the latest {0} commits are shown.", HISTORY_MAX)));
    }
    section.append(moreRow);
  }
  return section;
}

function renderCommitBody(): HTMLElement {
  const container = el("div", "body commit-body");
  if (!panel) {
    if (!error) {
      container.append(el("div", "empty", t("Open a Git repository folder first.")));
    }
    return container;
  }
  container.append(renderCommitForm());
  container.append(renderHistorySection());
  return container;
}

function syncSettingsDraft(): void {
  const remotes = settings?.remotes ?? [];
  settingsDraft = {
    defaultRemote: settings?.defaultRemote || settings?.upstream.remote || remotes[0]?.name || "",
    newRemoteName: "",
    newRemoteUrl: "",
    upstreamRemote: settings?.upstream.remote || settings?.defaultRemote || remotes[0]?.name || "",
    upstreamBranch: settings?.upstream.branch || settings?.head.branch || "",
    mine: (settings?.collaborators.mine ?? []).join(", "),
    agents: (settings?.collaborators.agents ?? []).map((agent) => ({
      ...agent, aliases: [...agent.aliases], nameAliases: [...agent.nameAliases],
    })),
    identityName: settings?.identity.name ?? "",
    identityEmail: settings?.identity.email ?? "",
  };
  settingsDirty = false;
}

function settingsCard(title: string): HTMLElement {
  const box = el("section", "settings-card");
  const head = el("div", "section-header");
  head.append(el("span", "section-title", title));
  box.append(head);
  return box;
}

function settingsRow(...nodes: HTMLElement[]): HTMLElement {
  const line = el("div", "settings-row");
  nodes.forEach((node) => line.append(node));
  return line;
}

function settingsText(value: string, placeholder: string, onChange: (value: string) => void,
                      disabled = false): HTMLInputElement {
  const input = el("input", "modal-select settings-text");
  input.type = "text";
  input.value = value;
  input.placeholder = placeholder;
  input.disabled = disabled;
  input.addEventListener("input", () => {
    onChange(input.value);
    settingsDirty = true;
  });
  return input;
}

function settingsSelect(value: string, options: Array<{ value: string; label: string }>,
                        onChange: (value: string) => void, disabled = false): HTMLSelectElement {
  const select = el("select", "modal-select settings-select");
  select.disabled = disabled;
  options.forEach((option) => {
    const node = el("option", "", option.label);
    node.value = option.value;
    node.selected = option.value === value;
    select.append(node);
  });
  select.addEventListener("change", () => onChange(select.value));
  return select;
}

function settingsRun(action: () => void): void {
  if (settingsBusy) {
    return;
  }
  settingsBusy = true;
  settingsDirty = false;
  action();
  render();
}

function settingsExpectedHead(): CommitActionHead {
  return { branch: settings?.head.branch ?? null, oid: settings?.head.oid ?? "" };
}

function renderAppearanceCard(): HTMLElement {
  const card = settingsCard(t("Language & display"));
  card.append(settingsRow(
    el("span", "field-label", t("Language")),
    settingsSelect(configLanguage, [
      { value: "auto", label: t("Follow IDE language") },
      { value: "zh", label: "简体中文" },
      { value: "en", label: "English" },
    ], (value) => settingsRun(() => send({ type: "setConfig", key: "language", value })), settingsBusy),
  ));
  const toggleRow = el("label", "settings-item");
  const toggle = el("input");
  toggle.type = "checkbox";
  toggle.checked = showRemoteBranches;
  toggle.disabled = settingsBusy;
  toggle.addEventListener("change", () => {
    settingsRun(() => send({ type: "setConfig", key: "showRemoteBranches", value: toggle.checked }));
  });
  toggleRow.append(toggle, el("span", "", t("Show remote branch labels in the commit graph")));
  card.append(settingsRow(toggleRow));
  const intervalInput = el("input", "modal-select settings-text");
  intervalInput.type = "number";
  intervalInput.min = "0";
  intervalInput.max = "600";
  intervalInput.step = "1";
  intervalInput.value = String(configRefreshInterval);
  intervalInput.disabled = settingsBusy;
  intervalInput.addEventListener("change", () => {
    const seconds = Number(intervalInput.value);
    if (!Number.isFinite(seconds) || seconds < 0 || seconds > 600) {
      intervalInput.value = String(configRefreshInterval);
      return;
    }
    settingsRun(() => send({ type: "setConfig", key: "refreshInterval", value: Math.round(seconds) }));
  });
  card.append(settingsRow(
    el("span", "field-label", t("Auto refresh interval (seconds)")),
    intervalInput,
    el("span", "field-hint subtle", t("2-600 seconds; 0 disables polling. Saving a file still refreshes immediately.")),
  ));
  return card;
}

function renderUpdatesCard(): HTMLElement {
  const card = settingsCard(t("Updates"));
  card.append(settingsRow(
    el("span", "field-label", t("Check frequency")),
    settingsSelect(configFrequency, [
      { value: "daily", label: t("Every day") },
      { value: "weekly", label: t("Every week") },
      { value: "monthly", label: t("Every month") },
      { value: "never", label: t("Never") },
    ], (value) => settingsRun(() => send({
      type: "setConfig", key: "updateCheckFrequency", value,
    })), settingsBusy),
  ));
  card.append(settingsRow(
    button(t("Check for updates now"), "btn", () => settingsRun(() => send({ type: "checkUpdates" })), settingsBusy),
    el("span", "field-hint subtle", t("Checks the release page and opens it when a new version is available.")),
  ));
  return card;
}

function renderRemotesCard(): HTMLElement {
  const card = settingsCard(t("Remotes"));
  const remotes = settings?.remotes ?? [];
  if (remotes.length === 0) {
    card.append(el("div", "hint", t("No remotes configured. Add one below.")));
  } else {
    const list = el("div", "settings-list");
    remotes.forEach((remote) => {
      const item = el("div", "settings-item");
      item.append(el("span", "settings-name", remote.name));
      item.append(el("span", "field-hint subtle", remote.title || remote.fetchUrls.join(", ")));
      const fetch = button(t("Fetch"), "btn ghost small", () => {
        settingsRun(() => send({ type: "fetchRemote", remote: remote.name }));
      }, settingsBusy || remote.fetchUrls.length === 0);
      item.append(fetch);
      list.append(item);
    });
    card.append(list);
  }
  if (settings?.remoteBranches.length) {
    card.append(el("div", "field-hint subtle",
      t("{0} remote-tracking branches", settings.remoteBranches.length)));
  }

  const remoteOptions = remotes.map((remote) => ({ value: remote.name, label: remote.title || remote.name }));
  card.append(settingsRow(
    el("span", "field-label", t("Default push remote")),
    settingsSelect(settingsDraft?.defaultRemote ?? "", remoteOptions,
      (name) => settingsRun(() => send({ type: "defaultRemote", name })),
      settingsBusy || remoteOptions.length === 0),
  ));

  const upstreamLabel = settings?.upstream.remote
    ? t("Current upstream: {0}/{1}", settings.upstream.remote, settings.upstream.branch)
    : t("No upstream configured for the current branch");
  card.append(el("div", "field-hint subtle", upstreamLabel));
  card.append(settingsRow(
    el("span", "field-label", t("Upstream")),
    settingsSelect(settingsDraft?.upstreamRemote ?? "", remoteOptions,
      (value) => { if (settingsDraft) settingsDraft.upstreamRemote = value; }, settingsBusy),
    settingsText(settingsDraft?.upstreamBranch ?? "", t("Remote branch name"),
      (value) => { if (settingsDraft) settingsDraft.upstreamBranch = value; }, settingsBusy),
    button(t("Apply"), "btn", () => {
      const draft = settingsDraft;
      if (!draft || !draft.upstreamRemote || !draft.upstreamBranch.trim()) {
        return;
      }
      settingsRun(() => send({
        type: "setUpstream", remote: draft.upstreamRemote,
        branch: draft.upstreamBranch.trim(), expectedHead: settingsExpectedHead(),
      }));
    }, settingsBusy || remoteOptions.length === 0),
  ));

  const name = settingsText(settingsDraft?.newRemoteName ?? "", t("Remote name"),
    (value) => { if (settingsDraft) settingsDraft.newRemoteName = value; }, settingsBusy);
  const url = settingsText(settingsDraft?.newRemoteUrl ?? "", t("HTTPS or SSH URL"),
    (value) => { if (settingsDraft) settingsDraft.newRemoteUrl = value; }, settingsBusy);
  card.append(settingsRow(name, url, button(t("Add remote"), "btn primary", () => {
    const draft = settingsDraft;
    if (!draft || !draft.newRemoteName.trim() || !draft.newRemoteUrl.trim()) {
      return;
    }
    settingsRun(() => send({
      type: "remoteAdd", name: draft.newRemoteName.trim(), url: draft.newRemoteUrl.trim(),
    }));
  }, settingsBusy || !settingsDraft?.newRemoteName.trim() || !settingsDraft?.newRemoteUrl.trim())));
  return card;
}

function renderIdentityCard(): HTMLElement {
  const card = settingsCard(t("Collaborators & identity"));
  card.append(el("div", "field-hint subtle",
    t("The collaborator list is shared across projects on this machine.")));
  card.append(settingsRow(
    el("span", "field-label", t("My author emails")),
    settingsText(settingsDraft?.mine ?? "", t("Separate multiple emails with commas"),
      (value) => { if (settingsDraft) settingsDraft.mine = value; }, settingsBusy),
  ));

  const list = el("div", "settings-list");
  (settingsDraft?.agents ?? []).forEach((agent, index) => {
    const line = el("div", "settings-item");
    line.append(settingsText(agent.name, t("Agent name"),
      (value) => { if (settingsDraft) settingsDraft.agents[index].name = value; }, settingsBusy));
    line.append(settingsText(agent.email, t("Primary email"),
      (value) => { if (settingsDraft) settingsDraft.agents[index].email = value; }, settingsBusy));
    line.append(button(t("Remove"), "btn ghost small", () => {
      if (!settingsDraft) return;
      settingsDraft.agents.splice(index, 1);
      settingsDirty = true;
      render();
    }, settingsBusy));
    list.append(line);
  });
  card.append(list);
  card.append(settingsRow(
    button(t("Add agent"), "btn ghost small", () => {
      if (!settingsDraft) return;
      const taken = new Set(settingsDraft.agents.map((agent) => agent.id));
      let index = 1;
      while (taken.has(`agent-${index}`)) index += 1;
      settingsDraft.agents.push({
        id: `agent-${index}`, name: "", email: "", aliases: [], marker: "", nameAliases: [],
      });
      settingsDirty = true;
      render();
    }, settingsBusy),
    button(t("Save collaborators"), "btn primary", () => {
      const draft = settingsDraft;
      if (!draft) return;
      const collaborators = {
        mine: draft.mine.split(/[\s,，;；]+/).filter(Boolean),
        agents: draft.agents.filter((agent) => agent.name.trim()).map((agent) => ({
          id: agent.id, name: agent.name.trim(), email: agent.email.trim(),
          aliases: agent.aliases, marker: agent.marker, nameAliases: agent.nameAliases,
        })),
        overrides: {},
      };
      settingsRun(() => send({ type: "collaboratorsSave", collaborators }));
    }, settingsBusy),
  ));

  card.append(settingsRow(
    el("span", "field-label", t("Commit identity")),
    settingsText(settingsDraft?.identityName ?? "", t("Name"),
      (value) => { if (settingsDraft) settingsDraft.identityName = value; }, settingsBusy),
    settingsText(settingsDraft?.identityEmail ?? "", t("Email"),
      (value) => { if (settingsDraft) settingsDraft.identityEmail = value; }, settingsBusy),
    button(t("Save identity"), "btn", () => {
      const draft = settingsDraft;
      if (!draft) return;
      settingsRun(() => send({ type: "identitySave", name: draft.identityName, email: draft.identityEmail }));
    }, settingsBusy),
  ));
  return card;
}

function renderSettingsBody(): HTMLElement {
  const container = el("div", "body settings-body");
  if (settingsError) {
    container.append(el("div", "banner error", settingsError));
  }
  if (!settings || !settingsDraft) {
    container.append(el("div", "empty",
      settingsBusy ? t("Loading settings…") : t("Open a Git repository folder first.")));
    if (!settingsBusy) {
      container.append(settingsRow(button(t("Retry"), "btn", () => {
        settingsRun(() => send({ type: "loadSettings" }));
      })));
    }
    return container;
  }
  container.append(renderAppearanceCard());
  container.append(renderUpdatesCard());
  container.append(renderRemotesCard());
  container.append(renderIdentityCard());
  return container;
}

function captureScrollables(): Map<string, number> {
  const positions = new Map<string, number>();
  app.querySelectorAll<HTMLElement>("[data-scroll-key]").forEach((node) => {
    const key = node.dataset.scrollKey;
    if (key) {
      positions.set(key, node.scrollTop);
    }
  });
  return positions;
}

function restoreScrollables(positions: Map<string, number>): void {
  app.querySelectorAll<HTMLElement>("[data-scroll-key]").forEach((node) => {
    const key = node.dataset.scrollKey;
    if (key && positions.has(key)) {
      node.scrollTop = positions.get(key) ?? 0;
    }
  });
}

function render(): void {
  const focus = captureFocus();
  const scrollables = captureScrollables();
  const scrollY = resetScroll ? 0 : window.scrollY;
  resetScroll = false;

  app.replaceChildren();
  const wrapper = el("div", "workbench");
  wrapper.append(renderHeader());
  wrapper.append(renderTabs());
  const errorBanner = renderError();
  if (errorBanner) {
    wrapper.append(errorBanner);
  }
  const noticeBanner = renderNotice();
  if (noticeBanner) {
    wrapper.append(noticeBanner);
  }
  if (activeTab === "tasks") {
    if (tasksBusy && !panel) {
      wrapper.append(el("div", "loading", t("Reading multi-worktree tasks…")));
    }
    wrapper.append(renderTaskBody());
    if (tasksBusy && panel) {
      wrapper.append(el("div", "status-line", t("Refreshing tasks…")));
    }
  } else if (activeTab === "commit") {
    wrapper.append(renderCommitBody());
  } else {
    wrapper.append(renderSettingsBody());
  }
  if (dialogOpen) {
    wrapper.append(dialogKind === "push" || dialogKind === "upstream"
      ? renderRemoteDialog() : renderCommitDialog());
  }
  app.append(wrapper);
  let menuNode: HTMLElement | null = null;
  if (contextMenu && activeTab === "commit") {
    menuNode = renderContextMenu(contextMenu);
    if (menuNode) {
      app.append(menuNode);
      const rect = menuNode.getBoundingClientRect();
      const left = Math.max(8, Math.min(contextMenu.x, window.innerWidth - rect.width - 8));
      const top = Math.max(8, Math.min(contextMenu.y, window.innerHeight - rect.height - 8));
      menuNode.style.left = `${left}px`;
      menuNode.style.top = `${top}px`;
    }
  }
  restoreScrollables(scrollables);
  const restored = restoreFocus(focus);
  if (menuNode) {
    const focusedMenu = document.activeElement instanceof HTMLElement
      && document.activeElement.closest(".context-menu") !== null;
    if (!focusedMenu) {
      menuNode.querySelector<HTMLButtonElement>(".context-menu-item:not(:disabled)")?.focus({ preventScroll: true });
    }
  } else if (dialogOpen && !restored) {
    const autofocus = app.querySelector<HTMLElement>("[data-dialog-autofocus]");
    autofocus?.focus({ preventScroll: true });
  }
  window.scrollTo(0, scrollY);
}

window.addEventListener("message", (event: MessageEvent<HostToWebviewMessage>) => {
  const message = event.data;
  if (!message || typeof message !== "object") {
    return;
  }
  switch (message.type) {
    case "language": {
      window.__GIT_WORKBENCH_LANGUAGE__ = message.language;
      render();
      break;
    }
    case "config": {
      configLanguage = message.language;
      configFrequency = message.updateCheckFrequency;
      showRemoteBranches = message.showRemoteBranches;
      configRefreshInterval = message.refreshInterval;
      render();
      break;
    }
    case "settings": {
      settings = message.settings;
      settingsError = message.error ?? null;
      settingsBusy = false;
      if (!settingsDirty || !settingsDraft) {
        syncSettingsDraft();
      }
      render();
      break;
    }
    case "operationDone": {
      settingsBusy = false;
      render();
      break;
    }
    case "state": {
      const newRoot = message.state?.root ?? null;
      if (newRoot !== lastRoot) {
        lastRoot = newRoot;
        resetCommitState();
        if (activeTab === "commit" && newRoot) {
          requestHistory();
          requestContext();
        }
      }
      panel = message.state;
      error = message.error ?? null;
      if (panel) {
        const main = panel.tasks.find((task) => task.isMain);
        const head = main?.head ?? "";
        const headChanged = lastMainHead !== null && head !== "" && head !== lastMainHead;
        lastMainHead = head;
        if (headChanged && activeTab === "commit") {
          requestHistory();
          requestContext();
        }
        const signature = workspaceSignature(panel);
        const workspaceChanged = lastWorkspaceSignature !== "" && signature !== lastWorkspaceSignature;
        lastWorkspaceSignature = signature;
        if (workspaceChanged && !headChanged) {
          if (activeTab === "commit") {
            requestContext();
          } else {
            commitContextStale = true;
          }
        }
      } else {
        lastMainHead = null;
        lastWorkspaceSignature = "";
      }
      render();
      break;
    }
    case "error":
      error = message.message;
      commitBusy = false;
      desktopBusy = false;
      settingsBusy = false;
      render();
      break;
    case "notice":
      error = null;
      setNotice(message.message);
      desktopBusy = false;
      settingsBusy = false;
      render();
      break;
    case "busy":
      tasksBusy = message.busy;
      render();
      break;
    case "history":
      historyLoading = false;
      if (message.history) {
        history = message.history;
        historyError = message.error ?? null;
        if (expandedOid && !history.commits.some((commit) => commit.oid === expandedOid)) {
          expandedOid = null;
        }
      } else {
        historyError = message.error ?? t("Could not read commit history.");
      }
      render();
      break;
    case "commitFiles":
      if (message.files) {
        filesCache.set(message.oid, { loading: false, files: message.files, error: "" });
      } else {
        filesCache.set(message.oid, {
          loading: false,
          files: null,
          error: message.error ?? t("Could not read changed files."),
        });
      }
      render();
      break;
    case "commitContext": {
      const responseKey = pathsKey(message.paths ?? []);
      if (message.error || !message.context) {
        if (responseKey !== pathsKey(selectedPathList())) {
          render();
          break;
        }
        contextLoading = false;
        contextError = message.error ?? t("Could not read commit information.");
        attributionReady = false;
        pendingContextKey = "";
        render();
        break;
      }
      const ctx = message.context;
      commitContext = ctx;
      const available = new Set(ctx.changes.map((change) => change.path));
      const nextSelected = new Set<string>();
      selectedPaths.forEach((path) => {
        if (available.has(path)) {
          nextSelected.add(path);
        }
      });
      const pruned = nextSelected.size !== selectedPaths.size;
      selectedPaths = nextSelected;
      const expectedKey = pathsKey(selectedPathList());
      if (pruned || responseKey !== expectedKey) {
        attributionReady = false;
        if (pendingContextKey !== expectedKey) {
          requestContext();
        } else {
          contextLoading = true;
        }
        render();
        break;
      }
      contextLoading = false;
      contextError = null;
      attributionReady = true;
      pendingContextKey = "";
      applyAttribution(ctx);
      render();
      break;
    }
    case "committed": {
      commitBusy = false;
      commitMessage = "";
      selectedPaths = new Set<string>();
      dialogOpen = false;
      dialogKind = null;
      dialogAgentId = null;
      lastForcedId = null;
      attributionReady = false;
      commitContext = null;
      contextError = null;
      contextLoading = false;
      pendingContextKey = "";
      if (message.result.head.oid) {
        lastMainHead = message.result.head.oid;
      }
      requestHistory();
      requestContext();
      setNotice(t("Committed {0}{1}", message.result.head.oid.slice(0, 7),
        message.result.identity.name ? ` (${message.result.identity.name})` : ""));
      render();
      break;
    }
    case "workspaceChanged": {
      contextMenu = null;
      if (message.resetCommit) {
        commitMessage = "";
        selectedPaths = new Set<string>();
        dialogOpen = false;
        dialogKind = null;
        dialogAgentId = null;
        lastForcedId = null;
        attributionReady = false;
        commitContext = null;
        contextError = null;
        contextLoading = false;
        pendingContextKey = "";
      }
      requestHistory();
      requestContext();
      render();
      break;
    }
  }
});

window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && dialogOpen && !commitBusy) {
    closeCommitDialog();
    render();
    return;
  }
  if (event.key === "Escape" && contextMenu) {
    event.preventDefault();
    closeContextMenu(true);
    return;
  }
  if (!contextMenu) {
    return;
  }
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp" && event.key !== "Home" && event.key !== "End") {
    return;
  }
  const items = Array.from(app.querySelectorAll<HTMLButtonElement>(".context-menu-item:not(:disabled)"));
  if (items.length === 0) {
    return;
  }
  event.preventDefault();
  const index = items.indexOf(document.activeElement as HTMLButtonElement);
  let next = 0;
  if (event.key === "End") {
    next = items.length - 1;
  } else if (event.key === "ArrowDown") {
    next = index < 0 ? 0 : (index + 1) % items.length;
  } else if (event.key === "ArrowUp") {
    next = index < 0 ? items.length - 1 : (index - 1 + items.length) % items.length;
  }
  items[next]?.focus({ preventScroll: true });
});

window.addEventListener("click", (event) => {
  if (!contextMenu) {
    return;
  }
  const target = event.target;
  if (target instanceof Element && target.closest(".context-menu")) {
    return;
  }
  contextMenu = null;
  render();
});

render();
send({ type: "ready" });
