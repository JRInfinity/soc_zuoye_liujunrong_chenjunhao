"""5.7A 回传表一致性、配对和指标复算。只读，不启动 gem5。"""
from pathlib import Path
import csv,hashlib,math
if not __debug__:raise RuntimeError('请勿禁用断言')
d=Path(__file__).resolve().parent
def read(f):
    with (d/f).open(encoding='utf-8-sig',newline='') as g:return list(csv.DictReader(g))
def index(f,key='case'):
    rs=read(f)
    out={r[key]:r for r in rs}
    assert len(out)==len(rs)
    return out
idx=read('csv_fingerprints.csv')
assert len(idx)==8
for m in idx:
    f=m['file']; x=read(f)
    assert hashlib.sha256((d/f).read_bytes()).hexdigest()==m['sha256']
    assert len(x)==int(m['rows']) and len(x[0])==int(m['cols'])
cases=index('../5.7A本机核对清单.csv','本机配对键')
s=index('summary.csv'); work=index('work.csv'); att=index('attempts.csv')
assert len(s)==30 and cases.keys()==s.keys()==work.keys()==att.keys()
cmp=index('comparison.csv','input'); sig=index('high_p.csv'); risk=index('risk.csv')
for k,r in s.items():
    assert r['base_case']==cases[k]['配对基准']
    assert att[k]['exit']=='0' and att[k]['attempt']=='attempt-01' and att[k]['selected']=='1'
    assert math.isclose(float(r['cpu0_ratio']),int(r['cpu0_inst'])/int(s[r['base_case']]['cpu0_inst']),abs_tol=1e-8)
    assert math.isclose(float(work[k]['M0_full']),1000*int(work[k]['reads0'])/int(r['cpu0_inst']))
    assert math.isclose(float(work[k]['reads0_per_100us']),int(work[k]['reads0'])/400)
    if k.endswith('-U'): continue
    assert min(float(r['cpu%d_ratio'%i]) for i in range(4))>=.90
    assert r['isp_loss']==r['display_loss']=='0'
    assert int(r['pass40'])==int(int(r['low_slices'])<=40)
    assert sig[k]['high']==sig[k]['exact_one']
    if k.endswith('P40'):assert int(r['gate_windows'])==int(sig[k]['high'])
def count(r):return int(r['npu0_tiles'])+int(r['npu1_tiles'])
ff=pp=rescued=lost=nf=np=0
for k,row in cmp.items():
    a=s[k+'-F40'];b=s[k+'-P40']
    for q,r in [('F',a),('P',b)]:
        assert [row[q+'_pass'],row[q+'_low'],int(row[q+'_tiles'])]==[r['pass40'],r['low_slices'],count(r)]
    x=int(a['pass40']);y=int(b['pass40'])
    ff+=x;pp+=y;rescued+=y and not x;lost+=x and not y
    assert int(b['low_slices'])<int(a['low_slices'])
    if x and y:
        assert k.startswith('HEAVY-')
        nf+=count(a);np+=count(b)
    print(k,a['low_slices'],'->',b['low_slices'],row['classification'])
acc=read('acceptance.csv')[0]
assert [ff,pp,rescued,lost,nf,np]==[int(acc[k]) for k in 'f40_pass p40_pass rescued lost common_f40_tiles common_p40_tiles'.split()]==[2,6,4,0,41688,37571]
print('HEAVY %.4f%%'%(100*(np/nf-1)))
assert all('0'==r['differences'] for r in read('regression.csv')) and len(read('regression.csv'))==6
assert acc['mismatches']==acc['risk_mismatches']=='0' and int(acc['window_rows'])==12000
assert len(risk)==10 and sum(int(x['high_p']) for x in risk.values())==3870
for k,r in risk.items():
    assert k.endswith('F40') and r['high_p']==sig[k]['exact_one']
    assert int(r['high_p'])+int(r['p_not_high'])+int(r['p_missing'])==int(r['pairs'])==395
    for lab in ['new','any']:
        tp,fp,fn,tn=[int(r[f'S_{q}_{lab}']) for q in ['tp','fp','fn','tn']]
        assert tp+fn==int(r['events_'+lab]) and tp+fp+fn+tn==int(r['n_'+lab])
ph=list(csv.reader((d/'phase_rows.txt').read_text(encoding='utf-8-sig').splitlines()))
assert len(ph)==18
for k in (q for q in s if q.startswith('PHASE-')):
    rows={r[1]:r for r in ph if r[0]==k}
    assert sum(int(v[2]) for v in rows.values())==400
    for n,col in [(3,'low_slices'),(12,'gate_windows'),(13,'npu0_tiles'),(14,'npu1_tiles')]:
        assert sum(int(v[n]) for v in rows.values())==int(s[k][col])
    assert rows['compute'][3]==rows['mixed'][3]=='0'
    if k.endswith('P40'):
        assert rows['compute'][2]=='161' and rows['compute'][12]=='156' and rows['stream'][12]=='160'
archive=read('package.csv')[0]
assert archive['crc']==archive['fresh_verify']=='PASS' and archive['sha256'].upper() in (d/'远端复核记录节选.txt').read_text(encoding='utf-8')
print('PASS: 8 hashes, 30 cases, 10 matched inputs, 6 regression rows, phase counts, diagnostic summaries and remote package receipt')


