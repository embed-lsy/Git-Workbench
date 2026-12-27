import "./style.css";
import type { HostToWebviewMessage, TaskItem, TaskPanelState, WebviewToHostMessage } from "../protocol";

declare function acquireVsCodeApi(): {
  postMessage(message: WebviewToHostMessage): void;
};

const vscode = acquireVsCodeApi();
const app = document.getElementById("app") as HTMLElement;

let panel: TaskPanelState | null = null;
let error: string | null = null;
let busy = false;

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

function taskLabel(task: TaskItem): string {
  if (task.isMain) {
    return "主工作区";
  }
  return task.module || basename(task.path) || task.path;
}

function pendingText(task: TaskItem): string {
  if (task.pending.length === 0) {
    return "";
  }
  return task.pending.map((item) => `${item.agentId} ${item.count}`).join("、");
}

function renderHeader(): HTMLElement {
  const header = el("header", "header");
  const title = el("div", "title-group");
  title.append(el("div", "repo-name", panel?.name ?? "Git 工作台"));
  let subtitle = "等待打开仓库";
  if (panel) {
    const overlap = panel.tasks.filter((task) => task.conflictPaths.length > 0).length;
    subtitle = `${panel.tasks.length} 个任务${overlap > 0 ? ` · ${overlap} 个存在路径重叠` : ""}`;
  }
  title.append(el("div", "subtitle", subtitle));
  header.append(title);
  header.append(button(busy ? "刷新中…" : "刷新", "btn ghost", () => {
    send({ type: "refresh" });
  }, busy));
  return header;
}

function renderError(): HTMLElement | null {
  if (!error) {
    return null;
  }
  const banner = el("div", "banner error");
  banner.append(el("div", "banner-text", error));
  return banner;
}

function renderOverlap(task: TaskItem): HTMLElement | null {
  if (task.conflictPaths.length === 0) {
    return null;
  }
  const block = el("div", "overlap");
  const others = task.conflictWith.join("、");
  block.append(el("div", "overlap-title", `与 ${others} 修改了相同路径`));
  const paths = el("div", "overlap-paths");
  task.conflictPaths.forEach((relativePath) => {
    const link = el("button", "path-link", relativePath);
    link.type = "button";
    link.title = `在 ${taskLabel(task)} 中打开 ${relativePath}`;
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
    badges.append(el("span", "badge danger", "目录缺失"));
  }
  if (task.unresolved) {
    badges.append(el("span", "badge danger", "Git 冲突中"));
  }
  if (hasOverlap) {
    badges.append(el("span", "badge conflict-badge", `${task.conflictPaths.length} 处路径重叠`));
  }
  head.append(names);
  if (badges.childElementCount > 0) {
    head.append(badges);
  }
  card.append(head);

  const meta = el("div", "task-meta");
  const branch = task.branch || "分离 HEAD";
  const branchItem = el("span", "meta-item", `分支 ${branch}`);
  if (task.head) {
    branchItem.title = `HEAD ${task.head}`;
  }
  meta.append(branchItem);
  meta.append(el("span", "meta-item", task.changed > 0 ? `未提交 ${task.changed}` : "工作树干净"));
  if (task.ahead || task.behind) {
    meta.append(el("span", "meta-item", `↑${task.ahead} ↓${task.behind}`));
  }
  const pending = pendingText(task);
  if (pending) {
    const item = el("span", "meta-item", `待提交 ${pending}`);
    item.title = "主工作区中已登记给 Agent、等待提交的文件数";
    meta.append(item);
  }
  card.append(meta);

  if (task.latest) {
    const latest = el("div", "task-latest", `最近提交：${task.latest}`);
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
    card.append(el("div", "note error-note", "当前工作树存在 Git 冲突，请在内置 Git 或合并编辑器中处理。"));
  }
  if (task.error) {
    card.append(el("div", "note error-note", task.error));
  }
  if (!task.isMain) {
    const actions = el("div", "task-actions");
    actions.append(button("打开工作树", "btn ghost", () => {
      send({ type: "openWorktree", taskPath: task.path });
    }, task.missing || busy));
    card.append(actions);
  }
  return card;
}

function renderBody(): HTMLElement {
  const container = el("div", "body");
  if (!panel) {
    if (!error) {
      container.append(el("div", "empty", "请在 Trae 或 VS Code 中打开一个 Git 仓库文件夹。"));
    }
    return container;
  }
  if (panel.tasks.length === 0) {
    container.append(el("div", "empty", "没有可显示的工作树任务。"));
    return container;
  }
  const header = el("div", "section-header");
  header.append(el("span", "section-title", "工作树任务"), el("span", "count", String(panel.tasks.length)));
  container.append(header);
  const list = el("div", "tasks");
  panel.tasks.forEach((task) => list.append(renderTask(task)));
  container.append(list);
  container.append(el("div", "hint", "单仓库 Git 操作请使用内置源代码管理；这里只汇总多工作树任务和跨任务路径重叠。"));
  return container;
}

function render(): void {
  app.replaceChildren();
  const wrapper = el("div", "workbench");
  wrapper.append(renderHeader());
  const errorBanner = renderError();
  if (errorBanner) {
    wrapper.append(errorBanner);
  }
  if (busy && !panel) {
    wrapper.append(el("div", "loading", "正在读取多工作树任务…"));
  }
  wrapper.append(renderBody());
  if (busy && panel) {
    wrapper.append(el("div", "status-line", "正在刷新任务…"));
  }
  app.append(wrapper);
}

window.addEventListener("message", (event: MessageEvent<HostToWebviewMessage>) => {
  const message = event.data;
  if (!message || typeof message !== "object") {
    return;
  }
  if (message.type === "state") {
    panel = message.state;
    error = message.error ?? null;
  } else if (message.type === "error") {
    error = message.message;
  } else if (message.type === "busy") {
    busy = message.busy;
  }
  render();
});

render();
send({ type: "ready" });
