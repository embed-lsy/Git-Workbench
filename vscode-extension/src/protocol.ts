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

export type UpdateFrequency = "daily" | "weekly" | "monthly" | "never";

export interface UpdateInfo {
  current: string;
  latest: string;
  available: boolean;
  url: string;
  notes: string;
}

export interface CommitEdge {
  left: number;
  right: number;
  color: string;
  start: number;
  end: number;
}

export interface HistoryCommit {
  oid: string;
  parents: string[];
  author: string;
  email: string;
  date: string;
  refs: string;
  subject: string;
  role: string;
  roleName: string;
  color: string;
  unmarked: boolean;
  overridden: boolean;
  lane: number;
  laneColor: string;
  edges: CommitEdge[];
}

export interface HistoryLegend {
  role: string;
  name: string;
  color: string;
  count: number;
}

export interface LocalBranch {
  name: string;
  oid: string;
  current: boolean;
}

export interface RemoteBranch {
  name: string;
  oid: string;
  remote: string;
}

export interface RemoteEntry {
  name: string;
  fetchUrls: string[];
  pushUrls: string[];
  title: string;
}

export interface Upstream {
  remote: string;
  branch: string;
}

export interface AgentEntry {
  id: string;
  name: string;
  email: string;
  aliases: string[];
  marker: string;
  nameAliases: string[];
}

export interface CollaboratorsState {
  mine: string[];
  agents: AgentEntry[];
}

export interface IdentityState {
  name: string;
  email: string;
}

export interface SettingsState {
  schemaVersion: number;
  root: string;
  name: string;
  head: CommitActionHead;
  remotes: RemoteEntry[];
  remoteBranches: RemoteBranch[];
  defaultRemote: string;
  upstream: Upstream;
  collaborators: CollaboratorsState;
  identity: IdentityState;
}

export interface RoleOption {
  role: string;
  name: string;
  color: string;
}

export interface HistoryState {
  schemaVersion: number;
  root: string;
  name: string;
  branch: string;
  detached: boolean;
  head: string;
  commits: HistoryCommit[];
  localBranches: LocalBranch[];
  remoteBranches: RemoteBranch[];
  remotes: RemoteEntry[];
  upstream: Upstream;
  roleOptions: RoleOption[];
  graphWidth: number;
  more: boolean;
  legend: HistoryLegend[];
}

export interface CommitFile {
  path: string;
  status: string;
  statusName: string;
  original: string | null;
}

export interface CommitFilesState {
  oid: string;
  parents: string[];
  subject: string;
  files: CommitFile[];
}

export interface ContentSide {
  exists: boolean;
  text: string;
  binary: boolean;
  tooLarge: boolean;
}

export interface CommitFileContentState {
  schemaVersion: number;
  oid: string;
  parent: string;
  subject: string;
  path: string;
  original: string | null;
  status: string;
  statusName: string;
  before: ContentSide;
  after: ContentSide;
}

export interface ChangeItem {
  path: string;
  original: string | null;
  staged: string;
  working: string;
  conflicted: boolean;
  status: string;
  agentId: string;
}

export interface AgentIdentity {
  id: string;
  name: string;
  role: string;
  color: string;
}

export interface CommitAttribution {
  forcedAgent: AgentIdentity | null;
  error: string;
  pending: TaskPending[];
}

export interface CommitContextState {
  schemaVersion: number;
  root: string;
  name: string;
  head: { branch: string | null; oid: string };
  operation: string;
  changes: ChangeItem[];
  identities: {
    mine: { id: string; name: string; color: string };
    agents: AgentIdentity[];
  };
  attribution: CommitAttribution;
}

export interface CommitIdentity {
  kind: "me" | "agent";
  id?: string;
}

export interface CommitResult {
  schemaVersion: number;
  head: { branch: string | null; oid: string };
  message: string;
  identity: { kind: "me" | "agent"; id?: string; name?: string };
}

export interface CommitActionHead {
  branch: string | null;
  oid: string;
}

export type CommitAction =
  | "restore"
  | "createBranch"
  | "switchBranch"
  | "mergeBranch"
  | "deleteBranch"
  | "classify"
  | "clearClassification";

export interface BranchActionResult {
  schemaVersion: number;
  name: string;
  switched?: boolean;
  head: CommitActionHead;
}

export interface RestoreTarget {
  oid: string;
  subject: string;
}

export interface RestoreFile {
  path: string;
  status: string;
  statusName: string;
}

export interface RestorePlan {
  schemaVersion: number;
  target: RestoreTarget;
  head: CommitActionHead;
  files: RestoreFile[];
}

export interface RestoreResult {
  schemaVersion: number;
  target: RestoreTarget;
  changed: boolean;
  files: number;
  head: CommitActionHead;
}

export interface ClassifyResult {
  schemaVersion: number;
  oid: string;
  role: string;
  roleName: string;
  color: string;
  unmarked: boolean;
  overridden: boolean;
}

export type WebviewToHostMessage =
  | { type: "ready" }
  | { type: "refresh" }
  | { type: "openFile"; taskPath: string; relativePath: string }
  | { type: "openWorktree"; taskPath: string }
  | { type: "loadHistory"; limit: number }
  | { type: "loadCommitFiles"; oid: string }
  | { type: "openCommitDiff"; oid: string; path: string }
  | { type: "loadCommitContext"; paths: string[] }
  | {
      type: "commit";
      paths: string[];
      message: string;
      identity: CommitIdentity;
      expectedHead: CommitActionHead;
    }
  | {
      type: "commitAction";
      action: CommitAction;
      oid: string;
      expectedHead: CommitActionHead;
    }
  | { type: "openDesktop" }
  | { type: "loadSettings" }
  | { type: "setConfig"; key: "language" | "updateCheckFrequency" | "showRemoteBranches" | "refreshInterval"; value: string | number | boolean }
  | { type: "checkUpdates" }
  | { type: "remoteAdd"; name: string; url: string }
  | { type: "defaultRemote"; name: string }
  | { type: "fetchRemote"; remote: string; prune?: boolean }
  | { type: "setUpstream"; remote: string; branch: string; expectedHead: CommitActionHead }
  | {
      type: "pushBranch";
      remote: string;
      branch: string;
      source: string;
      setUpstream: boolean;
      expectedHead: CommitActionHead;
    }
  | { type: "collaboratorsSave"; collaborators: Record<string, unknown> }
  | { type: "identitySave"; name: string; email: string };

export type HostToWebviewMessage =
  | { type: "state"; state: TaskPanelState | null; error?: string }
  | { type: "language"; language: "en" | "zh" }
  | { type: "error"; message: string }
  | { type: "notice"; message: string }
  | { type: "busy"; busy: boolean }
  | { type: "history"; history: HistoryState | null; error?: string }
  | { type: "commitFiles"; oid: string; files: CommitFilesState | null; error?: string }
  | { type: "commitContext"; paths: string[]; context: CommitContextState | null; error?: string }
  | { type: "settings"; settings: SettingsState | null; error?: string }
  | { type: "config"; language: string; updateCheckFrequency: UpdateFrequency; showRemoteBranches: boolean; refreshInterval: number }
  | { type: "operationDone" }
  | { type: "committed"; result: CommitResult }
  | { type: "workspaceChanged"; resetCommit: boolean };
