// @vitest-environment jsdom
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRoot } from 'react-dom/client';
import App from '../App.jsx';

// jsdom render tests for the P8-B code-split shell (roadmap 8.4): every
// top-level tab is a React.lazy chunk behind a themed Suspense fallback, so
// tab assertions are async (the dynamic import has to resolve first).

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

function jsonResponse(body) {
  return { ok: true, status: 200, statusText: 'OK', json: async () => body };
}

function mockFetch(handler) {
  const fetchMock = vi.fn(async (url) => handler(String(url)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function render(ui) {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(ui);
  });
  return container;
}

// Flush pending promises (fetch chains + lazy chunk imports) inside act.
// Dynamic imports need real macrotask turns (module transform is async), so
// poll until the assertion holds instead of guessing a fixed delay.
async function waitFor(assertion) {
  let lastError;
  for (let i = 0; i < 100; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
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

function buttonByText(container, text) {
  return Array.from(container.querySelectorAll('button')).find(
    (btn) => btn.textContent.trim() === text
  );
}

async function login(container) {
  const enter = buttonByText(container, 'ENTER');
  expect(enter).toBeTruthy();
  await act(async () => {
    enter.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
}

describe('App shell with lazy tabs (P8-B)', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
    mockFetch((url) => {
      if (url.includes('/api/v1/auth/kite/status'))
        return jsonResponse({ api_key_set: false, authenticated: false });
      if (url.includes('/api/v1/home/indices')) return jsonResponse([]);
      if (url.includes('/api/v1/indices'))
        return jsonResponse([{ symbol: 'NIFTY 50', name: 'NIFTY 50' }]);
      if (url.includes('/api/v1/quotes')) return jsonResponse({ symbols: {} });
      return jsonResponse({});
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('renders the Home tab through Suspense after login', async () => {
    const container = render(<App />);
    // Login gate first (eager, no chunk needed).
    expect(container.textContent).toContain('Terminal Login');
    await login(container);
    // Lazy Home chunk resolved: portfolio card + kite pill visible.
    await waitFor(() => expect(container.textContent).toContain('Manual Portfolio'));
    await waitFor(() => expect(container.textContent).toContain('Kite: not configured'));
  });

  it('switches to another lazy tab (Indices) via the topbar', async () => {
    const container = render(<App />);
    await login(container);
    await waitFor(() => expect(container.textContent).toContain('Manual Portfolio'));

    const indicesTab = buttonByText(container, 'Indices');
    expect(indicesTab).toBeTruthy();
    await act(async () => {
      indicesTab.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });

    // The lazy Indices chunk loaded and rendered the (short) table.
    await waitFor(() => expect(container.textContent).toContain('1 of 1 indices'));
    expect(container.textContent).toContain('NIFTY 50');
    // Home content is unmounted.
    expect(container.textContent).not.toContain('Manual Portfolio');
  });
});
