import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';

/** Semantic desktop observations, retained for review outside the assertion output. */
export function saveResult(name: string, observations: object): unknown {
  const directory = new URL(`../../../../../.scratch/test-runs/frontend/${name}/`, import.meta.url);
  mkdirSync(directory, { recursive: true });
  const path = new URL('result.json', directory);
  const stable = JSON.stringify(observations, (_key, value: unknown) => value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b))) : value, 2);
  writeFileSync(path, stable + '\n');
  return JSON.parse(readFileSync(path, 'utf8'));
}
