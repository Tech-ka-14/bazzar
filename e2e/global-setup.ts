import { spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { closeSync, mkdirSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const RUNTIME_FILE = path.join(REPO_ROOT, 'test-results', 'e2e-runtime.json');

export type RuntimeState = {
  dataDir: string;
  children: { name: string; pid: number }[];
};

const API_ORIGIN = 'http://127.0.0.1:8787';
const WEB_ORIGIN = 'http://127.0.0.1:5173';
const delay = (milliseconds: number) => new Promise((resolve) => setTimeout(resolve, milliseconds));

function pythonExecutable(): string {
  return (
    process.env.BAZZAR_PYTHON ||
    process.env.BAZZAR_E2E_PYTHON ||
    (process.platform === 'win32' ? 'python' : 'python3')
  );
}

function cleanEnvironment(dataDir: string): NodeJS.ProcessEnv {
  return {
    ...process.env,
    BAZZAR_DATA_DIR: dataDir,
    BAZZAR_API_HOST: '127.0.0.1',
    BAZZAR_API_PORT: '8787',
    BAZZAR_API_TOKEN: '',
    BAZZAR_E2E_FIXTURE: '1',
    BAZZAR_UPDATE_MANIFEST_URL: '',
    SCHEDULER_ENABLED: '0',
    // A null keyring is deterministic on headless hosts with no OS vault.
    PYTHON_KEYRING_BACKEND: 'keyring.backends.null.Keyring',
    KITE_API_KEY: '',
    KITE_API_SECRET: '',
    KITE_ACCESS_TOKEN: '',
    OPENALGO_API_KEY: '',
    BROKER_API_KEY: '',
    BROKER_API_SECRET: '',
    VITE_API_BASE: API_ORIGIN,
    VITE_API_TOKEN: '',
    NO_PROXY: '127.0.0.1,localhost',
  };
}

function startProcess(
  name: string,
  command: string,
  args: string[],
  env: NodeJS.ProcessEnv
): ChildProcess {
  const logPath = path.join(REPO_ROOT, 'test-results', `${name}.log`);
  const log = openSync(logPath, 'a');
  const child = spawn(command, args, {
    cwd: REPO_ROOT,
    env,
    detached: process.platform !== 'win32',
    stdio: ['ignore', log, log],
  });
  closeSync(log);
  child.on('error', (error) => console.error(`[e2e] ${name}: ${error.message}`));
  return child;
}

async function waitForHttp(name: string, url: string, child: ChildProcess): Promise<void> {
  const deadline = Date.now() + 60_000;
  let lastError = 'not attempted';
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(
        `${name} exited before becoming ready; see test-results/${name}.log ` +
          `(code=${child.exitCode}, signal=${child.signalCode})`
      );
    }
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(1_500) });
      if (response.ok) return;
      lastError = `HTTP ${response.status}`;
    } catch (error) {
      lastError = error instanceof Error ? error.message : String(error);
    }
    await delay(250);
  }
  throw new Error(`${name} did not become ready at ${url}: ${lastError}`);
}

export function stopProcesses(children: RuntimeState['children']): void {
  for (const { pid } of [...children].reverse()) {
    try {
      if (process.platform !== 'win32') process.kill(-pid, 'SIGTERM');
      else process.kill(pid, 'SIGTERM');
    } catch {
      // The process may already have exited after a failed setup or test.
    }
  }
}

export function readRuntime(): RuntimeState {
  return JSON.parse(readFileSync(RUNTIME_FILE, 'utf8')) as RuntimeState;
}

export default async function globalSetup(): Promise<void> {
  mkdirSync(path.join(REPO_ROOT, 'test-results'), { recursive: true });
  const dataDir = await import('node:fs/promises').then(({ mkdtemp }) =>
    mkdtemp(path.join(tmpdir(), 'bazzar-e2e-'))
  );
  const mode = process.env.BAZZAR_E2E_MODE === 'electron' ? 'electron' : 'web';
  const env = cleanEnvironment(dataDir);
  Object.assign(process.env, env);
  const state: RuntimeState = { dataDir, children: [] };

  try {
    const seeded = spawnSync(pythonExecutable(), ['-m', 'e2e.seed_fixture'], {
      cwd: REPO_ROOT,
      env,
      encoding: 'utf8',
    });
    if (seeded.status !== 0) {
      throw new Error(
        `Fixture seeding failed (code=${seeded.status}). Set BAZZAR_PYTHON to a Python ` +
          `environment with requirements.txt installed.\n${seeded.stdout}\n${seeded.stderr}`
      );
    }
    console.log(`[e2e] ${mode} fixture: ${seeded.stdout.trim()}`);

    if (mode === 'web') {
      const backend = startProcess('backend', pythonExecutable(), ['-m', 'backend.server'], env);
      if (backend.pid) state.children.push({ name: 'backend', pid: backend.pid });
      await waitForHttp('backend', `${API_ORIGIN}/api/v1/health/ready`, backend);

      const vite = startProcess(
        'vite',
        process.execPath,
        ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5173', '--strictPort'],
        env
      );
      if (vite.pid) state.children.push({ name: 'vite', pid: vite.pid });
      await waitForHttp('vite', WEB_ORIGIN, vite);
    }
    writeFileSync(RUNTIME_FILE, JSON.stringify(state), 'utf8');
  } catch (error) {
    stopProcesses(state.children);
    rmSync(dataDir, { recursive: true, force: true });
    throw error;
  }
}
