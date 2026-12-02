"""Contained same-host C#/Cairo observation fixture; invoke only with the exact owner harness."""
from pathlib import Path
from fractions import Fraction
import csv
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time

source, trusted_pins, out, witness, app_source, abi = map(Path, sys.argv[1:])
assert all(p.is_absolute() and p == p.resolve(strict=False) for p in (source, trusted_pins, out, witness, app_source, abi))
out.mkdir(mode=0o700)
stage=out/'sealed'
stage.mkdir(mode=0o700)
app=stage/'renderer'
app.mkdir(mode=0o700)
sys.path.insert(0,str(source/'ops'))
from robinhood_observed_chart import normalize

def sha(b):return hashlib.sha256(b).hexdigest()
def canonical(v):return (json.dumps(v, ensure_ascii=True,separators=(',', ':'))+'\n').encode('ascii')
def save(p,b):
    with p.open('xb') as f:f.write(b)
def run(argv,label,env=None,rc=0):
    start=time.monotonic_ns()
    invocation=list(map(str,argv))
    p=subprocess.run(invocation,capture_output=True,timeout=8,env=env)
    for name,b in [('stdout',p.stdout),('stderr',p.stderr),('status',f'{p.returncode}\n'.encode())]:
        save(out/(label+'.'+name),b)
    save(out/(label+'.terminal'),canonical(dict(argv=invocation,actualRc=p.returncode,bothEof=True,
        beginNs=start,endNs=time.monotonic_ns(),stdoutSha256=sha(p.stdout),stderrSha256=sha(p.stderr))))
    assert p.returncode==rc,(label,p.stdout[-1000:],p.stderr[-2000:])
    return p.stdout,p.stderr

pins=trusted_pins.read_bytes()
assert sha(pins)=='ba4ce27ac0d0ea2099e793878098e50dde154bfaa54c656b484bfae00c958e07'
data={}
prefix='fixtures/provider-observed-chart-r1/'
for line in pins.decode('ascii').splitlines():
    digest,name=line.split('  ')
    assert name.startswith(prefix)
    role=name[len(prefix):]
    assert re.fullmatch(r'(?:raw/|plans/)?[a-zA-Z0-9.-]+',role) and role not in data
    value=(source/name).read_bytes()
    assert sha(value)==digest
    data[role]=value
assert len(data)==26
for name,expected,n in [('Egm.Omarchy.Preview.dll','c98c8125efb5b41656d507dbbab2ef36311798e7f0cb5b350547649e4507d7d9',1048064),
                       ('Egm.Snapshot.dll','aeb10bed9b9405f3e3a0b3290184c2342270743e444efd9acfdf3199d88e8711',82944)]:
    p=app_source/name
    assert p.is_file() and p.resolve(strict=True)==p and p.stat().st_nlink==1 and p.stat().st_size==n
    raw=p.read_bytes();assert len(raw)==n and sha(raw)==expected
    save(app/name,raw)
for n in ('view-oracle.tsv','geometry-oracle.tsv'):
    save(stage/n,data[n])

def table(n):return csv.DictReader(data[n].decode().splitlines(),delimiter='\t')
old={}
for row in table('old-inspect-output.tsv'):
    name=row['rawRole']
    rawfile=source/prefix/'raw'/(name+'.json')
    b,e=run(['/usr/bin/python3','-I','-B',source/'ops/inspect_robinhood_quote_fixture.py',rawfile],
        'old-'+name,rc=int(row['exit']))
    assert sha(b)==row['stdoutSha256']
    if row['exit']=='0':
        assert not e
        old[name+'.json']=json.loads(b),sha(b)
assert len(old)==10

