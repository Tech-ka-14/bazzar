// Verify the staged installer payload after prepare-payload.cjs (and again on
// CI/release runners if desired). This checks both the exact allowlisted file
// set and byte-for-byte copy integrity, so stale/extra files cannot slip into
// resources/repository after an earlier build.
const fs = require('fs');
const path = require('path');
const { collectPayloadFiles, payloadDir, projectDir } = require('./prepare-payload.cjs');

function toPosix(value) {
  return value.split(path.sep).join('/');
}

function stagedFiles(directory, relativeDirectory = '', files = []) {
  const entries = fs.readdirSync(directory, { withFileTypes: true }).sort((a, b) => {
    return a.name < b.name ? -1 : a.name > b.name ? 1 : 0;
  });
  for (const entry of entries) {
    const relativePath = toPosix(path.join(relativeDirectory, entry.name));
    if (entry.isSymbolicLink())
      throw new Error(`Payload contains a symbolic link: ${relativePath}`);
    if (entry.isDirectory()) {
      stagedFiles(path.join(directory, entry.name), relativePath, files);
    } else if (entry.isFile()) {
      files.push(relativePath);
    }
  }
  return files;
}

function verifyPayload() {
  if (!fs.statSync(payloadDir, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error('Payload is not staged. Run `npm run build && npm run prepare:payload`.');
  }
  const expected = collectPayloadFiles();
  const actual = stagedFiles(payloadDir).sort();
  const expectedSet = new Set(expected);
  const actualSet = new Set(actual);
  const missing = expected.filter((name) => !actualSet.has(name));
  const unexpected = actual.filter((name) => !expectedSet.has(name));
  if (missing.length || unexpected.length) {
    throw new Error(
      `Payload file-set mismatch. Missing: ${missing.join(', ') || 'none'}; ` +
        `unexpected: ${unexpected.join(', ') || 'none'}. Re-run npm run prepare:payload.`
    );
  }
  for (const relativePath of expected) {
    const source = fs.readFileSync(path.join(projectDir, relativePath));
    const staged = fs.readFileSync(path.join(payloadDir, relativePath));
    if (!source.equals(staged)) throw new Error(`Payload content differs: ${relativePath}`);
  }

  const migrations = actual.filter(
    (name) => name.startsWith('backend/migrations/') && name.endsWith('.sql')
  ).length;
  const quantModules = actual.filter(
    (name) => name.startsWith('quant/') && name.endsWith('.py')
  ).length;
  console.log(
    `Payload verified: ${actual.length} files, ${quantModules} quant Python modules, ` +
      `${migrations} migrations; required dist/backend/electron/runtime files present; ` +
      'no extra files or content differences.'
  );
}

if (require.main === module) {
  try {
    verifyPayload();
  } catch (error) {
    console.error(error instanceof Error ? error.message : error);
    process.exitCode = 1;
  }
}

module.exports = { verifyPayload };
