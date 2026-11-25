// Run only with the project-owned offline fixture. No live use, globals or credentials for the caller.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { test } from 'node:test';
import { createOfflineRelayFixture } from '../ops/rehearse_protected_quote_relay.mjs';

const command = 'egm-fixture-quote-v1 2bf87e803b745248c07731ce07a7e040b6a56de0b6514512e904c77bfdb0efe5';
const origin = 'https://quote-fixture.invalid';
const target = '/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD';
const fakeKey = 'rh-api-00000000-0000-4000-8000-000000000000';
const seconds = '1767623400';
// Independently computed with OpenSSL EVP for the published RFC 8032 seed; matches the pinned Python pilot.
const expectedSig = 'ug+aOR8AOnoQRnnXc3FsWVhMLvLhoPKF/0vKlracy3h0OBf+12wq4Vu8BaVZw3WYLEBjsQns2Xoo1pzGXopvCA==';
const canary = 'synthetic-mock-details-must-not-leak';
const validQuote = Object.freeze({ symbol: 'BTC-USD', bid: '101.01', ask: '101.04' });
const goodReply = Object.freeze({ origin, target, status: 200, redirected: false, hasLocation: false,
    quote: validQuote, headers: { 'private-response': canary }, rawBody: canary });

function later() {
    let resolve, reject;
    const promise = new Promise((ok, no) => { resolve = ok; reject = no; });
    return { promise, resolve, reject };
}

function timeFixture() {
    let time = 0;
    const pending = new Map();
    return {
        now: () => time,
        arm(at, callback) {
            const id = Symbol();
            pending.set(id, { at, callback });
            return () => pending.delete(id);
        },
        advance(at, fire = true) {
            time = at;
            if (!fire) return;
            for (const [id, alarm] of pending) {
                if (alarm.at > time) continue;
                pending.delete(id);
                alarm.callback();
            }
        },
        pendingCount: () => pending.size
    };
}

function fixture(exchange) {
    const scheduler = timeFixture();
    const trusted = createOfflineRelayFixture({ scheduler, exchange });
    // This test owns both sides; the designated caller is given only this one logical entry point.
    return { scheduler, invoke: trusted.invoke, drain: trusted.waitForWork };
}

function expect(audit, reason, quote = null) {
    assert.deepEqual(audit, {
        schemaVersion: 1, kind: 'offlineProtectedQuoteRelayFixture', symbol: 'BTC-USD',
        outcome: quote ? 'syntheticQuoteShapeObserved' : 'closed', reason, quote,
        isLive: false, readinessVerified: false, replayEligible: false, orderable: false
    });
    const output = JSON.stringify(audit);
    for (const item of [canary, fakeKey, expectedSig, command, 'x-api-key', 'x-signature', origin, target,
        '9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60']) {
        assert.equal(output.includes(item), false, 'Internal mock material escaped in the response');
    }
}

test('only exact permit reaches one fixed GET; concurrent and spent calls cannot sign', async t => {
    const entered = later();
    const response = later();
    const sign = webcrypto.subtle.sign;
    const importKey = webcrypto.subtle.importKey;
    let imports = 0, signs = 0, exchanges = 0, request;
    t.mock.method(webcrypto.subtle, 'importKey', function (...args) {
        imports++;
        assert.ok(args[3] === false && args[4].join() === 'sign', 'Not a non-exportable fixture signer');
        return importKey.apply(this, args);
    });
    t.mock.method(webcrypto.subtle, 'sign', function (...args) {
        signs++;
        return sign.apply(this, args);
    });
    const { invoke, drain, scheduler } = fixture((req, signal) => {
        exchanges++;
        request = req;
        assert.equal(signal.aborted, false);
        entered.resolve();
        return response.promise;
    });
    for (const attempt of [null, {}, 0, Buffer.from(command), { toString: () => command }, command + '\n',
        command + ' ETH-USD', '{"permit":' + JSON.stringify(command) + '}', command.replace('quote-v1', 'funds-v1'),
        `${command} POST ${target}`, `${command} https://different.invalid/`, `${command} /orders/`,
        ' ' + command.slice(1), command.replace('0efe5', '0efee'), command.replace('0efe5', '\u0000efe5')]) {
        expect(await invoke(attempt), 'permitDenied');
    }
    assert.deepEqual([imports, signs, exchanges], [0, 0, 0]);
    const first = invoke(command);
    expect(await invoke(command), 'permitDenied');
    await entered.promise;
    expect(await invoke(command), 'permitDenied');
    response.resolve(goodReply);
    expect(await first, 'diagnosticsOnly', validQuote);
    await drain();
    expect(await invoke(command), 'permitDenied');
    assert.deepEqual([imports, signs, exchanges, scheduler.pendingCount()], [1, 1, 1, 0]);
    assert.ok(request.origin === origin && request.method === 'GET' && request.target === target &&
        request.body === null && request.redirect === 'error' && Object.isFrozen(request) &&
        Object.isFrozen(request.headers), 'Unpinned mock request contract');
    assert.ok(Object.keys(request.headers).join() === 'x-api-key,x-timestamp,x-signature' &&
        request.headers['x-api-key'] === fakeKey && request.headers['x-timestamp'] === seconds &&
        request.headers['x-signature'] === expectedSig, 'Wrong public fixture signature or headers');
    const rawPublic = Buffer.from('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a', 'hex');
    const verifyKey = await importKey.call(webcrypto.subtle, 'raw', rawPublic, 'Ed25519', false, ['verify']);
    const signed = Buffer.from(request.headers['x-signature'], 'base64');
    const prefix = fakeKey + seconds;
    assert.ok(await webcrypto.subtle.verify('Ed25519', verifyKey, signed, Buffer.from(prefix + target + 'GET')));
    for (const altered of [prefix + target + 'POST', prefix + target.split('?')[0] + 'GET',
        prefix + target.replace('BTC-USD', 'ETH-USD') + 'GET', prefix + target + 'GET{}']) {
        assert.equal(await webcrypto.subtle.verify('Ed25519', verifyKey, signed, Buffer.from(altered)), false);
    }
});

