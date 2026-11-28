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
export class Setting {}
export const MarkdownRenderer = {};
export const setIcon = () => {};
export const requestUrl = () => { throw Error('Unexpected Obsidian HTTP request'); };
