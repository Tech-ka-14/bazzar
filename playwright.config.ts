import { defineConfig } from '@playwright/test';

const electronMode =
  process.env.BAZZAR_E2E_MODE === 'electron' ||
  process.argv.some(
    (argument, index) =>
      argument === '--project=electron' ||
      (argument === 'electron' && process.argv[index - 1] === '--project')
  );
process.env.BAZZAR_E2E_MODE = electronMode ? 'electron' : 'web';

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  globalTeardown: './e2e/global-teardown.ts',
  outputDir: './test-results',
  fullyParallel: false,
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: [['list'], ['html', { outputFolder: 'playwright-report', open: 'never' }]],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'web',
      // CI-friendly: global setup seeds DuckDB, starts FastAPI + Vite, and the
      // spec drives Chromium without Electron or a display server.
      use: { browserName: 'chromium' },
    },
    {
      name: 'electron',
      // Full-fidelity local mode: the spec launches Electron with args ['.']
      // and the real shell spawns its authenticated FastAPI sidecar.
      use: { browserName: 'chromium' },
    },
  ],
});
