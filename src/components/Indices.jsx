import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { theme } from '../theme.js';
import { apiGet, chartUrl } from '../api.js';
import SearchInput from './SearchInput.jsx';
import ChartImage from './ChartImage.jsx';

const COLUMNS = [
  { key: 'symbol', label: 'Symbol', numeric: false },
  { key: 'name', label: 'Name', numeric: false },
  { key: 'open', label: 'Open', numeric: true },
  { key: 'high', label: 'High', numeric: true },
  { key: 'low', label: 'Low', numeric: true },
  { key: 'close', label: 'Close', numeric: true },
  { key: 'yearLow', label: 'Year Low', numeric: true },
  { key: 'yearHigh', label: 'Year High', numeric: true },
];

// P8-B (roadmap 8.4): the full index universe can exceed 300 rows, so the
// table is virtualized once it grows past this many visible rows. Below the
// threshold every row stays in the DOM (simpler, and cheap enough).
export const VIRTUALIZE_THRESHOLD = 30;

// Rows are fixed-height (single-line text-sm cells with py-2 padding), so a
// constant estimate is exact in practice; no measureElement needed.
const ROW_HEIGHT = 37;
const OVERSCAN = 10;

function formatNumber(value) {
  if (typeof value !== 'number') return '—';
  return value.toLocaleString('en-IN', { maximumFractionDigits: 2 });
}

// One index row. Memoized (P8-B): during scroll only the rows entering the
// window render, and re-renders of the parent (filter typing, chart panel
// state) skip rows whose inputs did not change.
const IndexRow = React.memo(function IndexRow({ row, isSelected, onSelect }) {
  const closeUp =
    typeof row.close === 'number' && typeof row.open === 'number' ? row.close >= row.open : null;
  return (
    <tr
      onClick={() => onSelect(row)}
      className={`border-b border-gray-800 cursor-pointer hover:bg-gray-800 ${isSelected ? 'bg-gray-800' : ''}`}
    >
      <td className="py-2 px-2 font-bold text-yellow-500">{row.symbol}</td>
      <td className="py-2 px-2">{row.name || '—'}</td>
      <td className="py-2 px-2 text-right">{formatNumber(row.open)}</td>
      <td className="py-2 px-2 text-right">{formatNumber(row.high)}</td>
      <td className="py-2 px-2 text-right">{formatNumber(row.low)}</td>
      <td
        className={`py-2 px-2 text-right ${closeUp === null ? '' : closeUp ? theme.profit : theme.loss}`}
      >
        {formatNumber(row.close)}
      </td>
      <td className="py-2 px-2 text-right">{formatNumber(row.yearLow)}</td>
      <td className="py-2 px-2 text-right">{formatNumber(row.yearHigh)}</td>
    </tr>
  );
});

// Indices page: searchable, sortable-style table of every index known to the
// data platform. Clicking a row shows the backend candlestick PNG (daily).
export default function Indices() {
  const [indices, setIndices] = useState([]);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState(null);
  const scrollRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    apiGet('/api/v1/indices')
      .then((data) => {
        if (!cancelled) setIndices(Array.isArray(data) ? data : []);
      })
      .catch((err) => {
        console.error('Failed to load indices', err);
        if (!cancelled) setError(err.message);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const visible = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return indices;
    return indices.filter(
      (row) =>
        (row.symbol || '').toLowerCase().includes(q) || (row.name || '').toLowerCase().includes(q)
    );
  }, [indices, filter]);

  const virtualize = visible.length >= VIRTUALIZE_THRESHOLD;

  // The hook is called unconditionally (rules of hooks); with a count of 0
  // below the threshold it renders nothing and the plain path takes over.
  // The scroll container is the table wrapper itself, bounded to 70vh only
  // when virtualized (short tables keep the natural page scroll).
  const rowVirtualizer = useVirtualizer({
    count: virtualize ? visible.length : 0,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: OVERSCAN,
  });

  const selectRow = React.useCallback((row) => setSelected(row), []);

  const virtualItems = virtualize ? rowVirtualizer.getVirtualItems() : [];
  const totalSize = virtualize ? rowVirtualizer.getTotalSize() : 0;
  const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
  const paddingBottom =
    virtualItems.length > 0 ? totalSize - virtualItems[virtualItems.length - 1].end : 0;

  const selectedSymbol = selected ? selected.symbol : null;

  return (
    <div className={theme.card}>
      <div className="flex flex-wrap items-center justify-between gap-4 mb-4">
        <h3 className={`text-xl ${theme.goldText}`}>Indices</h3>
        <div className="flex items-center gap-4">
          <SearchInput
            className="w-72"
            placeholder="Filter indices..."
            onSelect={(item) => setFilter(item.symbol)}
          />
          {filter && (
            <button
              onClick={() => setFilter('')}
              className="text-xs text-gray-400 hover:text-yellow-500 border border-gray-700 rounded px-2 py-1"
            >
              Clear: {filter}
            </button>
          )}
          <span className="text-gray-400 text-sm">
            {visible.length} of {indices.length} indices
          </span>
        </div>
      </div>

      {selected && (
        <div className="mb-6">
          <div className="flex items-center justify-between mb-2">
            <h4 className={`text-lg font-bold ${theme.goldText}`}>
              {selected.name || selected.symbol} — Daily Candlestick
            </h4>
            <button
              onClick={() => setSelected(null)}
              className="text-xs text-gray-400 hover:text-yellow-500 border border-gray-700 rounded px-2 py-1"
            >
              Close chart
            </button>
          </div>
          <ChartImage
            src={chartUrl('indices', selected.symbol)}
            alt={`${selected.name || selected.symbol} daily candlestick chart`}
          />
        </div>
      )}

      {error && (
        <p className="text-gray-500 text-sm mb-4">Index feed unavailable — awaiting data sync.</p>
      )}

      <div
        ref={scrollRef}
        className={virtualize ? 'overflow-auto max-h-[70vh]' : 'overflow-x-auto'}
      >
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-gray-700 text-gray-400">
              {COLUMNS.map((col) => (
                <th
                  key={col.key}
                  className={`py-2 px-2 ${col.numeric ? 'text-right' : ''} ${virtualize ? 'sticky top-0 bg-gray-900 z-10' : ''}`}
                >
                  {col.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {virtualize && paddingTop > 0 && (
              <tr aria-hidden="true">
                <td
                  colSpan={COLUMNS.length}
                  style={{ height: paddingTop, padding: 0, border: 0 }}
                />
              </tr>
            )}
            {(virtualize ? virtualItems.map((item) => visible[item.index]) : visible).map((row) => (
              <IndexRow
                key={row.symbol}
                row={row}
                isSelected={selectedSymbol === row.symbol}
                onSelect={selectRow}
              />
            ))}
            {virtualize && paddingBottom > 0 && (
              <tr aria-hidden="true">
                <td
                  colSpan={COLUMNS.length}
                  style={{ height: paddingBottom, padding: 0, border: 0 }}
                />
              </tr>
            )}
            {visible.length === 0 && (
              <tr>
                <td colSpan={COLUMNS.length} className="py-6 text-center text-gray-500">
                  {error ? 'awaiting data sync' : 'No indices match the current filter.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
