// Creates and integrity-checks a consistent SQLite copy while the app stays online.
// The PC-side PVC exporter temporarily copies this helper into compatible Node pods.

import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const [sourcePath, destinationPath] = process.argv.slice(2);

if (!sourcePath || !destinationPath) {
	throw new Error(
		'Usage: node sqlite-online-backup.mjs <source.sqlite> <destination.sqlite>'
	);
}

const require = createRequire('/app/package.json');
const Database = require('better-sqlite3');

fs.mkdirSync(path.dirname(destinationPath), { recursive: true });
fs.rmSync(destinationPath, { force: true });

const source = new Database(sourcePath, {
	readonly: true,
	fileMustExist: true
});

try {
	await source.backup(destinationPath);
} finally {
	source.close();
}

const backup = new Database(destinationPath, {
	readonly: true,
	fileMustExist: true
});

let integrity;
try {
	integrity = backup.pragma('integrity_check', { simple: true });
} finally {
	backup.close();
}

// Opening a WAL-mode copy can create empty sidecars even for a read-only check.
fs.rmSync(`${destinationPath}-wal`, { force: true });
fs.rmSync(`${destinationPath}-shm`, { force: true });

if (integrity !== 'ok') {
	fs.rmSync(destinationPath, { force: true });
	throw new Error(`SQLite integrity check failed: ${integrity}`);
}

console.log(`SQLite backup verified: ${destinationPath}`);
