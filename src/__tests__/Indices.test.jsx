// @vitest-environment jsdom
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRoot } from 'react-dom/client';
import Indices, { VIRTUALIZE_THRESHOLD } from '../components/Indices.jsx';

// jsdom render tests for the virtualized Indices table (P8-B, roadmap 8.4).
// react-virtual measures the scroll container through clientWidth/
// clientHeight (jsdom has no layout engine, so sizes are mocked) and listens
// for scroll events on the container. Only the visible window (+overscan) of
// rows is expected in the DOM — that is the point of virtualization.

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const VIEWPORT_HEIGHT = 600;
const ROW_HEIGHT = 37; // matches estimateSize in Indices.jsx

function makeRows(n) {
  return Array.from({ length: n }, (_, i) => ({
    symbol: `IDX-${String(i).padStart(4, '0')}`,
    name: `Index ${i}`,
    open: 100 + i,
    high: 110 + i,
    low: 90 + i,
    close: 105 + i,
    yearLow: 50,
    yearHigh: 200,
  }));
}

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

async function flush() {
  await act(async () => {});
}

// Data rows are the <tr> elements without the aria-hidden spacer marker.
function dataRows(container) {
  return Array.from(container.querySelectorAll('tbody tr')).filter(
    (tr) => tr.getAttribute('aria-hidden') !== 'true'
  );
}

describe('Indices virtualized table (P8-B)', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
    // react-virtual reads the scroll container size via clientWidth/
    // clientHeight, which are always 0 in jsdom — mock them.
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
      configurable: true,
      get: () => 800,
    });
    Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
      configurable: true,
      get: () => VIEWPORT_HEIGHT,
    });
  });

  afterEach(() => {
    delete HTMLElement.prototype.clientWidth;
    delete HTMLElement.prototype.clientHeight;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('renders all rows below the virtualization threshold (no spacers)', async () => {
    const rows = makeRows(VIRTUALIZE_THRESHOLD - 1);
    mockFetch((url) => {
      if (url.includes('/api/v1/indices')) return jsonResponse(rows);
      throw new Error(`unexpected fetch: ${url}`);
    });
    const container = render(<Indices />);
    await flush();

    expect(container.textContent).toContain(`${rows.length} of ${rows.length} indices`);
    expect(dataRows(container)).toHaveLength(rows.length);
    expect(container.textContent).toContain('IDX-0000');
    expect(container.textContent).toContain(`IDX-${String(rows.length - 1).padStart(4, '0')}`);
    // No spacer rows in the non-virtualized path.
    expect(container.querySelectorAll('tbody tr[aria-hidden="true"]')).toHaveLength(0);
    // No bounded scroll container below the threshold.
    expect(container.querySelector('.overflow-auto.max-h-\\[70vh\\]')).toBeNull();
  });

  it('virtualizes at/above the threshold: only a window of rows is in the DOM', async () => {
    const rows = makeRows(300);
    mockFetch((url) => {
      if (url.includes('/api/v1/indices')) return jsonResponse(rows);
      throw new Error(`unexpected fetch: ${url}`);
    });
    const container = render(<Indices />);
    await flush();
    await flush();

    const rendered = dataRows(container);
    // 600px viewport / 37px rows + overscan => far fewer than 300 rows.
    expect(rendered.length).toBeGreaterThan(0);
    expect(rendered.length).toBeLessThan(60);
    // Window starts at the top.
    expect(rendered[0].textContent).toContain('IDX-0000');
    // The far end of the list is NOT rendered.
    expect(container.textContent).not.toContain('IDX-0299');
    // Spacer rows stand in for the off-screen space.
    expect(container.querySelectorAll('tbody tr[aria-hidden="true"]').length).toBeGreaterThan(0);
    // The count line still reports the full universe.
    expect(container.textContent).toContain('300 of 300 indices');
  });

  it('scroll updates the visible window', async () => {
    const rows = makeRows(300);
    mockFetch((url) => {
      if (url.includes('/api/v1/indices')) return jsonResponse(rows);
      throw new Error(`unexpected fetch: ${url}`);
    });
    const container = render(<Indices />);
    await flush();
    await flush();

    const scrollEl = container.querySelector('.overflow-auto');
    expect(scrollEl).not.toBeNull();

    await act(async () => {
      scrollEl.scrollTop = ROW_HEIGHT * 150;
      scrollEl.dispatchEvent(new Event('scroll'));
    });
    await flush();

    const rendered = dataRows(container);
    expect(rendered.length).toBeGreaterThan(0);
    expect(rendered.length).toBeLessThan(60);
    // The window moved: first rows are gone, rows around index 150 appear.
    expect(container.textContent).not.toContain('IDX-0000');
    expect(container.textContent).toContain('IDX-0150');
    expect(container.textContent).not.toContain('IDX-0299');
  });
});
