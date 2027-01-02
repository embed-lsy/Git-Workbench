import * as cp from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { findOnPath, splitCommand } from "./backend";
import { t } from "./i18n";

export interface DesktopLaunchOptions {
  root: string;
  desktopCommand: string;
  backendCommand: string;
  pythonPath: string;
}

function resolveExecutable(program: string): string | undefined {
  if (path.isAbsolute(program) || program.includes("/") || program.includes("\\")) {
    return program;
  }
  return findOnPath(program);
}

function siblingDesktop(program: string): string | undefined {
  const executable = resolveExecutable(program);
  if (!executable) {
    return undefined;
  }
  const base = executable.split(/[\\/]/).pop()?.toLowerCase() ?? "";
  if (!/^git-workbench(\.exe|\.cmd)?$/.test(base)) {
    return undefined;
  }
  const directory = path.dirname(executable);
  for (const name of ["GitWorkbench.exe", "GitWorkbench"]) {
    const candidate = path.join(directory, name);
    try {
      if (fs.statSync(candidate).isFile()) {
        return candidate;
      }
    } catch {
      // Try the next candidate.
    }
  }
  return undefined;
}

export function resolveDesktopCommand(options: DesktopLaunchOptions): string[] {
  const configured = splitCommand(options.desktopCommand);
  if (configured.length > 0) {
    return [...configured, options.root];
  }
  const backend = splitCommand(options.backendCommand);
  if (backend.length > 0) {
    const sibling = siblingDesktop(backend[0]);
    if (sibling) {
      return [sibling, options.root];
    }
  }
  for (const name of ["git-workbench.exe", "git-workbench.cmd", "git-workbench"]) {
    const backendOnPath = findOnPath(name);
    const sibling = backendOnPath ? siblingDesktop(backendOnPath) : undefined;
    if (sibling) {
      return [sibling, options.root];
    }
  }
  for (const name of ["GitWorkbench.exe", "GitWorkbench"]) {
    const onPath = findOnPath(name);
    if (onPath) {
      return [onPath, options.root];
    }
  }
  return [options.pythonPath, "-m", "git_workbench", options.root];
}

export async function launchDesktop(options: DesktopLaunchOptions): Promise<void> {
  const [program, ...args] = resolveDesktopCommand(options);
  if (!program) {
    throw new Error(t("No desktop client launch command is configured."));
  }
  await new Promise<void>((resolve, reject) => {
    let settled = false;
    const child = cp.spawn(program, args, {
      cwd: options.root,
      detached: true,
      stdio: "ignore",
    });
    child.once("error", (error) => {
      if (settled) {
        return;
      }
      settled = true;
      reject(new Error(t("Could not start the desktop client: {0}", error.message)));
    });
    child.once("spawn", () => {
      if (settled) {
        return;
      }
      settled = true;
      child.unref();
      resolve();
    });
  });
}
