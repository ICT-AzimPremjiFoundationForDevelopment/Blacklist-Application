import 'dotenv/config';
import { defineConfig, devices } from '@playwright/test';

const browserChannel =
  process.env.PLAYWRIGHT_BROWSER_CHANNEL === 'chrome' ||
  process.env.PLAYWRIGHT_BROWSER_CHANNEL === 'msedge'
    ? process.env.PLAYWRIGHT_BROWSER_CHANNEL
    : undefined;

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL:
      process.env.PLAYWRIGHT_BASE_URL ??
      'https://uatapplytest.azimpremjiuniversity.edu.in',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], channel: browserChannel },
    },
  ],
});
