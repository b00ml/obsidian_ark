import esbuild from 'esbuild';
import { readFileSync, writeFileSync, copyFileSync, appendFileSync, existsSync, mkdirSync } from 'node:fs';

const manifest = JSON.parse(readFileSync('./manifest.json', 'utf-8'));

// Ensure dist directory exists
if (!existsSync('./dist')) {
  mkdirSync('./dist');
}

await esbuild.build({
  entryPoints: ['src/main.ts'],
  bundle: true,
  // Obsidian provides these at runtime; the MCP SDK is bundled in.
  external: ['obsidian', 'electron', '@codemirror/view', '@codemirror/state', 'child_process', 'fs', 'path'],
  format: 'cjs',
  target: 'es2022',
  platform: 'browser',
  outfile: 'dist/main.js',
  banner: { js: `/*! Ark ${manifest.version} */` },
  sourcemap: 'inline',
  logLevel: 'info',
});

// Copy manifest.json to dist
copyFileSync('./manifest.json', './dist/manifest.json');

// Copy styles.css if it exists
if (existsSync('./styles.css')) {
  copyFileSync('./styles.css', './dist/styles.css');
} else if (existsSync('./src/styles.css')) {
  copyFileSync('./src/styles.css', './dist/styles.css');
} else {
  // Create empty styles.css if none exists
  writeFileSync('./dist/styles.css', '/* Ark Obsidian Plugin Styles */\n');
}

// Append the ark-ui shared token stylesheet (theme presets live in `[data-ark-theme=...]`
// blocks there; the controller's `host` preset writes nothing, so it stays inert unless used).
const arkUiTokens = '../ark-ui/src/tokens.css';
if (existsSync(arkUiTokens)) {
  appendFileSync('./dist/styles.css', `\n/* ---- appended from packages/ark-ui/src/tokens.css ---- */\n${readFileSync(arkUiTokens, 'utf-8')}`);
}

// Append the ark-ui SplitDiffView stylesheet. Every selector is `ark-diff-*` scoped, so it can
// only affect the diff view; appending keeps `styles.css` itself free of shared-primitive CSS.
const arkUiDiffCss = '../ark-ui/src/splitDiff/splitDiff.css';
if (existsSync(arkUiDiffCss)) {
  appendFileSync('./dist/styles.css', `\n/* ---- appended from packages/ark-ui/src/splitDiff/splitDiff.css ---- */\n${readFileSync(arkUiDiffCss, 'utf-8')}`);
}

console.log('\n✓ Built dist/main.js');
console.log('✓ Copied manifest.json');
console.log('✓ Created/copied styles.css');
