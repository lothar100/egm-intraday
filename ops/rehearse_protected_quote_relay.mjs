// In-process fixture model only. There is no listener, fetch, credential input, runtime binding or live launcher.
import { timingSafeEqual, webcrypto } from 'node:crypto';

const scope = 'BTC-USD';
const origin = 'https://quote-fixture.invalid';
const target = '/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD';
const method = 'GET';
const unixSeconds = '1767623400';
const fakeApiKey = 'rh-api-00000000-0000-4000-8000-000000000000';
// The fixture permit and RFC 8032 §7.1 test seed are deliberately public, not deployable credentials.
const permit = Buffer.from('egm-fixture-quote-v1 2bf87e803b745248c07731ce07a7e040b6a56de0b6514512e904c77bfdb0efe5');
const vectorPkcs8 = Buffer.from('302e020100300506032b657004220420' +
    '9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60', 'hex');
const budgetMs = 250;
const timeout = Symbol('fixtureDeadline');
const cents = /^(?:0|[1-9][0-9]{0,8})\.[0-9]{2}$/;

function report(reason, quote = null) {
    return Object.freeze({
        schemaVersion: 1, kind: 'offlineProtectedQuoteRelayFixture', symbol: scope,
        outcome: quote ? 'syntheticQuoteShapeObserved' : 'closed', reason, quote,
        isLive: false, readinessVerified: false, replayEligible: false, orderable: false
    });
}

function authorized(input) {
    if (typeof input !== 'string' || input.length !== permit.length) return false;
    const candidate = Buffer.from(input, 'utf8');
    return candidate.length === permit.length && timingSafeEqual(candidate, permit);
}

function observation(reply) {
    const status = reply?.status;
    if (!Number.isInteger(status) || status < 100 || status > 599) return report('responseRejected');
    if (reply.origin !== origin || reply.target !== target || reply.redirected !== false ||
        reply.hasLocation !== false || (status >= 300 && status <= 399)) {
        return report('destinationRejected');
    }
    if (status !== 200) return report('responseRejected');
    const { symbol, bid, ask } = reply.quote ?? {}; // Mock normalized shape, not a provider response parser.
    if (symbol !== scope || typeof bid !== 'string' || typeof ask !== 'string' ||
        bid.length > 12 || ask.length > 12 || !cents.test(bid) || !cents.test(ask)) {
        return report('shapeRejected');
    }
    const units = text => BigInt(text.replace('.', ''));
    if (units(bid) === 0n || units(bid) > units(ask)) return report('shapeRejected');
    return report('diagnosticsOnly', Object.freeze({ symbol: scope, bid, ask }));
}

// Trusted harness only: exchange, logical scheduler and optional synchronous durable fixture claim.
// The simulated client only gets invoke; it cannot configure or observe the trusted side.
export function createOfflineRelayFixture({ exchange, scheduler, claim }) {
    let consumed = false;
    let work = Promise.resolve();
    return Object.freeze({
        async invoke(input) {
            if (!authorized(input) || consumed) return report('permitDenied');
            consumed = true; // Claim before any asynchronous work. Never restore on failure.
            const abort = new AbortController();
            let cancel = () => {};
            try {
                const start = scheduler.now();
                const end = start + budgetMs;
                if (!Number.isSafeInteger(start) || start < 0 || !Number.isSafeInteger(end))
                    return report('fixtureFailed');
                let previousTick = start;
                function guard() {
                    if (abort.signal.aborted) throw timeout;
                    const tick = scheduler.now();
                    if (!Number.isSafeInteger(tick) || tick < previousTick) throw new Error('Invalid fixture clock.');
                    previousTick = tick;
                    if (tick >= end) {
                        abort.abort();
                        throw timeout;
                    }
                }
                if (claim !== undefined) {
                    let granted;
                    try { granted = claim(); } catch { return report('claimUnavailable'); }
                    if (granted === false) return report('permitDenied');
                    if (granted !== true) return report('claimUnavailable');
                    guard(); // A claim that commits too late remains spent, without starting signing.
                }
                let fired;
                const deadline = new Promise(resolve => { fired = resolve; });
                cancel = scheduler.arm(end, () => {
                    abort.abort();
                    fired(report('deadline'));
                });
                work = (async () => {
                    try {
                        guard();
                        const key = await webcrypto.subtle.importKey('pkcs8', vectorPkcs8, 'Ed25519', false, ['sign']);
                        guard();
                        const data = new TextEncoder().encode(fakeApiKey + unixSeconds + target + method);
                        const signature = await webcrypto.subtle.sign('Ed25519', key, data);
                        guard();
                        const req = Object.freeze({
                            origin, target, method, body: null, redirect: 'error',
                            headers: Object.freeze({ 'x-api-key': fakeApiKey, 'x-timestamp': unixSeconds,
                                'x-signature': Buffer.from(signature).toString('base64') })
                        });
                        const reply = await exchange(req, abort.signal);
                        guard(); // Do not inspect a late reply, even if the mock ignored abort.
                        const observed = observation(reply);
                        guard();
                        return observed;
                    } catch (error) {
                        if (error === timeout || abort.signal.aborted) return report('deadline');
                        // Promise rejection can win the microtask race before a ready alarm runs.
                        try { guard(); } catch (clockError) {
                            if (clockError === timeout) return report('deadline');
                        }
                        return report('fixtureFailed');
                    }
                })();
                return await Promise.race([deadline, work]);
            } catch (error) {
                return report(error === timeout ? 'deadline' : 'fixtureFailed');
            } finally {
                try { cancel(); } catch { /* No trusted scheduler errors cross the fixture boundary. */ }
            }
        },
        // Trusted harness only. Verifies that abort and a late completion do not dispatch or parse later.
        async waitForWork() { await work; }
    });
}