cohorts=('a','b','v2','reset','ring','wide','flat')
sealed={}
for n in (*cohorts,'foreign','cross','zero'):
    p=json.loads(data['plans/'+n+'.json'])
    assert tuple(p)==('version','epoch','symbol','terminalMs','attempts')
    samples=[]
    for timepoint,name,pin in p['attempts']:
        if name is None:
            assert pin is None
            samples.append((timepoint,None,None))
        else:
            raw=data['raw/'+name]
            assert sha(raw)==pin
            samples.append((timepoint,raw,pin))
    try:
        proposed=normalize(p["version"],p["symbol"],p["epoch"],p["terminalMs"],tuple(samples))
    except ValueError as err:
        assert n in ('foreign','cross','zero')
        save(out/('python-refused-'+n),canonical(dict(outcome='refusedBeforeWire',reason=str(err))))
        continue
    assert n in cohorts
    expected=[]
    for idx,(t,name,pin) in enumerate(p['attempts'],1):
        q=None
        if name is not None:
            inspected,inspection=old[name]
            assert inspected['fixtureSha256']==pin and inspected['symbol']=='BTC-USD'
            assert inspected['apiVersion']==p['version'] and inspected['sourceEventAtUtc'] is None and inspected['sourceSequence'] is None
            assert inspected['receivedAtUtc'] is None and inspected['marketStatus']=='unknown'
            assert inspected['orderable'] is False and inspected['replayEligible'] is False
            q={'rawSha256':pin,'inspectionSha256':inspection,'bid':inspected['bid'],'ask':inspected['ask'],
                'unverifiedTimestamp':inspected['providerTimestampRaw']}
        expected.append({'slot':idx,'elapsedMs':t,'price':q})
    authentic=canonical({'schemaVersion':1,'profile':'robinhoodCryptoFixtureShape','version':p['version'],
        'symbol':p['symbol'],'epoch':p['epoch'],'priceBasis':
        'v1MarketMakerSpreadIncluded' if p['version']=='v1' else 'v2PartnerExchangeBeforeFees',
        'terminalMs':p['terminalMs'],'attempts':expected})
    assert proposed==authentic,(n,sha(proposed),sha(authentic))
    save(stage/(n+'.wire'),proposed)
    # Independently rebuilt from old physical inspector results and fixed sidecar, not self-pinned.
    save(stage/(n+'.pin'),(sha(authentic)+'\n').encode('ascii'))
    sealed[n]=expected
assert tuple(sealed)==cohorts
seed=data['raw/v1-seed.json']
for count,params in enumerate(
    [('v1','BTC-USD','alpha',800,((100,seed,'0'*64),)),
     ('v1','BTC-USD','alpha',800,((100,None,'0'*64),)),
     ('v1','BTC-USD','alpha',800,((100,None,None),(100,seed,sha(seed)))),
     ('v1','BTC-USD','alpha',800,((False,seed,sha(seed)),)),
     ('v1','BTC-USD','alpha',800,tuple((i,None,None) for i in range(97))),
     ('live','BTC-USD','alpha',800,((100,None,None),)),
     ('v1','ETH-USD','alpha',800,((100,None,None),))],1):
    try:normalize(*params)
    except ValueError as er:save(out/f'python-semantic-refused-{count}',str(er).encode('ascii')+b'\n')
    else:raise AssertionError("ineligible Python cohort returned bytes")

host=environment=os.environ.copy()
host.pop('DISPLAY',None);host.pop('WAYLAND_SOCKET',None)
host['XDG_RUNTIME_DIR']=str(out);host['HOME']=str(out)
host['WAYLAND_DISPLAY']='controlled-fixture';host['LD_LIBRARY_PATH']=str(abi)
typed,err=run(['dotnet',witness,stage,'typed'],'typed',host)
assert not err
typed=json.loads(typed)
assert typed==dict(localOnly=True,fictional=True,observedModelRows=27,literalGeometry=11,equalPrefixes=1500,
                   internallyRefused=24,incorrectlyRounded=0,epochResetCleared=True,nativeEngineCalls=0),typed
