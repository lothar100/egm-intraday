#!/usr/bin/env python3
"""Verify the two real native executables and observe every actual new Advance boundary."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

FLATTEN = Path(sys.argv[1]).resolve()
REPLAY = Path(sys.argv[2]).resolve()
REPORT = Path(sys.argv[3])
ROOT = Path(__file__).resolve().parents[1]
FILES = (ROOT/'fixtures/synthetic-quotes.jsonl', *
         (ROOT/f'fixtures/synthetic-flatten-{part}-v1.json' for part in ('scenario', 'policy', 'trust', 'requests')))
PINS = ('4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e',
        'e5290663341b38470a7427c8e1c55a4abc8b3fc7a87bd2f5f40e5fb980788193',
        'ad5d6879f683adcafd8a92cf70ff18202e66ca10fb3faa85bc14d3bc9f6f4452',
        '5fe53d1f337059faa7e77fc765c19f3066f90f60da75f70845f210e594a04086',
        'd2d4318823941eb092603fec3a1ba6eb10c71f2836f288d92092a7c64befedaf')
PREVIEW = '7eaa62a69f1b5e2db2662d6bbead96746c6d5b34e5ae7757d37b3f3d19d3edda'
FRAME = '3c84aeb499523f480c2cce519228c0866b59c995d9b7b6316b428244d0831870'
RUN = '07e66f91c03eeb222cfe2c2695e39dcc5407ffb48be9e1aa9d2af6487addfbe8'
TERMINAL = 'f316bb80b356325fe6e60ddaef424d50f76a4c73f65d0e0b0859988a7aeed004'
UNAVAILABLE = dict(outcome='unavailable', historicalReceipt=None)
REFUSAL = b'Synthetic flatten evidence refused: invalid or unavailable fixture evidence.\n'


def sha(value):
    return hashlib.sha256(value).hexdigest()


def compact(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode()


def invoke(dll, *args):
    return subprocess.run(['dotnet', dll, *args], capture_output=True, check=False, timeout=8)


def good(r):
    assert r.returncode == 0 and not r.stderr, r
    return r.stdout


def refused(r):
    assert (r.returncode, r.stdout, r.stderr) == (1, b'', REFUSAL), r


def built_spy(temp):
    directory = temp / 'actual advance observer'
    directory.mkdir(mode=0o700)
    (directory/'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources>'
                                         '<auditSources><clear /></auditSources></configuration>\n')
    (directory/'Egm.FlattenEvidence.Tests.csproj').write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.FlattenEvidence"><HintPath>tested/Egm.FlattenEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    tested = directory/'tested'
    tested.mkdir(mode=0o700)
    for filename in ('Egm.FlattenEvidence.dll', 'Egm.Replay.dll', 'Egm.Snapshot.dll'):
        shutil.copyfile(FLATTEN.parent/filename, tested/filename)
    (directory/'Program.cs').write_text('''
using System;
using System.IO;
using Egm.FlattenEvidence;
if (args.Length != 5) return 2;
try
{
    FlattenDossier.RehearseCapturedForTest(File.ReadAllBytes(args[0]), File.ReadAllBytes(args[1]),
        File.ReadAllBytes(args[2]), File.ReadAllBytes(args[3]), File.ReadAllBytes(args[4]), Console.OpenStandardOutput(),
        step => Console.Error.WriteLine(step));
    return 0;
}
catch (Exception)
{
    Console.Error.WriteLine("preflightRefused");
    return 1;
}
''')
    proc = subprocess.run(['dotnet', 'build', '--configuration', 'Release', '--configfile', 'NuGet.Config',
                           '-p:NuGetAudit=false', '-p:UseSharedCompilation=false', '-m:1', '-nr:false', '--warnaserror'],
                          cwd=directory, capture_output=True, check=False, timeout=40)
    assert proc.returncode == 0, proc.stdout.decode() + proc.stderr.decode()
    release = directory/'bin/Release/net10.0'
    for lib in ('Egm.Replay.dll', 'Egm.Snapshot.dll'):
        shutil.copyfile(tested/lib, release/lib)
    return release/'Egm.FlattenEvidence.Tests.dll'


def main(work):
    assert tuple(sha(f.read_bytes()) for f in FILES) == PINS
    assert FLATTEN.parent != REPLAY.parent
    for name in ('Egm.Replay.dll', 'Egm.Snapshot.dll'):
        assert (FLATTEN.parent/name).read_bytes() == (REPLAY.parent/name).read_bytes()
    assert REPLAY.stat().st_size < 2_097_152
    assert sha(REPLAY.with_suffix('.deps.json').read_bytes()) == (
        'b0c3a611438db407ac11fd2bd2a9a539278943ec1065fb1748ec6b07e52f7bf8')
    assert sha(REPLAY.with_suffix('.runtimeconfig.json').read_bytes()) == (
        '9950d4583cfc9a106857c0d5b8a75b53e8774852b57b80bc3823a74d44a4d87f')
    assert not any('Flatten' in p.name for p in REPLAY.parent.iterdir())
    old = work/'isolated legacy Runtime'
    old.mkdir(mode=0o700)
    for name in ('Egm.Replay.dll', 'Egm.Replay.deps.json', 'Egm.Replay.runtimeconfig.json', 'Egm.Snapshot.dll'):
        shutil.copyfile(REPLAY.parent/name, old/name)
    legacy = old/'Egm.Replay.dll'
    assert len(list(old.iterdir())) == 4

    preview_raw = good(invoke(FLATTEN, 'preview', *FILES[:3]))
    assert good(invoke(FLATTEN, 'preview', *FILES[:3])) == preview_raw
    preview_report = json.loads(preview_raw)
    assert preview_report['noSellApplied'] and not preview_report['tradingAuthority']
    preview = preview_report['preview']
    body = preview['body']
    assert preview['previewSha256'] == PREVIEW == sha(b'egm:synthetic-flatten-preview:v1\0' + compact(body))
    assert body['opening'] == body['reconciliation']['state']
    head = body['opening']['head']
    assert head == dict(runId=RUN, epoch='incremental-fixture-epoch', revision=2, snapshotSha256=FRAME)
    assert body['opening']['heldUnits'] == 3 and body['opening']['workingOrder'] is None
    assert body['quote'] == dict(line=3, sequence=3, originalSourceTick=2_500_000, originalReceiptTick=3_000_000,
                                 nextPhysicalReceiptTick=3_500_000, rawQuoteSha256=sha(FILES[0].read_bytes().splitlines()[2]))
    assert body['adjacentFixtureAction'] == json.loads(FILES[1].read_bytes())['actions'][2] | {'operator': True}

    # Independently reproduce the true pinned r2 cut from the separate established
    # 4-file legacy native runtime. No Flatten executable, no native sale in this probe.
    args = (FILES[0], '--scenario', FILES[1], '--policy', FILES[2])
    cut = work/'old-cut.json'
    cut.write_bytes(good(invoke(legacy, 'engine-checkpoint', *args, '--after-actions', '2', '--max-quote-age-ms', '250')))
    inspected = json.loads(good(invoke(legacy, 'engine-inspect-checkpoint', *args, '--checkpoint', cut, '--max-quote-age-ms', '250')))
    frame = inspected['checkpoint']
    assert frame['snapshotSha256'] == FRAME and frame['snapshot']['runId'] == RUN and frame['snapshot']['revision'] == 2
    assert frame['snapshot']['state']['lastAction']['id'] == 'seed-fill' and frame['snapshot']['state']['heldUnits'] == 3

    canonical = good(invoke(FLATTEN, 'rehearse', *FILES, PINS[4]))
    assert good(invoke(FLATTEN, 'rehearse', *FILES, PINS[4])) == canonical
    result = json.loads(canonical)
    assert len(result['cases']) == 12 and sum(x['adjacentSellCalls'] for x in result['cases']) == 1
    assert not any(result[k] for k in ('externalAuthentication', 'tradingAuthority', 'actualBrokerActions', 'offProcessDurability'))
    positive, readonly, working, pending, paused, rebound, unknown, disagreement, tie, future, chat, foreign = result['cases']
    assert positive['preview'] == readonly['preview'] == preview
    assert all(x['start'] == x['afterPreview'] for x in result['cases'])
    assert readonly['start'] == readonly['end'] and readonly['replies'] == []
    assert working['start']['workingOrder']['side'] == 'buy' and not working['start']['workingOrder']['cancelPending']
    assert pending['start']['workingOrder']['cancelPending'] and pending['start']['reservedBuyUnits'] == 3
    assert paused['beforeFirstAttempt']['head'] == paused['afterPreview']['head']
    assert paused['beforeFirstAttempt']['entryControl'] == 'paused' and paused['afterPreview']['entryControl'] == 'open'
    assert rebound['beforeFirstAttempt']['head']['epoch'] != rebound['afterPreview']['head']['epoch']
    assert rebound['beforeFirstAttempt']['heldUnits'] == rebound['afterPreview']['heldUnits'] == 3
    assert all(c['preview'] is None for c in [working, pending, unknown, disagreement, tie, future])
    for c in result['cases'][1:]:
        assert c['end'] == c['beforeFirstAttempt'] and not c['observedActionsAfterPreview'] and c['finalNativeRiskSha256'] is None
        assert all(r == UNAVAILABLE for r in c['replies']) and not c['adjacentSellCalls']
    assert [r['outcome'] for r in positive['replies']] == (
        ['unavailable', 'unobserved', 'historicalReceipt'] + ['unavailable'] * 8)
    for n, r in enumerate(positive['replies']):
        assert bool(r['historicalReceipt']) == (n == 2)
    receipt = positive['replies'][2]['historicalReceipt']
    assert receipt['receiptSha256'] == sha(b'egm:synthetic-flatten-receipt:v1\0' + compact(receipt['body']))
    trace = positive['observedActionsAfterPreview']
    assert receipt['body']['statement'] == 'historicalSyntheticSubmitNotFill' and receipt['body']['adjacentStep'] == trace[0]
    assert [(a['action']['line'], a['action']['id'], a['quoteResult'], a['outcome'], a['fillApplied'],
             a['after']['heldUnits'], (a['after']['workingOrder'] or {}).get('outstanding', 0)) for a in trace] == [
        (3, 'flatten-once', 'ready', 'accepted', False, 3, 3),
        (7, 'partial', 'ready', 'accepted', True, 2, 2),
        (11, 'halted', 'marketHalted', 'rejected', False, 2, 2),
        (14, 'stale', 'staleQuote', 'rejected', False, 2, 2),
        (18, 'finish', 'ready', 'accepted', True, 0, 0),
    ]
    assert all(a['before']['heldUnits'] == 2 and a['before']['workingOrder'] == a['after']['workingOrder'] for a in trace[2:4])
    assert positive['end']['complete'] and positive['end']['head']['revision'] == 8
    assert positive['end']['heldUnits'] == 0 and positive['end']['workingOrder'] is None
    assert positive['disposition'] == 'noHeldOrWorkingUnitsInThisFixture'
    assert positive['finalNativeRiskSha256'] == TERMINAL
    assert all(term not in canonical for term in (b'FlatVerified', b'ServiceShutdownSafe', b'StrategyDrainedExposureManaged',
                                                   b'fixturePermitPromoted', str(work).encode()))
    # Legacy calculation parity after the separately gated lab. Never used as a dry run in implementation.
    baseline_risk = good(invoke(legacy, 'risk-rehearsal', *args, '--max-quote-age-ms', '250'))
    assert sha(baseline_risk) == TERMINAL

    spy = built_spy(work)
    spy_result = invoke(spy, *FILES)
    assert spy_result.returncode == 0 and spy_result.stdout == canonical
    events = spy_result.stderr.decode().splitlines()
    assert events.count('conditionalAdjacentSell') == events.count('laterNativeCompletion') == 1
    assert events.count('laterNativeAction') == 4 and events.count('openingAction') == 22, events

    trust, requests = (json.loads(p.read_bytes()) for p in FILES[-2:])
    trusted_path, request_path = work/'separate-trust.json', work/'requests-copy.json'

    def probe(t, r, *, applies=False, invalid=False):
        trusted_path.write_bytes(compact(t))
        request_path.write_bytes(compact(r))
        observed = invoke(spy, *FILES[:3], trusted_path, request_path)
        steps = observed.stderr.decode().splitlines()
        if invalid:
            assert (observed.returncode, observed.stdout, steps) == (1, b'', ['preflightRefused']), observed
            return None
        assert observed.returncode == 0 and steps.count('conditionalAdjacentSell') == int(applies), observed
        assert steps.count('laterNativeCompletion') == int(applies)
        assert steps.count('laterNativeAction') == 4 * int(applies)
        output = json.loads(observed.stdout)['cases']
        assert all(r is None for c in output[1:] for r in (c['finalNativeRiskSha256'],))
        assert sum(c['adjacentSellCalls'] for c in output) == int(applies)
        return output[0]

    def one_dispatch():
        t, r = deepcopy(trust), deepcopy(requests)
        t['cases'][0]['slots'] = [t['cases'][0]['slots'][1]]
        r['cases'][0]['attempts'] = [r['cases'][0]['attempts'][1]]
        t['cases'][0]['slots'][0]['ackObserved'] = True
        return t, r, t['cases'][0], t['cases'][0]['slots'][0], r['cases'][0]['attempts'][0]['request']

    lab = probe(*one_dispatch()[:2], applies=True)
    assert lab['replies'][0]['historicalReceipt'] == receipt
    for at, avail in ((3_049_999, False), (3_050_000, True), (3_140_000, True), (3_140_001, False), (3_500_000, False)):
        t, r, _, slot, _ = one_dispatch()
        slot['observerTick'] = at
        lab = probe(t,r,applies=avail)
        assert (lab['replies'][0] == UNAVAILABLE) is not avail

    # Same independently trusted dispatch slot and body; vary one actual native mode or authority/clock fact.
    for change in ('realEpoch', 'realPause', 'noBook', 'differentBookHoldings', 'futureBook', 'workingBuy',
                   'cancelPending', 'bookWrongScope', 'bookSource', 'grantRevoked', 'modelOrigin', 'chatOrigin',
                   'actualExpiry', 'seenAtReceiptTie'):
        t,r,c,s,_ = one_dispatch()
        if change == 'realEpoch':
            c['interference'] = 'nativeEpochRebind'
        elif change == 'realPause':
            c['interference'] = 'nativePause'
        elif change == 'noBook':
            c['reconciliation'] = None
        elif change == 'differentBookHoldings':
            c['reconciliation']['state']['heldUnits'] = 2
        elif change == 'futureBook':
            c['reconciliation']['observedAtTick'] = c['previewTick'] + 1
        elif change == 'workingBuy':
            c['openingRevision'] = 1
        elif change == 'cancelPending':
            c.update(openingRevision=1, interference='nativeDrain')
        elif change == 'bookWrongScope':
            c['reconciliation']['scope'] = 'another-book'
        elif change == 'bookSource':
            c['reconciliation']['observerId'] = 'different-observer'
        elif change == 'grantRevoked':
            s['grantCurrent'] = False
        elif change.endswith('Origin'):
            s['provenance'] = change.removesuffix('Origin')
        elif change == 'actualExpiry':
            t['approvals'][0]['expiresAtTick'] = s['observerTick'] = 3_070_000  # still fresh
        elif change == 'seenAtReceiptTie':
            c['previewTick'] = 3_000_000
        v = probe(t,r)
        assert v['replies'] == [UNAVAILABLE] and v['end'] == v['beforeFirstAttempt'], change
        if change == 'realPause':
            assert v['preview'] and v['end']['entryControl'] == 'paused' and v['end']['head'] == preview['body']['opening']['head']
        if change == 'realEpoch':
            assert v['preview'] and v['end']['head']['epoch'] != preview['body']['opening']['head']['epoch']

    for field, value in (('commandId', 'different-command'), ('action', 'pause'), ('mode', 'live'), ('scope','elsewhere'),
                         ('instrument', 'B'), ('side', 'buy'), ('units', 2), ('orderId', 'another-order'),
                         ('previewSha256', '0' * 64), ('confirmationId', 'universal-yes'), ('epoch','old-epoch'),
                         ('revision',1), ('runId','0' * 64), ('snapshotSha256','f' * 64)):
        t,r,_,_,req = one_dispatch()
        if field == 'confirmationId':
            req[field] = value
        elif field in head:
            req['intent']['expectedNative'][field] = value
        else:
            req['intent'][field] = value
        v = probe(t,r)
        assert v['replies'] == [UNAVAILABLE], field

    # After a genuine lost ack, current authority is still required for historical
    # lookup. Stale age, cutoff equality and revocation are isolated one at a time.
    for retry_at, grant, expiry, reply in (
        (3_100_000, True, 3_150_000, 'historicalReceipt'),
        (3_140_000, True, 3_150_000, 'historicalReceipt'),
        (3_140_001, True, 3_150_000, 'unavailable'),
        (3_100_000, True, 3_100_000, 'unavailable'),
        (3_100_000, False, 3_150_000, 'unavailable'),
    ):
        t,r = deepcopy(trust),deepcopy(requests)
        t['approvals'][0]['expiresAtTick'] = expiry
        t['cases'][0]['slots'] = t['cases'][0]['slots'][1:3]
        r['cases'][0]['attempts'] = r['cases'][0]['attempts'][1:3]
        t['cases'][0]['slots'][1].update(observerTick=retry_at, grantCurrent=grant)
        v=probe(t,r,applies=True)
        assert [x['outcome'] for x in v['replies']] == ['unobserved', reply]
        if reply == 'historicalReceipt':
            assert v['replies'][1]['historicalReceipt'] == receipt

    # Full last arm is checked before *any* observed Advance, even opening.
    broken = deepcopy(requests)
    broken['cases'][-1]['attempts'][-1]['request']['intent']['units'] = -1
    probe(trust, broken, invalid=True)
    refused(invoke(FLATTEN, 'rehearse', *FILES[:3], FILES[3], request_path, sha(request_path.read_bytes())))
    broken = deepcopy(requests)
    broken['cases'][-1]['attempts'][-1]['request']['intent']['sneaky'] = 'SECRET'
    probe(trust, broken, invalid=True)
    broken = deepcopy(trust)
    broken['cases'][-1]['slots'][-1]['id'] = broken['cases'][0]['slots'][1]['id']
    probe(broken, requests, invalid=True)
    broken = deepcopy(trust)
    broken['cases'][-1]['previewTick'] = 2_999_999  # before its genuine native r2 observation
    probe(broken, requests, invalid=True)
    broken = deepcopy(trust)
    broken['cases'][0]['slots'][-1]['observerTick'] = 13_999_999  # cannot read r7 before its receipt
    probe(broken, requests, invalid=True)
    changed = work/'changed-tail.jsonl'
    changed.write_bytes(FILES[0].read_bytes() + b'{"unknown":true}\n')
    refused(invoke(FLATTEN,'rehearse',changed,*FILES[1:],PINS[4]))
    refused(invoke(FLATTEN,'rehearse',*FILES[:3],trusted_path,FILES[4],PINS[4]))
    refused(invoke(FLATTEN,'rehearse',*FILES,'0'*64))
    fifo=work/'data-fifo'
    os.mkfifo(fifo)
    for blocked in (fifo, work):
        refused(invoke(FLATTEN,'preview',blocked,*FILES[1:3]))

    REPORT.write_bytes(canonical)


with tempfile.TemporaryDirectory(prefix='flatten-native-', dir=REPORT.resolve().parent) as temporary:
    main(Path(temporary))
print('Synthetic Flatten: exact preview, bound confirmation, real conditional native Advance, and no effect from denied or lost-ack retries.')
