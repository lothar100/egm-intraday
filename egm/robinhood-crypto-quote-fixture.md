# Robinhood quote-only preparation with local fixtures

This is an offline decoder for two deliberately small **synthetic** Robinhood Crypto best-price response shapes. It does not authenticate, send a request, operate on an account, generate a key/signature, or provide a generic REST client. It does not change the paper engine, the historical-data track, or strategy authority.

## Minimum provider scope, not connected

The [Robinhood Crypto Trading API help](https://robinhood.com/us/en/support/articles/crypto-api/) lists a separate **Read crypto quotes** action for both versions. This is the proposed grant for a first finite quote probe; products, accounts, balances, holdings, orders, order review/placement/cancellation and every other scope are excluded. Having a Robinhood account is not a grant. No key or access is in use.

The [external Trading MCP onboarding](https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/) describes broad account access and trade capability in an Agentic account. A local allowlist is not a narrower Robinhood provider grant. Do not connect Trading MCP for this quote-only slice, or substitute unofficial stock APIs.

The [official API reference](https://docs.robinhood.com/crypto/trading/) shows these distinct market data responses:

| Version | Best-price result | Timing limit |
| --- | --- | --- |
| v1 | Partner market-maker best bid/ask inclusive of spreads, plus reported price and spread fields. | The documented result has a timestamp field. Its source-clock semantics and freshness are not established. |
| v2 | Partner-exchange bid/ask, not adjusted for order size or fees. | The documented best-price result has no timestamp field. This is a statement about the documented shape, not every possible live response. |

Neither result verifies execution or executable size. It supplies no source-sequence continuity, actual local receipt, market-open status, or live compatibility for this project. An authentication timestamp is request time, not quote time.

## Run the strict fixture contract

```sh
python3 ops/inspect_robinhood_quote_fixture.py fixtures/synthetic-robinhood-crypto-quote-v1.json
python3 ops/inspect_robinhood_quote_fixture.py fixtures/synthetic-robinhood-crypto-quote-v2.json
```

The 16 KiB bound applies both at local regular-file read and in-memory parse. The UTF-8 envelope is exact, with schema version 1, synthetic origin, one explicitly selected uppercase USD pair, version, and a documented-shape status-200 fixture response with exactly one matching result. Duplicate and extra fields, URI or method overrides, pagination, redirects, account/order shapes, non-200 status, malformed JSON, and cross-version drift are rejected without a quote. No special files are opened; no retry/follow-up is attempted.

The descriptor is a pure object: GET, the version-specific `/api/v1/crypto/marketdata/best_bid_ask/` or `/api/v2/crypto/marketdata/best_bid_ask/` relative path, and only the selected symbol as a query value. It describes the intended future one-read boundary, not a request, authentication proof, signing implementation or provider permission test.

The fixture profile intentionally accepts only plain documented numeric types: positive bid/ask and v1 price, nonnegative spread fields, at most 12 integer and 18 fractional digits. The tool preserves the exact numeric spelling as strings so a downstream JSON reader cannot silently round it. It does not interpret a spread's units or imply the reported price is a computed mid. Crossed prices are rejected and equal sides labeled by shape only. The optional v1 time may be omitted for a deliberate missing-clock case; if present it must be a valid explicit UTC timestamp, with up to nine fractional digits kept verbatim. Null, ambiguous/lossy times and unexpected v2 time fields fail. This is the local fixture contract, not a claim about the live wire format.

Reports always indicate unknown market status with no verified size/tradability, source event, local receipt, age, sequence or strategy result. Neither replay nor placing any order is possible through this program. Two stable outputs are produced by the offline suite: v1 SHA-256 `17cada593edaf481ee0bd276f47f5696d1a60ab383f0f4208f02c7065154bc22`, v2 `cb72ffde7fec319cc36ddd6a99d3804df81a5561ddc6435d801778be354caf98`. Fresh-context Astra reviewed scope, unverified timestamps, strict shapes and parser bounds. The tests cover these paths, malformed/tampered input, and the unsupported direct helper calls.

## Rehearse exactly one attempt (fake signer and transport)

```sh
python3 ops/rehearse_robinhood_quote_probe.py v1
python3 ops/rehearse_robinhood_quote_probe.py v2
```

Each command uses the committed `BTC-USD` fixture and a hardcoded `.invalid` origin, not the provider. The in-memory model receives concrete scripted test doubles. The fake signer returns only an anonymous object-identity ticket bound to the exact GET target; there is no key, header, algorithm or pluggable network client. A mismatch in method, origin, relative path or the one exact symbol query never reaches either fake dependency. A redirect status, a location regardless of status, or any other response destination is rejected without decoding; non-200 responses are not retried. Even an on-time 200 is rejected if the normalized fixture is malformed, crossed, a different version or a different symbol.

One logical budget starts before the fake signer and ends at 250 ms, exclusive. No response, signer overrun or late response is terminal; the body of a late reply is not decoded. These are deterministic schedule comparisons, not a measured timeout or promise of real transport cancellation. The separate fixed synthetic wall reference plus the modeled completion tick checks a v1 payload timestamp at exact nanosecond precision. The inclusive comparison window is from 1 second behind to equal to that simulated instant. Outside the window is labeled stale or future **relative to the model only**. Missing v1 timestamps and v2's undocumented clock are distinct shape-only outcomes; malformed timestamps are shape failures. No real freshness, quote age, local receipt or transport latency follows from any outcome.

The audit emits fixed field names and reason codes, logical call/timing counters and bounded-scope inputs; it does not emit headers, bodies, prices, redirect targets, ticket identities or underlying exceptions. `shapeObserved` means only that the fixture shape passed. Both report variants retain `networkRequested: false`, `signedRequest: false`, unknown market status and no replay or order readiness. `tests/run_offline.sh` includes this rehearsal and covers terminal and boundary cases.

## Credential gate for a separately approved pilot

Before generating a key, identify an approved signer host and storage/injection path. A normal workspace, persisted checkpoint, shell history/environment in model-visible tools, chat, repo, public URL or log is not a secret store. Use a least-privilege process identity and an approved vault/injector, or private signing service, that injects or signs without exposing key material to chat, source, tool output or general readers. Require nonexport/restricted access, log/trace redaction, controlled ownership/retention and documented disable/revoke/rotate procedures. Verify clock synchronization for the provider's short authentication window. If Dot cannot provide this, defer the cloud signer rather than using a shared directory. No generic approved Dot secret injector was verified in this preparation.

After separate approval, the owner controls the [official key setup](https://robinhood.com/us/en/support/articles/crypto-api/): generate a fresh Ed25519 key pair on the approved signer, keep its private seed there, and paste only the Base64-encoded raw public key into **Crypto account settings → Add key** on Robinhood web classic. Select only **Read crypto quotes**. Robinhood returns the API key, which also belongs only in the approved signer setup. Never paste either the API credential or private seed into chat. Do not copy/use the full trading example from the [API reference](https://docs.robinhood.com/crypto/trading/); it includes unrelated write operations. The public key is not the API key.

A later explicitly authorized probe would use one chosen pair, one quote-only GET, record what the response actually supports and retain nothing beyond the agreed permissions. This is not a feed authorization, deployment plan or trading setup. No credential generation, sign-in, mutation or provider request occurred.
