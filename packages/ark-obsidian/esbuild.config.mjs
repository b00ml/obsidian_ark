import esbuild from 'esbuild';
import { readFileSync } from 'node:fs';

const manifest = JSON.parse(readFileSync('./manifest.json', 'utf-8'));

await esbuild.build({
  entryPoints: ['src/main.ts'],
  bundle: true,
  // Obsidian provides these at runtime; the MCP SDK is bundled in.
  external: ['obsidian', 'electron', '@codemirror/view', '@codemirror/state'],
  format: 'cjs',
  target: 'es2022',
  platform: 'browser',
  outfile: 'dist/main.js',
  banner: { js: `/*! Ark ${manifest.version} */` },
  sourcemap: 'inline',
  logLevel: 'info',
});
