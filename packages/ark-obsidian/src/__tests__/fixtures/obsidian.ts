/** Desktop host driver; Ark views and their composition run unchanged. */
export class ItemView {
  app: unknown;
  containerEl = document.createElement('div');
  constructor(leaf: { app: unknown }) {
    this.app = leaf.app;
    this.containerEl.append(document.createElement('div'), document.createElement('div'));
  }
}
export class Modal {}
/** Base for the plugin class itself; tests drive a real ArkPlugin without Obsidian runtime. */
export class Plugin {
  app: unknown;
  manifest: unknown;
  constructor(app?: unknown, manifest?: unknown) {
    this.app = app;
    this.manifest = manifest;
  }
}
/** Records its messages, so tests can assert that code raised the right notice. */
export class Notice {
  static shown: string[] = [];
  constructor(message: string | DocumentFragment, _timeout?: number) {
    Notice.shown.push(String(message));
  }
}
export class TFile {}
/**
 * The active-note view `定位` asks the workspace for. Only the two members the shell reads are
 * modelled: the editor it scrolls and the file it belongs to.
 */
export class MarkdownView {}
/** Native form row, shaped like the real one: name/desc/control all hang off the container. */
export class Setting {
  nameEl = document.createElement('div');
  descEl = document.createElement('div');
  controlEl = document.createElement('div');
  constructor(containerEl: HTMLElement) {
    containerEl.append(this.nameEl, this.controlEl);
  }
}
export const MarkdownRenderer = {};
export const setIcon = () => {};
export const requestUrl = () => { throw Error('Unexpected Obsidian HTTP request'); };
/**
 * `editorInfoField` is Obsidian's own editor→file `StateField`. The double only has to exist:
 * the extension reads it from inside a real CodeMirror editor, and the plugin's `onload` (the one
 * place it is passed along) is never driven from jsdom.
 */
export const editorInfoField = {};
