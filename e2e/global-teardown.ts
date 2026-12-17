import { rmSync } from 'node:fs';

import { readRuntime, RUNTIME_FILE, stopProcesses } from './global-setup';

export default async function globalTeardown(): Promise<void> {
  try {
    const state = readRuntime();
    stopProcesses(state.children);
    // Give uvicorn a moment to close DuckDB and flush its shutdown handlers.
    await new Promise((resolve) => setTimeout(resolve, 500));
    rmSync(state.dataDir, { recursive: true, force: true });
    rmSync(RUNTIME_FILE, { force: true });
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
  }
}
