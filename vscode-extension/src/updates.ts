import * as http from "node:http";
import * as https from "node:https";
import type { UpdateFrequency, UpdateInfo } from "./protocol";
import { t } from "./i18n";

interface FeedError extends Error {
  status?: number;
}

export const UPDATE_FREQUENCIES: UpdateFrequency[] = ["daily", "weekly", "monthly", "never"];

const DAY_MS = 24 * 60 * 60 * 1000;
const FREQUENCY_INTERVAL_MS: Record<UpdateFrequency, number> = {
  daily: DAY_MS,
  weekly: 7 * DAY_MS,
  monthly: 30 * DAY_MS,
  never: 0,
};

export function checkIntervalMs(frequency: UpdateFrequency): number {
  return FREQUENCY_INTERVAL_MS[frequency] ?? DAY_MS;
}

export function isCheckDue(lastChecked: number, frequency: UpdateFrequency, now: number): boolean {
  const interval = checkIntervalMs(frequency);
  if (interval <= 0) {
    return false;
  }
  return lastChecked <= 0 || now < lastChecked || now - lastChecked >= interval;
}

export const RELEASE_FEEDS = [
  "https://api.github.com/repos/embed-lsy/Git-Workbench/releases/latest",
  "https://gitee.com/api/v5/repos/asd-ada/git-workbench/releases/latest",
];

const REQUEST_TIMEOUT_MS = 5000;
const MAX_FEED_BYTES = 512 * 1024;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);

function versionKey(value: string): number[] {
  const match = /^[vV]?(\d+(?:\.\d+)*)/.exec(value.trim());
  if (!match) {
    throw new Error(t("Invalid update information."));
  }
  return match[1].split(".").map((part) => Number(part));
}

export function isNewer(latest: string, current: string): boolean {
  const left = versionKey(latest);
  const right = versionKey(current);
  const width = Math.max(left.length, right.length);
  for (let index = 0; index < width; index += 1) {
    const difference = (left[index] ?? 0) - (right[index] ?? 0);
    if (difference !== 0) {
      return difference > 0;
    }
  }
  return false;
}

function fetchJson(url: string, redirects = 0): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    let parsed: URL;
    try {
      parsed = new URL(url);
    } catch {
      reject(new Error(t("Invalid update information.")));
      return;
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      reject(new Error(t("Invalid update information.")));
      return;
    }
    const client = parsed.protocol === "https:" ? https : http;
    const request = client.get(
      parsed,
      {
        headers: { Accept: "application/json", "User-Agent": "GitWorkbench" },
        timeout: REQUEST_TIMEOUT_MS,
      },
      (response) => {
        const status = response.statusCode ?? 0;
        if (REDIRECT_STATUSES.has(status) && response.headers.location && redirects < 3) {
          response.resume();
          const next = new URL(response.headers.location, parsed).toString();
          fetchJson(next, redirects + 1).then(resolve, reject);
          return;
        }
        if (status === 404) {
          response.resume();
          const error = new Error(t("No published release was found.")) as FeedError;
          error.status = 404;
          reject(error);
          return;
        }
        if (status < 200 || status >= 300) {
          response.resume();
          reject(new Error(t("The update server returned HTTP {0}.", status)));
          return;
        }
        let total = 0;
        const chunks: Buffer[] = [];
        response.on("data", (chunk: Buffer) => {
          total += chunk.length;
          if (total > MAX_FEED_BYTES) {
            request.destroy();
            reject(new Error(t("Invalid update information.")));
            return;
          }
          chunks.push(chunk);
        });
        response.on("end", () => {
          try {
            const payload = JSON.parse(Buffer.concat(chunks).toString("utf8")) as unknown;
            if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
              reject(new Error(t("Invalid update information.")));
              return;
            }
            resolve(payload as Record<string, unknown>);
          } catch {
            reject(new Error(t("Invalid update information.")));
          }
        });
        response.on("error", () => reject(new Error(t("Could not connect to the update server."))));
      },
    );
    request.on("timeout", () => {
      request.destroy();
      reject(new Error(t("Could not connect to the update server.")));
    });
    request.on("error", () => reject(new Error(t("Could not connect to the update server."))));
  });
}

export async function checkForUpdates(current: string, feed = ""): Promise<UpdateInfo> {
  const feeds = feed.trim() ? [feed.trim()] : RELEASE_FEEDS;
  let connectionError: Error | null = null;
  let notFound = false;
  for (const url of feeds) {
    let payload: Record<string, unknown>;
    try {
      payload = await fetchJson(url);
    } catch (error) {
      if ((error as FeedError).status === 404) {
        notFound = true;
      } else {
        connectionError = error instanceof Error ? error : new Error(String(error));
      }
      continue;
    }
    const rawTag = typeof payload.tag_name === "string" ? payload.tag_name.trim() : "";
    if (!rawTag) {
      throw new Error(t("Invalid update information."));
    }
    let available: boolean;
    try {
      available = isNewer(rawTag, current);
    } catch {
      throw new Error(t("Invalid update information."));
    }
    return {
      current,
      latest: rawTag.replace(/^[vV]/, ""),
      available,
      url: typeof payload.html_url === "string" ? payload.html_url.trim() : "",
      notes: typeof payload.body === "string"
        ? payload.body
        : typeof payload.name === "string"
          ? payload.name
          : "",
    };
  }
  if (connectionError) {
    throw connectionError;
  }
  if (notFound) {
    throw new Error(t("No published release was found."));
  }
  throw new Error(t("Could not connect to the update server."));
}
