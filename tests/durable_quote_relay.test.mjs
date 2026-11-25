// These tests fork independent Node processes against one private fixture database.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { claimOfflineQuoteFixture, initializeOfflineClaimFixture } from '../ops/offline_quote_claim.mjs';
import { createOfflineRelayFixture } from '../ops/rehearse_protected_quote_relay.mjs';

const worker = fileURLToPath(new URL('./support/durable_quote_relay_worker.mjs', import.meta.url));
const permit = 'egm-fixture-quote-v1 2bf87e803b745248c07731ce07a7e040b6a56de0b6514512e904c77bfdb0efe5';

const activeChildren = new WeakMap();

function workspace(t) {
    const path = mkdtempSync(join(tmpdir(), 'egm-relay-claim-'));
    chmodSync(path, 0o700);
    const children = [];
    activeChildren.set(t, children);
    t.after(async () => {
        children.forEach(x => x.kill());
        await Promise.allSettled(children.map(x => x.done));
        rmSync(path, { recursive: true, force: true });
    });
    return path;
}

function launch(t, path, mode = 'run') {
    const child = spawn(process.execPath, [worker, path, mode], { stdio: ['pipe', 'pipe', 'pipe'] });
    const events = [];
    const waiting = new Map();
    let stderr = '';
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', bytes => { stderr += bytes; });
    const lines = createInterface({ input: child.stdout });
    lines.on('line', line => {
        const datum = JSON.parse(line);
        events.push(datum);
        if (waiting.has(datum.event)) waiting.get(datum.event)(datum);
    });
    const done = new Promise((resolve, reject) => {
        child.on('error', reject);
        child.on('close', (code, signal) => resolve({ code, signal, events, stderr }));
    });
    function phase(event) {
        return new Promise((resolve, reject) => {
            const old = events.find(item => item.event === event);
            if (old) { resolve(old); return; }
            waiting.set(event, resolve);
            done.then(() => reject(new Error(`Child exited without ${event}`)), reject);
        });
    }
    const handle = { pid: child.pid, phase, done, trigger: (input = permit) => child.stdin.end(input),
        kill: () => child.kill('SIGKILL') };
    activeChildren.get(t).push(handle);
    return handle;
}

function eventNames(events) { return events.map(x => x.event); }

function normal(completed, reason, expectedPhases) {
    const { code, signal, events, stderr } = completed;
    assert.deepEqual([code, signal, stderr], [0, null, '']);
    assert.deepEqual(eventNames(events), ['ready', ...expectedPhases, 'result']);
    const audit = events.at(-1).audit;
    const quote = reason === 'diagnosticsOnly' ? { symbol: 'BTC-USD', bid: '101.01', ask: '101.04' } : null;
    assert.deepEqual(audit, {
        schemaVersion: 1, kind: 'offlineProtectedQuoteRelayFixture', symbol: 'BTC-USD',
        outcome: quote ? 'syntheticQuoteShapeObserved' : 'closed', reason, quote,
        isLive: false, readinessVerified: false, replayEligible: false, orderable: false
    });
    return audit;
}

function state(path) {
    const db = new DatabaseSync(path, { readOnly: true });
    try { return db.prepare('SELECT spent FROM quote_permit WHERE slot=1').get().spent; }
    finally { db.close(); }
}

async function run(t, db, reason, phases, input) {
    const child = launch(t, db);
    await child.phase('ready');
    child.trigger(input);
    return normal(await child.done, reason, phases);
}

test('separate relays race for one committed claim, one signature and one mock dispatch', async t => {
    const db = join(workspace(t), 'one fixture.sqlite');
    initializeOfflineClaimFixture(db);
    assert.equal(state(db), 0);
    for (const bad of [permit + ' POST', '\ufeff' + permit, Buffer.from([0xff, 0xff])]) {
        await run(t, db, 'permitDenied', [], bad);
    }
    assert.equal(state(db), 0);
    const runners = Array.from({ length: 6 }, () => launch(t, db));
    assert.equal(new Set(runners.map(x => x.pid)).size, runners.length);
    await Promise.all(runners.map(x => x.phase('ready')));
    runners.forEach(x => x.trigger());
    const completed = await Promise.all(runners.map(x => x.done));
    const winners = completed.filter(x => x.events.some(e => e.event === 'claimCommitted'));
    assert.equal(winners.length, 1, 'Exactly one committed claim expected');
    normal(winners[0], 'diagnosticsOnly', ['claimStarted', 'claimCommitted', 'signStarted', 'mockDispatch']);
    for (const loser of completed.filter(x => x !== winners[0])) {
        const reason = loser.events.at(-1)?.audit?.reason;
        assert.ok(reason === 'permitDenied' || reason === 'claimUnavailable', 'Loser must not sign while pending or spent');
        normal(loser, reason, ['claimStarted']);
    }
    assert.equal(state(db), 1);
    const spentBytes = readFileSync(db);
    assert.throws(() => initializeOfflineClaimFixture(db), { code: 'EEXIST' });
    assert.deepEqual(readFileSync(db), spentBytes, 'Fixture initialization clobbered the spent state');
    await run(t, db, 'permitDenied', ['claimStarted']);
});

