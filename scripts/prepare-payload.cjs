// Stage the runtime repository payload into build/repository/ for
// electron-builder's extraResources mapping to resources/repository/.
//
// Keep this allowlist deliberately narrow: the installed payload is the Python
// runtime source (backend/ + quant/), the Electron/update manifests, the built
// renderer, and dependency/configuration templates. Tests, documentation,
// credentials, local databases, logs, caches, and legacy prototypes never ship.
// backend/data/nse_calendar.csv is the one data-file exception: it is a seeded
// runtime reference table, not user data.
//
// Python itself is NOT bundled. electron/main.cjs starts the system interpreter
// selected by BAZZAR_PYTHON (or python/python3) with `python -m backend.server`.
const fs = require('fs');
const path = require('path');

const projectDir = path.resolve(__dirname, '..');
const payloadDir = path.join(projectDir, 'build', 'repository');

const SOURCE_DIRECTORIES = ['backend', 'dist', 'electron', 'quant'];
const SOURCE_FILES = ['.env.example', 'pyproject.toml', 'requirements-dev.txt', 'requirements.txt'];
const REQUIRED_FILES = [
  'backend/data/nse_calendar.csv',
  'backend/db.py',
  'backend/db_config.json',
  'backend/migrations/0001_init.sql',
  'backend/server.py',
  'dist/index.html',
  'electron/main.cjs',
  'electron/preload.cjs',
  'electron/update-manifest.json',
  'quant/__init__.py',
  'quant/api.py',
  ...SOURCE_FILES,
];
const EXCLUDED_DIRECTORIES = new Set([
  '__pycache__',
  '__tests__',
  '.git',
  '.github',
  '.mypy_cache',
  '.pytest_cache',
  '.ruff_cache',
  'backups',
  'build',
  'cache',
  'chart_cache',
  'coverage',
  'data',
  'dist',
  'docs',
  'e2e',
  'logs',
  'node_modules',
  'release',
  'test-results',
  'tests',
]);
const SOURCE_SUFFIXES = {
  backend: new Set(['.csv', '.json', '.py', '.sql']),
  electron: new Set(['.cjs', '.json']),
  quant: new Set(['.md', '.py']),
};

function toPosix(value) {
  return value.split(path.sep).join('/');
}

function shouldIncludeFile(relativePath) {
  const topLevel = relativePath.split('/')[0];
  if (topLevel === 'dist') return true;
  if (relativePath.startsWith('backend/data/')) {
    return relativePath === 'backend/data/nse_calendar.csv';
  }
  return SOURCE_SUFFIXES[topLevel]?.has(path.extname(relativePath)) || false;
}

function walk(directory, relativeDirectory, files) {
  const entries = fs.readdirSync(directory, { withFileTypes: true }).sort((a, b) => {
    return a.name < b.name ? -1 : a.name > b.name ? 1 : 0;
  });
  for (const entry of entries) {
    const relativePath = toPosix(path.join(relativeDirectory, entry.name));
    if (entry.isSymbolicLink()) {
      throw new Error(`Refusing to package symbolic link: ${relativePath}`);
    }
    if (entry.isDirectory()) {
      // Preserve only the seeded calendar under backend/data; all other data/
      // directories are user/runtime state and must stay out of the installer.
      if (EXCLUDED_DIRECTORIES.has(entry.name) && relativePath !== 'backend/data') continue;
      walk(path.join(directory, entry.name), relativePath, files);
    } else if (entry.isFile() && shouldIncludeFile(relativePath)) {
      files.push(relativePath);
    }
  }
}

function collectPayloadFiles(root = projectDir) {
  const files = [...SOURCE_FILES];
  for (const name of SOURCE_FILES) {
    if (!fs.statSync(path.join(root, name), { throwIfNoEntry: false })?.isFile()) {
      throw new Error(`Required payload source is missing: ${name}`);
    }
  }
  for (const directory of SOURCE_DIRECTORIES) {
    const source = path.join(root, directory);
    if (!fs.statSync(source, { throwIfNoEntry: false })?.isDirectory()) {
      throw new Error(`Required payload source directory is missing: ${directory}/`);
    }
    walk(source, directory, files);
  }
  files.sort();
  for (const name of REQUIRED_FILES) {
    if (!files.includes(name)) throw new Error(`Required payload source is missing: ${name}`);
  }
  return files;
}

function stagePayload() {
  const files = collectPayloadFiles();
  fs.rmSync(payloadDir, { recursive: true, force: true });
  fs.mkdirSync(payloadDir, { recursive: true });
  for (const relativePath of files) {
    const destination = path.join(payloadDir, relativePath);
    fs.mkdirSync(path.dirname(destination), { recursive: true });
    fs.copyFileSync(path.join(projectDir, relativePath), destination);
  }
  console.log(
    `Repository payload staged at ${path.relative(projectDir, payloadDir)} (${files.length} files)`
  );
}

if (require.main === module) stagePayload();

module.exports = { collectPayloadFiles, payloadDir, projectDir, stagePayload };
