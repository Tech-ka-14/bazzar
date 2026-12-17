// @vitest-environment jsdom
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRoot } from 'react-dom/client';
import System from '../components/System.jsx';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const STATUS = {
  db_size_bytes: 1024,
  db_path_redacted: 'bazzar.duckdb',
  jobs: [
    {
      id: 'backup',
      name: 'DuckDB parquet backup',
      next_run: '2026-10-12T19:30:00+05:30',
      last_run: {
        status: 'success',
        started_at: '2026-10-11T14:00:00Z',
        finished_at: '2026-10-11T14:00:02Z',
        detail: 'backup created',
      },
    },
  ],
  data_freshness: [{ table: 'daily_ohlcv', latest_date: '2026-10-09', rows: 42 }],
  provider: {
    name: 'openalgo',
    kite: { configured: false, api_key_set: false, authenticated: false },
  },
  scheduler_enabled: false,
  asOf: '2026-10-12T12:00:00Z',
};

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? 'OK' : 'Error',
    json: async () => body,
  };
}

function render() {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(<System />));
  return { container, root };
}

async function waitFor(assertion) {
  let lastError;
  for (let i = 0; i < 100; i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    try {
      assertion();
      return;
    } catch (err) {
      lastError = err;
    }
  }
  throw lastError;
}

function button(container, text) {
  return Array.from(container.querySelectorAll('button')).find(
    (item) => item.textContent.trim() === text
  );
}

describe('System observability tab (P11-A)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse(STATUS))
    );
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL: vi.fn(() => 'blob:diagnostics'),
      revokeObjectURL: vi.fn(),
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('renders status cards, jobs, freshness and an idle export action', async () => {
    const { container } = render();
    expect(container.textContent).toContain('Loading system status');
    await waitFor(() => expect(container.textContent).toContain('DuckDB parquet backup'));
    expect(container.textContent).toContain('1.0 KB');
    expect(container.textContent).toContain('openalgo');
    expect(container.textContent).toContain('Kite: not configured');
    expect(container.textContent).toContain('Disabled');
    expect(container.textContent).toContain('success');
    expect(container.textContent).toContain('daily_ohlcv');
    expect(container.textContent).toContain('2026-10-09');
    expect(container.textContent).toContain('42');
    expect(button(container, 'Export diagnostics').disabled).toBe(false);
  });

  it('exports an authenticated blob and restores the idle button', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    fetch.mockImplementation(async (url) => {
      if (String(url).includes('/diagnostics')) {
        return {
          ok: true,
          status: 200,
          headers: {
            get: () => 'attachment; filename="bazzar-diagnostics-20261012T120000Z.zip"',
          },
          blob: async () => new Blob(['zip'], { type: 'application/zip' }),
        };
      }
      return jsonResponse(STATUS);
    });
    const { container } = render();
    await waitFor(() => expect(button(container, 'Export diagnostics')).toBeTruthy());
    await act(async () => {
      button(container, 'Export diagnostics').dispatchEvent(
        new MouseEvent('click', { bubbles: true })
      );
    });
    await waitFor(() => expect(container.textContent).toContain('Diagnostics export ready.'));
    expect(
      fetch.mock.calls.some(([url]) => String(url).endsWith('/api/v1/system/diagnostics'))
    ).toBe(true);
    expect(URL.createObjectURL).toHaveBeenCalledOnce();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:diagnostics');
    expect(click).toHaveBeenCalledOnce();
    expect(button(container, 'Export diagnostics').disabled).toBe(false);
  });

  it('shows a truthful empty freshness state', async () => {
    fetch.mockResolvedValue(jsonResponse({ ...STATUS, jobs: [], data_freshness: [] }));
    const { container } = render();
    await waitFor(() => expect(container.textContent).toContain('No synced data yet.'));
    expect(container.textContent).toContain('No scheduled jobs registered.');
  });

  it('renders API errors with a retry action instead of fabricated cards', async () => {
    fetch.mockResolvedValue(jsonResponse({ error: { message: 'offline' } }, 503));
    const { container } = render();
    await waitFor(() => expect(container.textContent).toContain('System status unavailable'));
    expect(container.textContent).toContain('503');
    expect(button(container, 'Retry')).toBeTruthy();
    expect(container.textContent).not.toContain('Data freshness');
  });
});
