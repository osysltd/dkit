// Compatibility entry point. Keep the diff and its integrity checks in one place.
const { spawnSync } = require('node:child_process');
const path = require('node:path');

if (process.argv.length !== 3 || !process.argv[2]) {
    console.error('Usage: node patch.js <gen4m folder>');
    process.exit(2);
}
const result = spawnSync('bash', [
    path.join(__dirname, '03-patch.sh'), path.resolve(process.argv[2])
], { stdio: 'inherit' });
if (result.error) console.error(result.error.message);
process.exitCode = result.status ?? 1;
