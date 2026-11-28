import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // Components mount into a plain DOM container exactly like the future /app shell would.
    environment: 'jsdom',
    include: ['src/**/__tests__/**/*.test.ts', 'src/**/__tests__/**/*.test.tsx'],
  },
});