cases={
 'waiting':('a',99,'Waiting for the fixture',0), 'one':('a',100,'Observed in the fixture',1),
 'v1gap':('a',700,'latest fixture attempt had no observation',2), 'v1three':('a',900,'Observed in the fixture',3),
 'v2gap':('v2',600,'latest fixture attempt had no observation',2),
 'expired':('v2',1300,'outside the fixture display age',3), 'ended':('v2',1500,'Fixture ended',3),
 'flat':('flat',100,'Observed in the fixture',1)
}
def hex_text(s):return bytes.fromhex(s.split(':',1)[1]).decode('utf-8','strict')
markers=0
for palette in ('light','dark'):
    environment=dict(host,EGM_TEST_STYLE=palette)
    for label,(cohort,cut,message,n) in cases.items():
        b,e=run(['dotnet',witness,stage,label],palette+'-'+label,environment)
        assert not e
        lines=b.decode().splitlines()
        assert lines[0]=='fixture-gtk-init'
        assert [hex_text(x) for x in lines if x.startswith('title:')]==['EGM | Fixture observations only']
        assert [hex_text(x) for x in lines if x.startswith('menu:')]==['Views','Fixture observations']
        caption,=[hex_text(x) for x in lines if x.startswith('caption:')]
        assert f'Fixture scheduled local elapsed: {cut} ms, not source clock.' in caption and message in caption
        assert caption.startswith('FICTIONAL · Robinhood Crypto response shape · BTC-USD\n')
        assert caption.endswith('No live data or paper authority.')
        observed=label in ('one','v1three','flat')
        assert ('No selected fixture observation.' in caption) is not observed
        assert ('Selected fixture bid ' in caption) is observed
        if label=='one': assert '101.012345678901234567 / ask 101.0400' in caption and '2026-01-05T14:30:00.000000123Z' in caption
        if label=='flat': assert '100.00 / ask 100.00' in caption and 'Source timestamp absent' in caption
        data=[tuple(map(float,x.split(':')[1:])) for x in lines if x.startswith('marker:')]
        assert len(data)==2*n
        if n:
            assert lines[-1]==f'witness:{palette}:1:1:1:2:{2*n}:{n+1}:{n}:1:1:0'
            scheduled=[r for r in sealed[cohort] if r['elapsedMs']<=cut][-60:]
            records=[r for r in scheduled if r['price']]
            assert len(records)==n
            lo=min(Fraction(r['price']['bid']) for r in records)
            hi=max(Fraction(r['price']['ask']) for r in records)
            extent=scheduled[-1]['elapsedMs']-scheduled[0]['elapsedMs']
            wanted=[]
            for side,radius in (('bid',2.5),('ask',4.5)):
                for r in records:
                    x=Fraction(1,2) if not extent else Fraction(r['elapsedMs']-scheduled[0]['elapsedMs'],extent)
                    y=Fraction(1,2) if lo==hi else (hi-Fraction(r['price'][side]))/(hi-lo)
                    wanted.append((12+336*x,12+216*y,radius))
            assert all(all(math.isclose(num,float(ref),rel_tol=0,abs_tol=1e-8) for num,ref in zip(p,w))
                       for p,w in zip(data,wanted,strict=True)),(label,data,wanted)
        else:
            assert lines[-1]==f'witness:{palette}:0:0:0:0:0:0:0:0:1:0'
        markers+=len(data)
b,e=run(['dotnet',witness,stage,'unsupported'],'refused-gtk',dict(host,EGM_TEST_STYLE='light'),rc=4)
assert not b and e==b'Fixture observation refused before renderer.\n'
summary=dict(rendererChildren=16,syntheticPalettes=2,actualCairoChartChildren=14,geometryMarkers=markers,
    plotAxisStrokeOnly=True,nativeEdgeCalls=0,model=typed,oldRawInspectorRows=12,
    fixtureOnly=True,shippingRoute=False)
save(out/'summary.json',canonical(summary))
print(canonical(summary).decode(),end='')
