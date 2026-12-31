from plan import *
from run import official
from native_support import open_raw
from archive_io import now
X=[]
for c in probes():
    run=official(c)
    assert json.loads((BATCH/'analysis'/c.name/run.name/'audit.json').read_text())['actions']==2
    with open_raw(run,'probe.jsonl') as f:data=[json.loads(x) for x in f]
    with open_raw(run,'openings.jsonl') as f:ev=dict(json.loads(x) for x in f)
    assert data[5]['gate'][5]==25 and data[5]['after_period']==25+c.delta and data[6]['after_period']==25
    assert data[5]['gate'][4]==ev[6][0][0] and data[6]['gate'][4]==ev[7][0][0]
    assert ev[6][1][0]-ev[6][0][0]==(25+c.delta)*1000
    assert ev[7][1][0]-ev[7][0][0]==25000
    X.append([data,ev])
    print(now(),c.name,ev[6][:2],ev[7][:2])
assert X[0][0][:5]==X[1][0][:5]
assert {k:v for k,v in X[0][0][5].items() if k!='after_period'}=={k:v for k,v in X[1][0][5].items() if k!='after_period'}
assert X[0][1][6][0][0]==X[1][1][6][0][0]
print('SMOKE PASS')
