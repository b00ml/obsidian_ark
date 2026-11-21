import { defineConfig } from 'vitest/config';
import { fileURLToPath } from 'node:url';

export default defineConfig({
  resolve: { alias: { obsidian: fileURLToPath(new URL('./src/__tests__/fixtures/obsidian.ts', import.meta.url)) } },
  test: {
    environment: 'node',
    include: ['src/**/__tests__/**/*.test.ts'],
    // Chromium-contract fetch stand-in: receiver bugs must fail here, not in the real window.
    setupFiles: ['./src/__tests__/setup/fetchContract.ts'],
  },
});
