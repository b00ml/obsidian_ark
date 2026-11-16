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
export class Notice {}
export class TFile {}
export class Setting {}
export const MarkdownRenderer = {};
export const setIcon = () => {};
export const requestUrl = () => { throw Error('Unexpected Obsidian HTTP request'); };
