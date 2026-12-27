export interface TaskPending {
  agentId: string;
  count: number;
}

export interface TaskItem {
  key: string;
  path: string;
  isMain: boolean;
  agentId: string;
  module: string;
  branch: string;
  head: string;
  changed: number;
  clean: boolean;
  conflict: boolean;
  unresolved: boolean;
  ahead: number;
  behind: number;
  latest: string;
  pending: TaskPending[];
  conflictPaths: string[];
  conflictWith: string[];
  missing: boolean;
  error: string;
}

export interface TaskPanelState {
  schemaVersion: number;
  root: string;
  name: string;
  tasks: TaskItem[];
}

export type WebviewToHostMessage =
  | { type: "ready" }
  | { type: "refresh" }
  | { type: "openFile"; taskPath: string; relativePath: string }
  | { type: "openWorktree"; taskPath: string };

export type HostToWebviewMessage =
  | { type: "state"; state: TaskPanelState | null; error?: string }
  | { type: "error"; message: string }
  | { type: "busy"; busy: boolean };
