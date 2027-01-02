import * as vscode from "vscode";
import { translate, type Language } from "./webview/messages";

/** Resolves the configured language preference; `auto` follows the IDE language. */
export function language(): Language {
  const preference = vscode.workspace.getConfiguration("gitWorkBench").get<string>("language", "auto");
  if (preference === "zh" || preference === "en") {
    return preference;
  }
  return vscode.env.language.toLowerCase().startsWith("zh") ? "zh" : "en";
}

export function t(text: string, ...args: Array<string | number>): string {
  return translate(language(), text, ...args);
}