test('expiry while Web Crypto is pending never dispatches and never returns the permit', async t => {
    const sign = webcrypto.subtle.sign;
    const signStart = later(), release = later();
    let exchanges = 0;
    t.mock.method(webcrypto.subtle, 'sign', async function (...args) {
        signStart.resolve();
        await release.promise;
        return sign.apply(this, args);
    });
    const { invoke, drain, scheduler } = fixture(() => { exchanges++; return goodReply; });
    const result = invoke(command);
    await signStart.promise;
    expect(await invoke(command), 'permitDenied');
    scheduler.advance(250);
    expect(await result, 'deadline');
    release.resolve();
    await drain();
    assert.equal(exchanges, 0);
    expect(await invoke(command), 'permitDenied');
});

test('timeout settles once while mock is pending, aborts, and ignores late success or rejection', async () => {
    for (const late of ['resolve', 'reject']) {
        const entered = later(), response = later();
        let signaled, exchanges = 0, parsed = 0;
        const { invoke, drain, scheduler } = fixture((_, signal) => {
            exchanges++;
            signaled = signal;
            entered.resolve();
            return response.promise;
        });
        const result = invoke(command);
        await entered.promise;
        scheduler.advance(250);
        expect(await result, 'deadline');
        assert.equal(signaled.aborted, true);
        expect(await invoke(command), 'permitDenied');
        if (late === 'resolve') {
            response.resolve({ get status() { parsed++; throw new Error(canary); } });
        } else {
            response.reject(new Error(canary));
        }
        await drain();
        assert.deepEqual([exchanges, parsed, scheduler.pendingCount()], [1, 0, 0]);
        expect(await result, 'deadline');
        expect(await invoke(command), 'permitDenied');
    }
});

test('monotonic deadline applies before the scheduled alarm even to response errors', async () => {
    for (const [elapsed, rejected, reason] of [
        [249, false, 'diagnosticsOnly'], [250, false, 'deadline'], [250, true, 'deadline']
    ]) {
        const entered = later(), response = later();
        let signaled;
        const { invoke, drain, scheduler } = fixture((_, signal) => {
            signaled = signal;
            entered.resolve();
            return response.promise;
        });
        const result = invoke(command);
        await entered.promise;
        scheduler.advance(elapsed, false); // A completing promise can run before the scheduled callback.
        if (rejected) response.reject(new Error(canary)); else response.resolve(goodReply);
        expect(await result, reason, reason === 'diagnosticsOnly' ? validQuote : null);
        assert.equal(signaled.aborted, reason === 'deadline');
        await drain();
        assert.equal(scheduler.pendingCount(), 0);
        expect(await invoke(command), 'permitDenied');
    }
});

test('redirects, retargeting, bad shapes and mock exceptions never cause a retry', async () => {
    for (const [reply, reason] of [
        [{ ...goodReply, status: 307 }, 'destinationRejected'],
        [{ ...goodReply, hasLocation: true }, 'destinationRejected'],
        [{ ...goodReply, redirected: true }, 'destinationRejected'],
        [{ ...goodReply, origin: 'https://different.invalid' }, 'destinationRejected'],
        [{ ...goodReply, target: target.replace('BTC-USD', 'ETH-USD') }, 'destinationRejected'],
        [{ ...goodReply, status: 429 }, 'responseRejected'],
        [{ ...goodReply, status: '200' }, 'responseRejected'],
        [{ ...goodReply, quote: { ...validQuote, symbol: 'ETH-USD' } }, 'shapeRejected'],
        [{ ...goodReply, quote: { ...validQuote, bid: '102.10' } }, 'shapeRejected'],
        [{ ...goodReply, quote: { ...validQuote, bid: '0.00' } }, 'shapeRejected'],
        [{ ...goodReply, quote: { ...validQuote, bid: validQuote.bid + '\n' } }, 'shapeRejected'],
        [{ ...goodReply, quote: { ...validQuote, bid: canary.repeat(2000) } }, 'shapeRejected'],
        [null, 'fixtureFailed']
    ]) {
        let exchanges = 0;
        const { invoke, drain } = fixture(() => {
            exchanges++;
            if (reply === null) throw new Error(canary);
            // No raw fields should be read even on otherwise successfully decoded mock metadata.
            return { ...reply, get rawBody() { throw new Error(canary); } };
        });
        expect(await invoke(command), reason);
        await drain();
        expect(await invoke(command), 'permitDenied');
        assert.equal(exchanges, 1);
    }
});

test('an internal signing failure remains closed and consumes the only permit', async t => {
    let signs = 0, exchanges = 0;
    t.mock.method(webcrypto.subtle, 'sign', async () => { signs++; throw new Error(canary); });
    const { invoke, drain, scheduler } = fixture(() => { exchanges++; return goodReply; });
    expect(await invoke(command), 'fixtureFailed');
    await drain();
    expect(await invoke(command), 'permitDenied');
    assert.deepEqual([signs, exchanges, scheduler.pendingCount()], [1, 0, 0]);
});
