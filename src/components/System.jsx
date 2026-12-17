import React, { useCallback, useEffect, useState } from 'react';
import { apiGet, fetchDiagnosticsObjectUrl } from '../api.js';
import { theme } from '../theme.js';

const DAY_MS = 24 * 60 * 60 * 1000;

function formatBytes(value) {
  if (typeof value !== 'number' || value < 0) return '—';
  if (value < 1024) return `${value} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let size = value / 1024;
  let unit = units[0];
  for (let i = 1; i < units.length && size >= 1024; i += 1) {
    size /= 1024;
    unit = units[i];
  }
  return `${size.toFixed(1)} ${unit}`;
}

function formatTime(value) {
  if (!value) return 'Not scheduled';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString();
}

// Daily market/benchmark data older than a week is visibly stale. Monthly
// macro periods use a 45-day cadence; unfamiliar period formats remain neutral
// rather than receiving a fabricated freshness assessment.
function isStale(row) {
  const value = row.latest_date || row.latest_period;
  if (!value) return false;
  let parsed;
  if (row.latest_date) {
    parsed = new Date(`${row.latest_date}T00:00:00Z`);
    return !Number.isNaN(parsed.getTime()) && Date.now() - parsed.getTime() > 7 * DAY_MS;
  }
  const match = String(value).match(/^(\d{4})-(\d{2})$/);
  if (!match) return false;
  parsed = new Date(Date.UTC(Number(match[1]), Number(match[2]), 0));
  return Date.now() - parsed.getTime() > 45 * DAY_MS;
}

function RunBadge({ status }) {
  const color =
    status === 'success'
      ? 'border-green-700 text-green-400'
      : status === 'failed'
        ? 'border-red-700 text-red-400'
        : status === 'partial' || status === 'missed-catchup'
          ? 'border-amber-700 text-amber-400'
          : 'border-gray-700 text-gray-400';
  return <span className={`px-2 py-1 rounded border text-xs ${color}`}>{status}</span>;
}

export default function System() {
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);
  const [exportMessage, setExportMessage] = useState('');

  const load = useCallback(() => {
    setLoading(true);
    setError('');
    apiGet('/api/v1/system/status')
      .then((data) => setStatus(data))
      .catch((err) => setError(err.message || 'System status unavailable.'))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const exportDiagnostics = useCallback(async () => {
    setExporting(true);
    setExportMessage('');
    let objectUrl;
    try {
      const downloaded = await fetchDiagnosticsObjectUrl();
      objectUrl = downloaded.url;
      const anchor = document.createElement('a');
      anchor.href = objectUrl;
      anchor.download = downloaded.filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setExportMessage('Diagnostics export ready.');
    } catch (err) {
      setExportMessage(err.message || 'Diagnostics export failed.');
    } finally {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      setExporting(false);
    }
  }, []);

  if (loading) {
    return (
      <div className={`${theme.card} h-48 flex items-center justify-center`}>
        <span className={`${theme.goldText} animate-pulse`}>Loading system status…</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className={theme.card} role="alert">
        <h2 className={`text-xl ${theme.goldText}`}>System status unavailable</h2>
        <p className="text-gray-400 my-4">{error}</p>
        <button onClick={load} className={`px-4 py-2 rounded ${theme.goldBg}`}>
          Retry
        </button>
      </div>
    );
  }

  const data = status || {};
  const kite = (data.provider && data.provider.kite) || {};
  const jobs = Array.isArray(data.jobs) ? data.jobs : [];
  const freshness = Array.isArray(data.data_freshness) ? data.data_freshness : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className={`text-2xl font-semibold ${theme.goldText}`}>System</h2>
          <p className="text-gray-500 text-sm">Local status as of {formatTime(data.asOf)}</p>
        </div>
        <div className="flex items-center gap-3">
          {exportMessage && <span className="text-sm text-gray-400">{exportMessage}</span>}
          <button
            onClick={exportDiagnostics}
            disabled={exporting}
            className={`px-4 py-2 rounded disabled:opacity-50 ${theme.goldBg}`}
          >
            {exporting ? 'Exporting…' : 'Export diagnostics'}
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <section className={theme.card}>
          <h3 className="text-gray-400 text-sm">DuckDB database</h3>
          <p className="text-2xl mt-2">{formatBytes(data.db_size_bytes)}</p>
          <p className="text-gray-500 text-sm mt-1">{data.db_path_redacted || 'bazzar.duckdb'}</p>
        </section>
        <section className={theme.card}>
          <h3 className="text-gray-400 text-sm">Market data provider</h3>
          <p className="text-2xl mt-2 capitalize">{data.provider?.name || '—'}</p>
          <p className={`text-sm mt-1 ${kite.authenticated ? 'text-green-400' : 'text-gray-500'}`}>
            Kite:{' '}
            {kite.authenticated
              ? `connected${kite.user ? ` as ${kite.user}` : ''}`
              : kite.api_key_set
                ? 'not connected'
                : 'not configured'}
          </p>
        </section>
        <section className={theme.card}>
          <h3 className="text-gray-400 text-sm">Scheduler</h3>
          <p
            className={`text-2xl mt-2 ${data.scheduler_enabled ? 'text-green-400' : 'text-gray-400'}`}
          >
            {data.scheduler_enabled ? 'Enabled' : 'Disabled'}
          </p>
          <p className="text-gray-500 text-sm mt-1">{jobs.length} registered jobs</p>
        </section>
      </div>

      <section className={theme.card}>
        <h3 className={`text-xl mb-4 ${theme.goldText}`}>Scheduled jobs</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead>
              <tr className="border-b border-gray-700 text-gray-400">
                <th className="py-2">Job</th>
                <th>Next run</th>
                <th>Last run</th>
                <th>Finished</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((job) => (
                <tr key={job.id} className="border-b border-gray-800">
                  <td className="py-3">
                    <span className="block">{job.name}</span>
                    <span className="text-gray-500 text-xs">{job.id}</span>
                  </td>
                  <td>{formatTime(job.next_run)}</td>
                  <td>
                    {job.last_run ? (
                      <RunBadge status={job.last_run.status} />
                    ) : (
                      <span className="text-gray-500">Never run</span>
                    )}
                  </td>
                  <td>{job.last_run ? formatTime(job.last_run.finished_at) : '—'}</td>
                </tr>
              ))}
              {jobs.length === 0 && (
                <tr>
                  <td colSpan="4" className="py-4 text-center text-gray-500">
                    No scheduled jobs registered.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className={theme.card}>
        <h3 className={`text-xl mb-4 ${theme.goldText}`}>Data freshness</h3>
        <table className="w-full text-left">
          <thead>
            <tr className="border-b border-gray-700 text-gray-400">
              <th className="py-2">Table</th>
              <th>Latest date / period</th>
              <th>Rows</th>
            </tr>
          </thead>
          <tbody>
            {freshness.map((row) => (
              <tr
                key={row.table}
                className={`border-b border-gray-800 ${isStale(row) ? 'text-amber-400' : ''}`}
              >
                <td className="py-3 font-mono text-sm">{row.table}</td>
                <td>{row.latest_date || row.latest_period || '—'}</td>
                <td>{typeof row.rows === 'number' ? row.rows.toLocaleString() : '—'}</td>
              </tr>
            ))}
            {freshness.length === 0 && (
              <tr>
                <td colSpan="3" className="py-4 text-center text-gray-500">
                  No synced data yet. Freshness will appear after the first data sync.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}