test('real kill after commit, before signing, loses the attempt even after restart', async t => {
    const db = join(workspace(t), 'crash.sqlite');
    initializeOfflineClaimFixture(db);
    const winner = launch(t, db, 'holdAfterCommit');
    await winner.phase('ready');
    winner.trigger();
    await winner.phase('claimCommitted');
    try {
        assert.equal(state(db), 1, 'Claim not visible from independent connection');
        await run(t, db, 'permitDenied', ['claimStarted']);
    } finally {
        assert.equal(winner.kill(), true);
    }
    const crashed = await winner.done;
    assert.deepEqual([crashed.code, crashed.signal, crashed.stderr], [null, 'SIGKILL', '']);
    assert.deepEqual(eventNames(crashed.events), ['ready', 'claimStarted', 'claimCommitted']);
    assert.equal(state(db), 1);
    await run(t, db, 'permitDenied', ['claimStarted']);
});

test('missing, corrupt, wrong-version or linked storage fails closed without replacement', async t => {
    const base = workspace(t);
    const missing = join(base, 'missing.sqlite');
    await run(t, missing, 'claimUnavailable', ['claimStarted']);
    assert.equal(existsSync(missing), false);
    const corrupt = join(base, 'corrupt.sqlite');
    const content = Buffer.from('not a usable fixture store');
    writeFileSync(corrupt, content, { mode: 0o600, flag: 'wx' });
    await run(t, corrupt, 'claimUnavailable', ['claimStarted']);
    assert.deepEqual(readFileSync(corrupt), content);

    const foreign = join(base, 'foreign.sqlite');
    initializeOfflineClaimFixture(foreign);
    const altered = new DatabaseSync(foreign);
    try { altered.exec('PRAGMA user_version = 2'); }
    finally { altered.close(); }
    const bytes = readFileSync(foreign);
    await run(t, foreign, 'claimUnavailable', ['claimStarted']);
    assert.deepEqual(readFileSync(foreign), bytes);

    const extraSchema = join(base, 'trig.sqlite');
    initializeOfflineClaimFixture(extraSchema);
    const unexpected = new DatabaseSync(extraSchema);
    try { unexpected.exec('CREATE TRIGGER extra AFTER UPDATE ON quote_permit BEGIN SELECT 1; END'); }
    finally { unexpected.close(); }
    const before = readFileSync(extraSchema);
    await run(t, extraSchema, 'claimUnavailable', ['claimStarted']);
    assert.deepEqual(readFileSync(extraSchema), before);

    const incomplete = join(base, 'incomplete.sqlite');
    writeFileSync(incomplete, Buffer.alloc(0), { mode: 0o600, flag: 'wx' });
    await run(t, incomplete, 'claimUnavailable', ['claimStarted']);
    assert.equal(readFileSync(incomplete).length, 0);

    const linked = join(base, 'linked.sqlite');
    symlinkSync(foreign, linked);
    await run(t, linked, 'claimUnavailable', ['claimStarted']);
    assert.deepEqual(readFileSync(foreign), bytes);
});

test('an OS-held write lock prevents any signing or dispatch; denial does not write a claim', async t => {
    const db = join(workspace(t), 'busy.sqlite');
    initializeOfflineClaimFixture(db);
    const blocker = new DatabaseSync(db);
    try {
        blocker.exec('BEGIN IMMEDIATE');
        await run(t, db, 'claimUnavailable', ['claimStarted']);
        assert.equal(blocker.prepare('SELECT spent FROM quote_permit').get().spent, 0);
    } finally {
        try { if (blocker.isTransaction) blocker.exec('ROLLBACK'); }
        finally { blocker.close(); }
    }
    await run(t, db, 'diagnosticsOnly', ['claimStarted', 'claimCommitted', 'signStarted', 'mockDispatch']);
    await run(t, db, 'permitDenied', ['claimStarted']);
});

test('a real claim that commits at the modeled deadline stays spent without dispatch', async t => {
    const db = join(workspace(t), 'deadline.sqlite');
    initializeOfflineClaimFixture(db);
    let now = 0, armed = 0, dispatched = 0;
    const relay = createOfflineRelayFixture({
        scheduler: { now: () => now, arm: () => { armed++; return () => {}; } },
        claim() {
            const granted = claimOfflineQuoteFixture(db);
            now = 250;
            return granted;
        },
        exchange() { dispatched++; throw new Error('Late claim must not dispatch'); }
    });
    const observed = await relay.invoke(permit);
    assert.deepEqual([observed.reason, observed.outcome, observed.quote, armed, dispatched, state(db)],
        ['deadline', 'closed', null, 0, 0, 1]);
    await run(t, db, 'permitDenied', ['claimStarted']);
});
