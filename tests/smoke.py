# Smoke test: feed synthetic candle lines, check one well-formed decision per line and determinism.
import json, subprocess, sys
def run(lines):
    p=subprocess.run([sys.executable,'main.py'],input='\n'.join(lines)+'\n',capture_output=True,text=True)
    assert p.returncode==0, p.stderr
    return p.stdout.strip().split('\n')
lines=[]
t0=1796084100000
for i in range(288):
    for j,a in enumerate(['ETH','SOL','RAY']):
        base=[28000000000000,1200000000000,22000000000][j]
        c=int(base*(1+0.0004*i))
        lines.append(json.dumps({"asset":a,"t":t0+i*900000,"open":str(c),"high":str(c),"low":str(c),"close":str(c),"volume":"0"},separators=(',',':')))
out=run(lines)
assert len(out)==len(lines), (len(out),len(lines))
for x in out:
    d=json.loads(x)
    assert d['action'] in ('hold','buy','sell')
    if d['action']!='hold': assert 20<=d['pct']<=100
assert run(lines)==out, 'not deterministic'
print('smoke ok', len(out), 'decisions')
