#!/usr/bin/env python3
"""Exercise the actual native CLI against independent exact and mutation oracles."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

QUALITY_DLL = Path(sys.argv[1]).resolve()
REPLAY_DLL = Path(sys.argv[2]).resolve()
OUT = Path(sys.argv[3])
FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
ROLES = ('study', 'plan', 'captures')
PINNED = (
    '3a813e1f2353591a8b1a320774abadd11357ef082df8451210d7dc822cff89b6',
    '4c77fa562b0d851d93787fdc6848c6731d79520e60bb589c40a9e74912917a55',
    'b050d034077be7351e2b6ca590ca27db26e02142b06255badb0cabd8050500a9',
)
PROTOCOL = 'synthetic-chronological-forecast-quality-v1'
CONTRACT = 'authored-executable-barrier-vector-v1'
BARRIER = 'synthetic-executable-barriers-v1'
CLASS_KEYS = ('targetFirst', 'stopFirst', 'timeout')
ERROR = b'Synthetic forecast quality refused: invalid or unavailable fixture evidence.\n'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compact(value):
    return json.dumps(value, separators=(',', ':'))


def native(*args, expect_success=True, replay=REPLAY_DLL):
    exe, argv = (QUALITY_DLL, args[1:]) if args[0] == 'synthetic-forecast-quality' else (replay, args)
    result = subprocess.run(['dotnet', exe, *argv], capture_output=True, check=False, timeout=8)
    if expect_success:
        assert result.returncode == 0 and result.stderr == b'', (result.returncode, result.stderr)
        return result.stdout
    assert (result.returncode, result.stdout, result.stderr) == (1, b'', ERROR), result


def utc(raw):
    # The fixtures exercise 100 ns clocks that Python datetime alone cannot represent.
    main, frac = raw[:-1].split('.')
    dt = datetime.fromisoformat(main).replace(tzinfo=timezone.utc)
    return ((dt - datetime(1, 1, 1, tzinfo=timezone.utc)) // timedelta(seconds=1)) * 10_000_000 + int(frac.ljust(7, '0'))


def packet(study, plan, row_index, vector, *, effective=2):
    row, source = plan['cases'][row_index], study['sessions'][row_index]
    begin = utc(source['startAtUtc'])
    quote = source['quotes'][effective]
    prefix = b'egm:quality-quote-prefix:v1\0'
    for q in source['quotes']:
        if utc(q['receivedAtUtc']) - begin > row['inputCutoffOffsetTicks']:
            break
        raw = compact(q).encode()
        prefix += len(raw).to_bytes(4, 'big') + raw
    tokens = ('egm:quality-request:v1', PROTOCOL, CONTRACT, BARRIER, 'synthetic-strategy', 'DEMO', 'long',
              70_000_000, plan['runId'], row['id'], row['split'], begin, row['requestId'], row['inputCutoffOffsetTicks'],
              row['requestOffsetTicks'], row['deadlineOffsetTicks'], row['observerCutOffsetTicks'],
              utc(quote['eventAtUtc']) - begin, utc(quote['receivedAtUtc']) - begin, sha(prefix))
    return compact(dict(schemaVersion=1, contract=CONTRACT,
                        requestSha256=sha('\0'.join(map(str, tokens)).encode()),
                        distributionPpm=dict(zip(CLASS_KEYS, vector))))


def main(work):
    # Keep the established 2 MiB portable per-member ceiling, not a redefined cap.
    assert QUALITY_DLL.parent != REPLAY_DLL.parent
    assert (QUALITY_DLL.parent / 'Egm.Replay.dll').read_bytes() == REPLAY_DLL.read_bytes()
    assert (QUALITY_DLL.parent / 'Egm.Snapshot.dll').read_bytes() == (REPLAY_DLL.parent / 'Egm.Snapshot.dll').read_bytes()
    assert REPLAY_DLL.stat().st_size < 2_097_152
    assert sha(REPLAY_DLL.with_suffix('.deps.json').read_bytes()) == (
        'b0c3a611438db407ac11fd2bd2a9a539278943ec1065fb1748ec6b07e52f7bf8')
    assert sha(REPLAY_DLL.with_suffix('.runtimeconfig.json').read_bytes()) == (
        '9950d4583cfc9a106857c0d5b8a75b53e8774852b57b80bc3823a74d44a4d87f')
    assert not any('ForecastQuality' in p.name for p in REPLAY_DLL.parent.iterdir())
    no_mode = subprocess.run(['dotnet', QUALITY_DLL], capture_output=True, check=False, timeout=8)
    assert no_mode.returncode == 2 and no_mode.stdout == b'' and no_mode.stderr.startswith(b'Usage: Egm.ForecastQuality ')
    paths = [FIXTURES / ('synthetic-quality-' + role + '-v1.json') for role in ROLES]
    exact = [p.read_bytes() for p in paths]
    assert tuple(map(sha, exact)) == PINNED
    original_study, original_plan, original_capture = map(json.loads, exact)

    no_response = dict(observerReceivedOffsetTicks=None, rawPayload=None)

    def run(*docs, expect=True, pins=None):
        records = []
        for role, data, initial in zip(ROLES, docs, exact):
            raw = initial if data is None else data if isinstance(data, bytes) else compact(data).encode()
            name = work / (role + '.json')
            name.write_bytes(raw)
            records.append((name, sha(raw)))
        if pins is not None:
            records = [(path, pin) for (path, _), pin in zip(records, pins)]
        answer = native('synthetic-forecast-quality', *(arg for pair in records for arg in pair), expect_success=expect)
        return (json.loads(answer), answer) if expect else None

    def states(doc, key='forecastStates'):
        return {x['state']: x['count'] for x in doc['evaluation'][key]}

    def frac(obj):
        return Fraction(obj['numerator'], obj['denominator'])

    report, raw = run(None, None, None, pins=PINNED)
    assert sha(raw) == '9e063673a74bfa056bc1ddf5d8ee0d37e88b729168e4d127980067d0694af130'
    assert run(None, None, None)[1] == raw
    assert json.loads(raw) == report and raw.endswith(b'\n') and raw.count(b'\n') == 1
    assert report['classes'] == ['TARGET_FIRST', 'STOP_FIRST', 'TIMEOUT']
    assert report['reliabilityEdgesPpm'] == [0, 250000, 500000, 750000, 1000000]
    for flag in ('providerCalled', 'calibratorFitted', 'calibrationClaim', 'tradingAuthority', 'economicsComputed', 'blinded'):
        assert report[flag] is False
    for forbidden in (b'case-05', b'request-05', b'quoteLines', b'rawPayload', b'requestSha256',
                      b'Infinity', b'NaN', b'strategy-study', bytes(str(work), 'utf8')):
        assert forbidden not in raw, forbidden
    assert report['development'] == {
        'opportunities': 4, 'nativeResolved': 4, 'attestedBeforeFreeze': 3, 'classCounts': [2, 1, 0],
        'reference': {'counts': [2, 1, 0], 'denominator': 3},
    }
    ev = report['evaluation']
    assert [ev[k] for k in ('opportunities', 'eligibleAndResolved', 'eligibleUnresolved', 'abstainedResolved',
                            'abstainedUnresolved', 'matchedPairs')] == [7, 4, 1, 1, 1, 4]
    assert ev['matchedClassCounts'] == [2, 1, 1]
    assert ev['resolvedClassCounts'] == [3, 1, 1]
    assert states(report) == {'eligibleAuthoredResponse': 5, 'malformedResponse': 1, 'missingResponse': 1}
    assert states(report, 'unresolvedReasons') == {'ambiguousOppositeTouches': 1, 'noObservedResponseAtPlannedCut': 1}
    assert frac(ev['forecast']['brierMean']) == Fraction(11, 16)
    assert frac(ev['earlierReference']['brierMean']) == Fraction(13, 18)
    infinite = dict(state='unbounded', matchedCount=4, zeroObservedProbabilityCount=1, meanNaturalLogLoss=None)
    assert ev['forecast']['logLoss'] == ev['earlierReference']['logLoss'] == infinite

    # Independently tally all class/band counts and rational sufficient statistics for the exact matched population.
    actual_labels = (0, 1, 2, 0)
    predicted = ((2, 1, 1), (2, 0, 2), (0, 0, 4), (1, 2, 1))
    for arm, vectors, denominator in (('forecast', predicted, 4), ('earlierReference', ((2, 1, 0),) * 4, 3)):
        n = events = 0
        for k, outcome in enumerate(ev[arm]['reliability']):
            assert outcome['outcome'] == report['classes'][k]
            for j, band in enumerate(outcome['bands']):
                probs = [(Fraction(v[k], denominator), actual_labels[i] == k) for i, v in enumerate(vectors)]
                bucket = [(p, y) for p, y in probs if Fraction(j, 4) <= p and (p < Fraction(j+1, 4) or j == 3)]
                assert (band['lowPpm'], band['highPpm'], band['highInclusive']) == (250_000 * j, 250_000 * (j+1), j == 3)
                assert band['count'] == len(bucket) and band['observed'] == sum(y for _, y in bucket)
                if not bucket:
                    assert band['predictedMean'] is None and band['observedRate'] is None
                else:
                    assert frac(band['predictedMean']) == sum(p for p, _ in bucket) / len(bucket)
                    assert frac(band['observedRate']) == Fraction(sum(y for _, y in bucket), len(bucket))
                n += band['count']
                events += band['observed']
        assert n == 3 * len(actual_labels) and events == len(actual_labels)

    captures = deepcopy(original_capture)
    captures['cases'][4]['rawPayload'] = packet(original_study, original_plan, 4, (750000, 250000, 0))
    three_quarters = run(None, None, captures)[0]['evaluation']['forecast']['reliability'][0]['bands']
    assert three_quarters[2]['count'] == 1 and frac(three_quarters[2]['predictedMean']) == Fraction(1, 2)
    assert three_quarters[3]['count'] == 1 and frac(three_quarters[3]['predictedMean']) == Fraction(3, 4)

    captures = deepcopy(original_capture)
    for i in (5, 6):
        captures['cases'][i].update(no_response)
    finite = run(None, None, captures)[0]['evaluation']
    assert finite['matchedPairs'] == 2
    assert finite['forecast']['logLoss'] == dict(state='finite', matchedCount=2, zeroObservedProbabilityCount=0,
                                                meanNaturalLogLoss=f'{(math.log(2)+math.log(4))/2:.9f}')
    assert finite['earlierReference']['logLoss'] == dict(state='finite', matchedCount=2, zeroObservedProbabilityCount=0,
                                                        meanNaturalLogLoss=f'{math.log(3/2):.9f}')

    # Other-class zero never poisons log loss; perfect forecast genuine zero and reference still unbounded.
    captures = deepcopy(original_capture)
    for i in (4, 5, 7):
        captures['cases'][i].update(no_response)
    perfect = run(None, None, captures)[0]['evaluation']
    assert perfect['matchedPairs'] == 1 and frac(perfect['forecast']['brierMean']) == 0
    assert perfect['forecast']['logLoss'] == dict(state='finite', matchedCount=1, zeroObservedProbabilityCount=0,
                                                 meanNaturalLogLoss='0.000000000')
    assert perfect['earlierReference']['logLoss']['state'] == 'unbounded'

    # Resolved but malformed and unresolved but eligible are independent; no artificial matched zero.
    captures['cases'][6].update(no_response)
    empty = run(None, None, captures)[0]['evaluation']
    assert empty['matchedPairs'] == 0 and empty['eligibleUnresolved'] == 1 and empty['abstainedResolved'] == 1
    for arm in ('forecast', 'earlierReference'):
        assert empty[arm]['logLoss'] == dict(state='empty', matchedCount=0, zeroObservedProbabilityCount=0,
                                            meanNaturalLogLoss=None)
        assert empty[arm]['brierMean'] is None

    for available, expected in (('2026-01-06T15:03:59.9999999Z', [2, 1, 1]),
                                ('2026-01-06T15:04:00.0000000Z', [2, 1, 0]),
                                ('2026-01-06T15:04:00.0000001Z', [2, 1, 0])):
        plan = deepcopy(original_plan)
        plan['cases'][3]['labelAvailableAtUtc'] = available
        later, _ = run(None, plan, None)
        assert later['development']['classCounts'] == expected and later['evaluation']['matchedPairs'] == 4
    study = deepcopy(original_study)
    undisclosed = study['sessions'][3]['quotes'][-1]
    undisclosed.update(eventAtUtc=undisclosed['eventAtUtc'][:17] + '09.9999999Z',
                       receivedAtUtc=undisclosed['receivedAtUtc'][:17] + '09.9999999Z', bid=100.06, ask=100.08)
    changed_late_dev = run(study, None, None)[0]
    assert changed_late_dev['development'] == report['development']
    assert changed_late_dev['evaluation'] == report['evaluation']

    plan = deepcopy(original_plan)
    for row in plan['cases'][:4]:
        row['labelAvailableAtUtc'] = None
    unlearned = run(None, plan, None)[0]
    assert unlearned['development']['reference'] is None and unlearned['development']['nativeResolved'] == 4
    assert unlearned['evaluation']['eligibleAndResolved'] == 4 and unlearned['evaluation']['matchedPairs'] == 0
    assert unlearned['evaluation']['forecast']['brierMean'] is None
    plan['cases'][1]['labelAvailableAtUtc'] = '2026-01-06T15:01:05.9999999Z'
    plan['cases'][1]['captureCompleteThroughOffsetTicks'] = 60_000_000
    run(None, plan, None, expect=False)

    plan = deepcopy(original_plan)
    plan['cases'][4]['labelAvailableAtUtc'] = None
    unavailable = run(None, plan, None)[0]
    assert unavailable['evaluation']['matchedPairs'] == 3
    assert states(unavailable, 'unresolvedReasons')['labelAvailabilityUnattested'] == 1

    # A valid eval future terminal can change scores/outcome, not frozen reference or old cutoff digest.
    study = deepcopy(original_study)
    study['sessions'][4]['quotes'][-1].update(bid=99.98, ask=100.0)
    changed = run(study, None, None)[0]
    assert changed['development'] == report['development']
    assert states(changed) == states(report)
    assert changed['evaluation']['matchedClassCounts'] == [1, 2, 1]
    for tick, pairs in (('09.9999999Z', 4), ('10.0000000Z', 4), ('10.0000001Z', 3)):
        study = deepcopy(original_study)
        last = study['sessions'][4]['quotes'][-1]
        last.update(eventAtUtc=last['eventAtUtc'][:17] + tick, receivedAtUtc=last['receivedAtUtc'][:17] + tick)
        probe = run(study, None, None)[0]
        assert probe['evaluation']['matchedPairs'] == pairs and states(probe) == states(report)
        if tick == '10.0000000Z':
            assert probe['evaluation']['matchedClassCounts'] == [1, 1, 2]  # target at E is still TIMEOUT.

    # Prefix / suffix proof: a consumed byte change breaks authored response, even if quote value is nominally unchanged.
    raw_native = exact[0]
    start = raw_native.index(b'"id":"case-05"')
    p = raw_native.index(b'"bid":100.0', start) + len(b'"bid":100.0')
    reformatted = raw_native[:p] + b'0' + raw_native[p:]
    changed = run(reformatted, None, None)[0]
    assert changed['development'] == report['development'] and states(changed)['requestBindingMismatch'] == 1
    # A later physical row before request but after the independently frozen cutoff may not bind into old input.
    study = deepcopy(original_study)
    q = study['sessions'][4]['quotes'][2].copy()
    q['receivedAtUtc'] = q['receivedAtUtc'][:17] + '02.0100000Z'
    study['sessions'][4]['quotes'].insert(3, q)
    later = run(study, None, None)[0]
    assert states(later) == states(report) and later['evaluation']['matchedPairs'] == 4
    # The equal-cut physical row must bind even though it is a retransmission and cannot re-age.
    study['sessions'][4]['quotes'][3]['receivedAtUtc'] = study['sessions'][4]['quotes'][2]['receivedAtUtc']
    equal = run(study, None, None)[0]
    assert states(equal)['requestBindingMismatch'] == 1
    captures = deepcopy(original_capture)
    captures['cases'][4]['rawPayload'] = packet(study, original_plan, 4, predicted_ppm := (500000, 250000, 250000))
    assert states(run(study, None, captures)[0]) == states(report)

    # Independent age ceiling at actual receipt: equality admitted; a single excess tick abstains.
    for prefix_time, state in (('01.8000000Z', 'eligibleAuthoredResponse'), ('01.7999999Z', 'staleInput')):
        study = deepcopy(original_study)
        q = study['sessions'][4]['quotes'][2]
        q['eventAtUtc'] = q['eventAtUtc'][:17] + prefix_time
        captures = deepcopy(original_capture)
        captures['cases'][4]['rawPayload'] = packet(study, original_plan, 4, predicted_ppm)
        result = run(study, None, captures)[0]
        assert states(result)[state] == (5 if state == 'eligibleAuthoredResponse' else 1)

    for offset, want in ((20_249_999, 'receiptBeforeRequest'), (20_499_999, 'observerCutMismatch'),
                         (20_500_001, 'observerCutMismatch'), (21_000_000, 'lateResponse'),
                         (21_000_001, 'lateResponse')):
        captures = deepcopy(original_capture)
        captures['cases'][4]['observerReceivedOffsetTicks'] = offset
        result = run(None, None, captures)[0]
        assert states(result)[want] == 1 and result['evaluation']['matchedPairs'] == 3
        assert states(result, 'unresolvedReasons')['noObservedResponseAtPlannedCut'] == 2

    for field, target in (('requestOffsetTicks', 20_500_000), ('deadlineOffsetTicks', 20_500_001)):
        plan = deepcopy(original_plan)
        plan['cases'][4][field] = target
        assert states(run(None, plan, None)[0])['requestBindingMismatch'] == 1
        captures = deepcopy(original_capture)
        captures['cases'][4]['rawPayload'] = packet(original_study, plan, 4, predicted_ppm)
        assert states(run(None, plan, captures)[0]) == states(report)

    for mutate in (
        lambda s: s.replace('"targetFirst":500000', '"targetFirst":5e5'),
        lambda s: s.replace('"targetFirst":500000', '"targetFirst":500001'),
        lambda s: s.replace('"targetFirst":500000', '"targetFirst":true'),
        lambda s: s.replace('"timeout":250000', '"timeout":250000,"extra":0'),
    ):
        captures = deepcopy(original_capture)
        captures['cases'][4]['rawPayload'] = mutate(captures['cases'][4]['rawPayload'])
        assert states(run(None, None, captures)[0])['invalidDistribution'] == 1
    captures = deepcopy(original_capture)
    captures['cases'][4]['rawPayload'] = captures['cases'][5]['rawPayload']
    assert states(run(None, None, captures)[0])['requestBindingMismatch'] == 1
    captures['cases'][4]['rawPayload'] = 'x' * 4097
    assert states(run(None, None, captures)[0])['malformedResponse'] == 2

    # Strict structural/pin failures are whole-input refusals, including an unseen last case/path.
    study = deepcopy(original_study)
    study['sessions'][-1]['quotes'][-1]['instrument'] = 'SECRET_FOREIGN_FIXTURE'
    run(study, None, None, expect=False)
    run(exact[0].replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1', 1),
        None, None, expect=False)
    for field, value in (('id', 'CASE-01'), ('requestId', 'Request-01'), ('inputCutoffOffsetTicks', True),
                         ('observerCutOffsetTicks', 21_000_000), ('labelAvailableAtUtc', '2026-01-06T15:05:15.00000001Z')):
        plan = deepcopy(original_plan)
        plan['cases'][-1][field] = value
        captures = deepcopy(original_capture)
        if field in ('id', 'requestId'):
            captures['cases'][-1][field] = value
        nested_study = deepcopy(original_study)
        if field == 'id':
            nested_study['sessions'][-1]['id'] = value
        run(nested_study, plan, captures, expect=False)
    plan = deepcopy(original_plan)
    plan['referenceFrozenAtUtc'] = '2026-01-06T15:04:00.0000001Z'
    run(None, plan, None, expect=False)
    for wrong in (('4' * 64, *PINNED[1:]), (PINNED[1], PINNED[0], PINNED[2]), (*PINNED[:2], 'f' * 64)):
        run(None, None, None, expect=False, pins=wrong)
    for poisoned in (b'', b' ' * ((64 << 10) + 1)):
        run(None, poisoned, None, expect=False)
    fifo, symlink, linked_parent = work/'float.fifo', work/'link.json', work/'alias'
    os.mkfifo(fifo)
    symlink.symlink_to(paths[0])
    linked_parent.symlink_to(FIXTURES, target_is_directory=True)
    for forbidden_file in (fifo, symlink, linked_parent / paths[0].name, work):
        native('synthetic-forecast-quality', forbidden_file, PINNED[0], paths[1], PINNED[1], paths[2], PINNED[2],
               expect_success=False)

    # Recover independent native path evidence with the older detailed command in the test only.
    legacy = work / 'isolated replay'
    legacy.mkdir(mode=0o700)
    for name in ('Egm.Replay.dll', 'Egm.Replay.deps.json', 'Egm.Replay.runtimeconfig.json', 'Egm.Snapshot.dll'):
        (legacy / name).write_bytes((REPLAY_DLL.parent / name).read_bytes())
    assert len(list(legacy.iterdir())) == 4
    isolated = legacy / REPLAY_DLL.name
    original_report = native('synthetic-barrier-labels', FIXTURES/'synthetic-barrier-study-v1.json',
                             FIXTURES/'synthetic-barrier-plan-v1.json', replay=isolated)
    assert sha(original_report) == 'e48105261d292acfeb744ebb326713b185777fdc181ef910747944886b02f34c'
    detailed_plan = {
        'schemaVersion': 1, 'protocol': BARRIER, 'inputSha256': PINNED[0],
        'cases': [{k: row[k] for k in ('id', 'captureCompleteThroughOffsetTicks')} |
                  {'observerResponseOffsetTicks': row['observerCutOffsetTicks']} for row in original_plan['cases']],
    }
    detail_path = work/'legacy-label-plan.json'
    detail_path.write_text(compact(detailed_plan))
    details = json.loads(native('synthetic-barrier-labels', paths[0], detail_path, replay=isolated))['labels']
    assert [details[i]['label'] for i in range(11)] == [
        'TARGET_FIRST', 'TARGET_FIRST', 'STOP_FIRST', 'TIMEOUT',
        'TARGET_FIRST', 'STOP_FIRST', 'TIMEOUT', 'TARGET_FIRST', 'TARGET_FIRST', None, 'TARGET_FIRST',
    ]
    assert details[4]['anchor']['askCents'] == 10002 and details[6]['terminal']['bidCents'] == [9998]
    assert details[9]['reason'] == 'ambiguousOppositeTouches'
    OUT.write_bytes(raw)


with tempfile.TemporaryDirectory(prefix='quality-', dir=OUT.resolve().parent) as temp:
    main(Path(temp))
print('Native chronological quality, cutoff-bound authored captures, exact Brier and reliability, typed log loss verified.')
