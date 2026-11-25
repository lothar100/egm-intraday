// Trusted subprocess fixture. Arguments are set by the test harness; stdin is only the fixture trigger.
import { writeSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import { claimOfflineQuoteFixture } from '../../ops/offline_quote_claim.mjs';
import { createOfflineRelayFixture } from '../../ops/rehearse_protected_quote_relay.mjs';

const [database, mode] = process.argv.slice(2);
const emit = (event, audit) => writeSync(1, JSON.stringify(audit === undefined ? { event } : { event, audit }) + '\n');
if (process.argv.length !== 4 || (mode !== 'run' && mode !== 'holdAfterCommit')) {
    emit('fixtureUsage');
    process.exit(2);
}

const sign = webcrypto.subtle.sign;
webcrypto.subtle.sign = function (...args) {
    emit('signStarted');
    return sign.apply(this, args);
};

const relay = createOfflineRelayFixture({
    scheduler: { now: () => 0, arm: () => () => {} }, // This process suite measures ownership, not deadlines.
    claim() {
        emit('claimStarted');
        const granted = claimOfflineQuoteFixture(database);
        if (granted) {
            emit('claimCommitted'); // After COMMIT/close, before signing. Synchronously observable.
            if (mode === 'holdAfterCommit') {
                Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 5000);
                throw new Error('No synthetic interruption observed.');
            }
        }
        return granted;
    },
    exchange(req) {
        if (req.method !== 'GET' || req.origin !== 'https://quote-fixture.invalid' ||
            req.target !== '/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD' || req.body !== null ||
            req.redirect !== 'error' || typeof req.headers['x-signature'] !== 'string') {
            throw new Error('Mock request violated fixed operation.');
        }
        emit('mockDispatch');
        return { status: 200, origin: req.origin, target: req.target, redirected: false, hasLocation: false,
            quote: { symbol: 'BTC-USD', bid: '101.01', ask: '101.04' } };
    }
});

emit('ready');
let trigger = null;
try {
    const chunks = [];
    let size = 0;
    for await (const chunk of process.stdin) {
        size += chunk.length;
        if (size > 128) throw new Error('Fixture trigger too long.');
        chunks.push(chunk);
    }
    trigger = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(Buffer.concat(chunks, size));
} catch { /* Invalid input cannot acquire the fixed fixture permit. */ }
emit('result', await relay.invoke(trigger));
