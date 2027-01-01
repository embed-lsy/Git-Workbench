import * as vscode from "vscode";

export class DiffContentProvider implements vscode.TextDocumentContentProvider, vscode.Disposable {
  static readonly scheme = "git-workbench-diff";
  private readonly contents = new Map<string, string>();
  private sequence = 0;

  provideTextDocumentContent(uri: vscode.Uri): string {
    return this.contents.get(uri.path) ?? "";
  }

  createPair(filename: string, before: string, after: string): [vscode.Uri, vscode.Uri] {
    this.sequence += 1;
    const base = filename.split("/").pop()?.replace(/[\\/:*?"<>|]/g, "_") || "file";
    const beforeUri = vscode.Uri.from({
      scheme: DiffContentProvider.scheme,
      path: `/before/${this.sequence}/${base}`,
    });
    const afterUri = vscode.Uri.from({
      scheme: DiffContentProvider.scheme,
      path: `/after/${this.sequence}/${base}`,
    });
    this.contents.set(beforeUri.path, before);
    this.contents.set(afterUri.path, after);
    return [beforeUri, afterUri];
  }

  dispose(): void {
    this.contents.clear();
  }
}
