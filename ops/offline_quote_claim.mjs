// A private local SQLite fixture, never a runtime binding or a production key/permit store.
import { closeSync, lstatSync, openSync } from 'node:fs';
import { dirname, isAbsolute } from 'node:path';
import { pathToFileURL } from 'node:url';
import { DatabaseSync } from 'node:sqlite';

const appId = 0x45474d51; // EGMQ
const schema = 'CREATE TABLE quote_permit (slot INTEGER PRIMARY KEY CHECK (slot = 1), spent INTEGER NOT NULL CHECK (spent IN (0, 1))) STRICT';
const fileLimit = 64 * 1024;

function check(ok) {
    if (!ok) throw new Error('Offline claim store unavailable.');
}

function safeDirectory(path) {
    check(isAbsolute(path));
    const dir = lstatSync(dirname(path));
    check(dir.isDirectory() && dir.uid === process.getuid() && (dir.mode & 0o077) === 0);
}

function localFixture(path, task, minimumBytes = 1) {
    safeDirectory(path);
    const file = lstatSync(path);
    check(file.isFile() && file.uid === process.getuid() && (file.mode & 0o077) === 0 &&
        file.nlink === 1 && file.size >= minimumBytes && file.size <= fileLimit);
    const uri = pathToFileURL(path);
    uri.searchParams.set('mode', 'rw'); // Never recreate a missing database.
    const db = new DatabaseSync(uri, { timeout: 100 });
    try {
        db.exec('PRAGMA trusted_schema = OFF; PRAGMA synchronous = FULL;');
        check(db.prepare('PRAGMA synchronous').get().synchronous === 2 &&
            db.prepare('PRAGMA journal_mode').get().journal_mode === 'delete');
        db.exec('BEGIN IMMEDIATE');
        return task(db);
    } finally {
        try { if (db.isTransaction) db.exec('ROLLBACK'); }
        finally { db.close(); }
    }
}

// Only the trusted test setup calls this once in a fresh private directory. Never called on a relay error.
export function initializeOfflineClaimFixture(path) {
    safeDirectory(path);
    closeSync(openSync(path, 'wx', 0o600));
    localFixture(path, db => {
        db.exec(`PRAGMA application_id = ${appId}; PRAGMA user_version = 1;
            ${schema}; INSERT INTO quote_permit (slot, spent) VALUES (1, 0); COMMIT`);
    }, 0);
}

// Consume this fixture's fixed operation before signing/dispatch. A completed COMMIT is never undone here.
export function claimOfflineQuoteFixture(path) {
    return localFixture(path, db => {
        check(db.prepare('PRAGMA application_id').get().application_id === appId &&
            db.prepare('PRAGMA user_version').get().user_version === 1 &&
            db.prepare('PRAGMA integrity_check(1)').get().integrity_check === 'ok');
        const definitions = db.prepare('SELECT type, name, sql FROM sqlite_schema LIMIT 2').all();
        check(definitions.length === 1 && definitions[0].type === 'table' &&
            definitions[0].name === 'quote_permit' && definitions[0].sql === schema);
        const states = db.prepare('SELECT slot, spent FROM quote_permit LIMIT 2').all();
        check(states.length === 1 && states[0].slot === 1 && (states[0].spent === 0 || states[0].spent === 1));
        if (states[0].spent === 1) return false;
        check(db.prepare('UPDATE quote_permit SET spent = 1 WHERE slot = 1 AND spent = 0').run().changes === 1);
        db.exec('COMMIT');
        return true;
    });
}
