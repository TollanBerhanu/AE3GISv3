import { defineConfig, devices } from '@playwright/test';

// The main paths of an instructor, a student and the admin, in a real browser on the
// demo (`./start.sh --demo`, started afresh: the tests change what they find).
//   npm run test:e2e            E2E_URL=http://127.0.0.1:3200 npm run test:e2e
export default defineConfig({
  testDir: './e2e',
  // One demo for all: what one test does must not surprise another.
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [['github'], ['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    ...devices['Desktop Chrome'],
    baseURL: process.env.E2E_URL ?? 'http://127.0.0.1:3000',
    viewport: { width: 1440, height: 900 },
    actionTimeout: 10_000,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
