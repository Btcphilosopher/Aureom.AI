import * as monaco from "monaco-editor";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import JsonWorker from "monaco-editor/language/json/json.worker.js?worker";
import TsWorker from "monaco-editor/language/typescript/ts.worker.js?worker";
import { api, type OpenFile } from "./api";

self.MonacoEnvironment = {
  getWorker: (_, label) => (label === "typescript" || label === "javascript" ? new TsWorker() : label === "json" ? new JsonWorker() : new EditorWorker()),
};

const LANGUAGES: Record<string, string> = { bash: "shell", systemverilog: "systemverilog", cpp: "cpp", c: "c" };
const BY_NAME: [RegExp, string][] = [[/\.md$/, "markdown"], [/\.json$/, "json"], [/\.ya?ml$/, "yaml"], [/\.toml$|\.cfg$|\.ini$/, "ini"], [/\.html$/, "html"], [/\.css$/, "css"], [/\.xml$/, "xml"], [/Dockerfile$/, "dockerfile"]];

export function languageFor(path: string, language: string | null): string {
  if (language) return LANGUAGES[language] ?? language;
  return BY_NAME.find(([pattern]) => pattern.test(path))?.[1] ?? "plaintext";
}

const dark = matchMedia("(prefers-color-scheme: dark)");
function theme(): void {
  const styles = getComputedStyle(document.documentElement);
  // The build shortens #ffffff to #fff, which the editor does not accept.
  const color = (name: string) => styles.getPropertyValue(name).trim().replace(/^#(\w)(\w)(\w)$/, "#$1$1$2$2$3$3");
  monaco.editor.defineTheme("genii", {
    base: dark.matches ? "vs-dark" : "vs", inherit: true, rules: [],
    colors: { "editor.background": color("--surface"), "editorGutter.background": color("--surface"), "editorLineNumber.foreground": color("--faint"), "editor.lineHighlightBackground": color("--sunken"), "editorWidget.background": color("--raised"), "focusBorder": color("--accent") },
  });
  monaco.editor.setTheme("genii");
}
theme();
dark.addEventListener("change", theme);

// ---------------------------------------------------------------- open files

export interface Buffer { path: string; sha: string | null; saved: string; server: boolean; symbols: OpenFile["symbols"] }
interface Workbench { slug: string; buffers: Map<string, Buffer>; open: (path: string, line?: number, column?: number) => void; changed: () => void }
let bench: Workbench | null = null;
export const attach = (next: Workbench | null): void => void (bench = next);

const uriOf = (slug: string, path: string) => monaco.Uri.from({ scheme: "genii", authority: slug, path: `/${path}` });
export const pathOf = (uri: monaco.Uri): string => uri.path.slice(1);
export const modelOf = (slug: string, path: string) => monaco.editor.getModel(uriOf(slug, path));

/** Loads a file into the editor once; unsaved text is kept until it is saved or closed. */
export async function load(slug: string, path: string, buffers: Map<string, Buffer>): Promise<monaco.editor.ITextModel> {
  const present = modelOf(slug, path);
  if (present && buffers.has(path)) return present;
  const file = await api<OpenFile>("GET", `/projects/${slug}/file?path=${encodeURIComponent(path)}`);
  buffers.set(path, { path, sha: file.sha, saved: file.content, server: file.server, symbols: file.symbols });
  if (present) {
    if (present.getValue() !== file.content) present.setValue(file.content);
    return present;
  }
  const again = modelOf(slug, path);
  return again ?? monaco.editor.createModel(file.content, languageFor(path, file.language), uriOf(slug, path));
}

export const dirty = (slug: string, buffer: Buffer): boolean => (modelOf(slug, buffer.path)?.getValue() ?? buffer.saved) !== buffer.saved;

// ---------------------------------------------------------------- language servers

type Range = { line: number; column: number; end_line: number; end_column: number };
type Location = Range & { path: string | null };
const span = (r: Range): monaco.IRange => ({ startLineNumber: r.line, startColumn: r.column, endLineNumber: r.end_line, endColumn: r.end_column });

async function ask<T>(method: string, model: monaco.editor.ITextModel, position?: monaco.Position, more: object = {}): Promise<T | null> {
  const path = pathOf(model.uri);
  if (!bench?.buffers.get(path)?.server) return null;
  return api<T>("POST", `/projects/${bench.slug}/lsp`, { method, path, text: model.getValue(), line: position?.lineNumber ?? 1, column: position?.column ?? 1, ...more });
}

async function locations(method: string, model: monaco.editor.ITextModel, position: monaco.Position): Promise<monaco.languages.Location[]> {
  const current = bench;
  const found = (await ask<Location[]>(method, model, position).catch(() => null)) ?? [];
  const inside = found.filter((l) => l.path !== null);
  // The editor can only show places in files it has loaded.
  await Promise.all([...new Set(inside.map((l) => l.path!))].map((p) => current && load(current.slug, p, current.buffers).catch(() => null)));
  return current ? inside.map((l) => ({ uri: uriOf(current.slug, l.path!), range: span(l) })) : [];
}

const KINDS = [0, 18, 0, 1, 2, 3, 4, 5, 7, 8, 9, 12, 13, 15, 17, 27, 19, 20, 21, 23, 16, 14, 6, 10, 11, 24];
const SERVED = ["python", "rust", "c", "cpp", "go", "typescript", "javascript"];
for (const id of SERVED) {
  monaco.languages.registerDefinitionProvider(id, { provideDefinition: (m, p) => locations("definition", m, p) });
  monaco.languages.registerReferenceProvider(id, { provideReferences: (m, p) => locations("references", m, p) });
  monaco.languages.registerHoverProvider(id, {
    provideHover: async (m, p) => {
      const found = await ask<{ text: string }>("hover", m, p).catch(() => null);
      return found?.text ? { contents: [{ value: found.text }] } : null;
    },
  });
  monaco.languages.registerCompletionItemProvider(id, {
    triggerCharacters: [".", ":", ">"],
    provideCompletionItems: async (m, p) => {
      const word = m.getWordUntilPosition(p);
      const range = { startLineNumber: p.lineNumber, endLineNumber: p.lineNumber, startColumn: word.startColumn, endColumn: word.endColumn };
      const items = (await ask<{ label: string; kind: number; detail: string; insert: string; sort: string }[]>("completion", m, p).catch(() => null)) ?? [];
      return { suggestions: items.map((i) => ({ label: i.label.trim(), kind: KINDS[i.kind] ?? 18, detail: i.detail, insertText: i.insert, sortText: i.sort, range })) };
    },
  });
  monaco.languages.registerRenameProvider(id, {
    provideRenameEdits: async (m, p, name) => {
      const current = bench;
      try {
        const edits = (await ask<Record<string, (Range & { text: string })[]>>("rename", m, p, { new_name: name })) ?? {};
        if (!current || !Object.keys(edits).length) return { edits: [], rejectReason: "Nothing can be renamed here." };
        await Promise.all(Object.keys(edits).map((path) => load(current.slug, path, current.buffers)));
        return { edits: Object.entries(edits).flatMap(([path, list]) => list.map((e) => ({ resource: uriOf(current.slug, path), versionId: undefined, textEdit: { range: span(e), text: e.text } }))) };
      } catch (e) {
        return { edits: [], rejectReason: (e as Error).message };
      }
    },
  });
}

monaco.editor.registerEditorOpener({
  openCodeEditor: (_source, resource, target) => {
    if (resource.scheme !== "genii") return false;
    const at = target && ("lineNumber" in target ? target : { lineNumber: target.startLineNumber, column: target.startColumn });
    bench?.open(pathOf(resource), at?.lineNumber, at?.column);
    return true;
  },
});

export interface Marker { path: string; line: number; column: number; severity: string; message: string; source: string }

/** Problems the language server finds in the text as it is on the screen. */
export async function diagnose(model: monaco.editor.ITextModel): Promise<Marker[] | null> {
  const version = model.getVersionId();
  const found = await ask<(Range & { severity: string; message: string; source: string })[]>("diagnostics", model).catch(() => null);
  if (!found || model.isDisposed() || model.getVersionId() !== version) return null;
  const severity = { error: monaco.MarkerSeverity.Error, warning: monaco.MarkerSeverity.Warning, info: monaco.MarkerSeverity.Info } as Record<string, monaco.MarkerSeverity>;
  monaco.editor.setModelMarkers(model, "server", found.map((d) => ({ ...span(d), severity: severity[d.severity]!, message: d.message, source: d.source })));
  return found.map((d) => ({ path: pathOf(model.uri), line: d.line, column: d.column, severity: d.severity, message: d.message, source: d.source }));
}

export { monaco };
