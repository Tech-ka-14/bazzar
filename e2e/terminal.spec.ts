import { expect, test, type ElectronApplication, type Page } from '@playwright/test';
import { _electron } from 'playwright';
import net from 'node:net';
import type { Browser } from '@playwright/test';

const API_HEALTH = 'http://127.0.0.1:8787/api/v1/health';

type BazzarWindow = Window & {
  bazzar?: { getApiToken?: () => Promise<string> };
};

async function waitForSidecarListener(): Promise<void> {
  await expect
    .poll(
      () =>
        new Promise<boolean>((resolve) => {
          const socket = net.createConnection({ host: '127.0.0.1', port: 8787 });
          const finish = (ready: boolean) => {
            socket.destroy();
            resolve(ready);
          };
          socket.setTimeout(1_000);
          socket.once('connect', () => finish(true));
          socket.once('timeout', () => finish(false));
          socket.once('error', () => finish(false));
        }),
      { timeout: 45_000 }
    )
    .toBe(true);
}

async function waitForHealth(page: Page): Promise<void> {
  await expect
    .poll(
      () =>
        page.evaluate(async (healthUrl) => {
          try {
            const bazzar = (window as BazzarWindow).bazzar;
            const token = bazzar?.getApiToken ? await bazzar.getApiToken() : '';
            const headers = token ? { Authorization: `Bearer ${token}` } : {};
            const [live, ready] = await Promise.all([
              fetch(healthUrl, { headers }),
              fetch(`${healthUrl}/ready`, { headers }),
            ]);
            return live.ok && ready.ok;
          } catch {
            return false;
          }
        }, API_HEALTH),
      { timeout: 45_000 }
    )
    .toBe(true);
}

async function expectNonEmptyChart(page: Page, alt: string): Promise<void> {
  const image = page.getByRole('img', { name: alt, exact: true });
  await expect(image).toBeVisible({ timeout: 30_000 });
  await expect
    .poll(() => image.evaluate((element) => (element as HTMLImageElement).naturalWidth))
    .toBeGreaterThan(0);
  const chart = await image.evaluate(async (element) => {
    const chartImage = element as HTMLImageElement;
    const canvas = document.createElement('canvas');
    canvas.width = chartImage.naturalWidth;
    canvas.height = chartImage.naturalHeight;
    canvas.getContext('2d')?.drawImage(chartImage, 0, 0);
    // Re-encoding the decoded image verifies non-empty pixels without a
    // blob: fetch, which the production CSP deliberately does not allow.
    const pixels = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'));
    return { source: chartImage.src, byteLength: pixels?.size || 0 };
  });
  expect(chart.source.startsWith('blob:')).toBe(true);
  expect(chart.byteLength).toBeGreaterThan(1_000);
}

async function navigate(page: Page, name: string): Promise<void> {
  await page.locator('nav').getByRole('button', { name, exact: true }).click();
}

async function terminalJourney(page: Page): Promise<void> {
  await expect(page.getByRole('button', { name: 'ENTER', exact: true })).toBeVisible();
  await waitForHealth(page);
  await page.getByRole('button', { name: 'ENTER', exact: true }).click();

  await expect(page.getByText('Kite: not configured', { exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Market Indices', exact: true })).toBeVisible();
  await expect(page.getByText('NIFTY 50', { exact: true }).first()).toBeVisible();

  await navigate(page, 'Indices');
  await expect(page.getByRole('heading', { name: 'Indices', exact: true })).toBeVisible();
  await page.getByPlaceholder('Filter indices...').fill('NIFTY 50');
  const indexSuggestion = page.getByRole('listitem').filter({ hasText: 'NIFTY 50' }).first();
  await expect(indexSuggestion).toBeVisible();
  await indexSuggestion.click();
  await page.getByRole('cell', { name: 'NIFTY 50', exact: true }).first().click();
  await expectNonEmptyChart(page, 'NIFTY 50 daily candlestick chart');

  await navigate(page, 'Benchmarks');
  await expect(
    page.getByRole('heading', { name: 'RBI Government Bonds (G-Sec)', exact: true })
  ).toBeVisible();
  await expectNonEmptyChart(page, 'RBI Government Bonds (G-Sec) chart');

  await navigate(page, 'Equity');
  await expect(page.getByRole('heading', { name: 'Stock Deep Dive', exact: true })).toBeVisible();
  await page.getByPlaceholder('Analyze any stock (chart + risk)...').fill('INFY');
  const suggestion = page.getByRole('listitem').filter({ hasText: 'Infosys (E2E fixture)' });
  await expect(suggestion).toBeVisible();
  await suggestion.click();
  await expect(page.getByText('Infosys (E2E fixture) (INFY · NSE)', { exact: true })).toBeVisible();
  await expectNonEmptyChart(page, 'INFY chart');
  await expect(page.getByText('Loading risk analytics...', { exact: true })).toHaveCount(0);

  await navigate(page, 'Home');
  await expect(page.getByRole('heading', { name: 'Manual Portfolio', exact: true })).toBeVisible();
}

test('offline terminal journey boots, navigates, searches and renders charts', async ({
  playwright,
}, testInfo) => {
  const electronMode = testInfo.project.name === 'electron';
  let electronApp: ElectronApplication | undefined;
  let browser: Browser | undefined;
  let page: Page;
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const unauthorized: string[] = [];

  try {
    if (electronMode) {
      if (!process.env.BAZZAR_DATA_DIR) {
        throw new Error('Electron E2E requires the isolated data directory from global setup');
      }
      electronApp = await _electron.launch({
        args: ['.'],
        cwd: process.cwd(),
        env: {
          ...process.env,
          BAZZAR_DATA_DIR: process.env.BAZZAR_DATA_DIR,
          SCHEDULER_ENABLED: '0',
          KITE_API_KEY: '',
          BAZZAR_UPDATE_MANIFEST_URL: '',
        },
      });
      page = await electronApp.firstWindow();
    } else {
      browser = await playwright.chromium.launch({
        headless: true,
        executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined,
      });
      page = await browser.newPage({ baseURL: 'http://127.0.0.1:5173' });
    }

    // Chromium implicitly requests a favicon; none is shipped by the Vite
    // fixture, so answer that browser-chrome request without an app 404.
    await page.route('**/favicon.ico', (route) => route.fulfill({ status: 204 }));
    page.on('console', (message) => {
      if (message.type() === 'error') {
        consoleErrors.push(`${message.text()} ${JSON.stringify(message.location())}`);
      }
    });
    page.on('pageerror', (error) => pageErrors.push(error.message));
    page.on('response', (response) => {
      if (response.status() === 401) unauthorized.push(response.url());
    });

    if (electronMode) {
      // Do not generate expected connection-refused console errors while the
      // real shell is still spawning Python. Probe the listener outside the
      // renderer, then use the bearer-aware HTTP health check below.
      await waitForSidecarListener();
    } else {
      await page.goto('/');
    }
    await terminalJourney(page);
    // Let any rejected late requests surface before asserting a clean console.
    await page.waitForTimeout(250);
    expect(pageErrors, `page errors:\n${pageErrors.join('\n')}`).toEqual([]);
    expect(consoleErrors, `console errors:\n${consoleErrors.join('\n')}`).toEqual([]);
    if (electronMode) {
      expect(unauthorized, `bearer handshake produced 401s:\n${unauthorized.join('\n')}`).toEqual(
        []
      );
    }
  } finally {
    if (electronApp) await electronApp.close();
    if (browser) await browser.close();
  }
});
