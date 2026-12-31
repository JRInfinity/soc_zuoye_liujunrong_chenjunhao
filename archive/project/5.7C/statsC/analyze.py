#!/usr/bin/env python3
"""Offline descriptive analysis of 5.7C; only accepted input CSVs are authoritative."""
import argparse,csv,gzip,html,collections,pathlib
from fractions import Fraction

ROLES=('U','F40','P40','P12','Boost','Joint')
def rows(p):
    op=gzip.open if str(p).endswith('.gz') else open
    with op(p,'rt',encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def out(path,data,fields):
    with open(path,'w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n',extrasaction='ignore'); w.writeheader(); w.writerows(data)
def integer(x): return int(x)
def fnum(x):
    try: return float(Fraction(x))
    except (ValueError,ZeroDivisionError,TypeError): return None
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--windows',required=True); ap.add_argument('--summary',required=True); ap.add_argument('--cases',required=True); ap.add_argument('--out',required=True); ap.add_argument('--label',required=True,help='必须标注数据来源，例如 旧数据测试 或 5.7C 正式'); a=ap.parse_args()
    dest=pathlib.Path(a.out); dest.mkdir(parents=True,exist_ok=True)
    cases=rows(a.cases); sums=rows(a.summary); wins=rows(a.windows)
    bycase={r['case']:r for r in cases}; assert len(bycase)==len(cases),'cases中case重复'
    sm={r['case']:r for r in sums}; assert len(sm)==len(sums),'summary中case重复'
    W=collections.defaultdict(list)
    for r in wins:
        if r['case'] in bycase: W[r['case']].append(r)
    groups=collections.defaultdict(dict)
    for c in cases:
        if c.get('kind','main') not in ('main',''): continue
        if c['role'] not in ROLES: continue
        k=c['input']; assert c['role'] not in groups[k],f'{k} 角色重复'; groups[k][c['role']]=c
    problems=[]; paired=[]; perwin=[]; detail=[]
    for name,roles in groups.items():
        if set(roles)!=set(ROLES): problems.append(f'{name}:角色不完整 {sorted(roles)}'); continue
        for role,c in roles.items():
            case=c['case']; ww=W[case]; ww.sort(key=lambda x:int(x['slice']))
            if case not in sm or len(ww)!=400 or [int(x['slice']) for x in ww]!=list(range(1,401)): problems.append(f'{case}:缺summary或400段不完整'); continue
            if role=='U': continue
            base=W[roles['U']['case']]; base.sort(key=lambda x:int(x['slice']))
            if len(base)!=400: problems.append(f'{case}:基准不完整'); continue
            low=[]; counts=[0]*4
            for x,b in zip(ww,base):
                mask=0
                for i in range(4):
                    ii=integer(x[f'cpu{i}_inst']); cc=integer(x[f'cpu{i}_cycles']); bi=integer(b[f'cpu{i}_inst']); bc=integer(b[f'cpu{i}_cycles'])
                    if not cc or not bc or not bi: problems.append(f'{case}: {x["slice"]} 核{i}分母为0'); continue
                    if 10*ii*bc<9*bi*cc: mask|=1<<i; counts[i]+=1
                low.append(mask)
                perwin.append(dict(case=case,input=name,role=role,slice=x['slice'],low_mask=format(mask,'x'),width=x.get('width',''),gate=x.get('gate',''),tiles0=x.get('tiles0',''),tiles1=x.get('tiles1',''),cpu0_state=x.get('cpu0_state',''),matched=x.get('matched',''),dense=x.get('dense',''),quiet=x.get('quiet',''),P=x.get('P',''),R00=x.get('R00',''),R01=x.get('R01',''),R20=x.get('R20',''),R21=x.get('R21',''),p_mask=x.get('p_mask',''),cpu0_targets=x.get('cpu0_targets',''),cpu2_targets=x.get('cpu2_targets','')))
            reported=sm[case]
            if sum(bool(v) for v in low)!=integer(reported['low_slices']): problems.append(f'{case}:低段与summary不符')
            for i in range(4):
                for field in ('inst','cycles'):
                    if sum(integer(x[f'cpu{i}_{field}']) for x in ww)!=integer(reported[f'cpu{i}_{field}']): problems.append(f'{case}:核{i} {field}分段和不符')
            base_sm=sm[roles['U']['case']]; cpu_ok=all(10*integer(reported[f'cpu{i}_inst'])*integer(base_sm[f'cpu{i}_cycles'])>=9*integer(base_sm[f'cpu{i}_inst'])*integer(reported[f'cpu{i}_cycles']) for i in range(4))
            passed=cpu_ok and sum(bool(v) for v in low)<=40 and integer(reported['isp_loss'])==0 and integer(reported['display_loss'])==0
            if str(int(passed))!=reported.get('pass40',''): problems.append(f'{case}:联合验收与summary不符')
            detail.append(dict(case=case,input=name,group=c.get('group',''),program=c.get('program',''),bank=c.get('bank',''),hz=c.get('hz',''),role=role,low_slices=sum(bool(v) for v in low),low_mask=''.join(format(v,'x') for v in low),pass40=int(passed),tiles0=reported['npu0_tiles'],tiles1=reported['npu1_tiles'],max_gap0_us=reported.get('max_gap0_us',''),max_gap1_us=reported.get('max_gap1_us','')))
    d={r['case']:r for r in detail}
    for name,roles in groups.items():
        if 'Joint' not in roles or roles['Joint']['case'] not in d: continue
        joint=d[roles['Joint']['case']]
        for role in ('P12','Boost','P40','F40'):
            if role not in roles or roles[role]['case'] not in d: continue
            ref=d[roles[role]['case']]; jt=integer(joint['tiles0'])+integer(joint['tiles1']); rt=integer(ref['tiles0'])+integer(ref['tiles1']); both=integer(joint['pass40']) and integer(ref['pass40'])
            paired.append(dict(input=name,group=joint['group'],program=joint['program'],bank=joint['bank'],hz=joint['hz'],reference=role,joint_case=joint['case'],reference_case=ref['case'],joint_pass=joint['pass40'],reference_pass=ref['pass40'],joint_low=joint['low_slices'],reference_low=ref['low_slices'],joint_tiles0=joint['tiles0'],joint_tiles1=joint['tiles1'],reference_tiles0=ref['tiles0'],reference_tiles1=ref['tiles1'],joint_gap0=joint['max_gap0_us'],joint_gap1=joint['max_gap1_us'],reference_gap0=ref['max_gap0_us'],reference_gap1=ref['max_gap1_us'],tiles_delta=jt-rt,throughput_pct=f'{100*(jt-rt)/rt:.8f}' if both and rt else ''))
    fields=['case','input','group','program','bank','hz','role','low_slices','low_mask','pass40','tiles0','tiles1','max_gap0_us','max_gap1_us']
    out(dest/'per_case.csv',detail,fields); out(dest/'paired.csv',paired,['input','group','program','bank','hz','reference','joint_case','reference_case','joint_pass','reference_pass','joint_low','reference_low','joint_tiles0','joint_tiles1','reference_tiles0','reference_tiles1','joint_gap0','joint_gap1','reference_gap0','reference_gap1','tiles_delta','throughput_pct']); out(dest/'per_window.csv',perwin,['case','input','role','slice','low_mask','width','gate','tiles0','tiles1','cpu0_state','matched','dense','quiet','P','R00','R01','R20','R21','p_mask','cpu0_targets','cpu2_targets'])
    agg=[]
    for key in sorted(set((x['group'],x['reference']) for x in paired)):
        rr=[x for x in paired if (x['group'],x['reference'])==key]; agg.append(dict(group=key[0],reference=key[1],inputs=len(rr),joint_pass=sum(integer(x['joint_pass']) for x in rr),reference_pass=sum(integer(x['reference_pass']) for x in rr),both_pass=sum(integer(x['joint_pass']) and integer(x['reference_pass']) for x in rr),joint_only=sum(integer(x['joint_pass']) and not integer(x['reference_pass']) for x in rr),reference_only=sum(not integer(x['joint_pass']) and integer(x['reference_pass']) for x in rr)))
    out(dest/'coverage.csv',agg,['group','reference','inputs','joint_pass','reference_pass','both_pass','joint_only','reference_only'])
    # Readable SVG: fixed selection is first phase and dual input in cases order, not performance based.
    for group in ('phase','dual'):
        sel=next((n for n,r in groups.items() if 'Joint' in r and r['Joint'].get('group','').lower()==group and r['Joint']['case'] in d),None)
        if not sel: continue
        case=groups[sel]['Joint']['case']; ww=sorted(W[case],key=lambda x:int(x['slice'])); px=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="300" viewBox="0 0 1100 300"><rect width="100%" height="100%" fill="white"/><g font-family="sans-serif" font-size="15"><text x="30" y="25">{html.escape(a.label)}：{html.escape(sel)} Joint，100μs 实测分段</text><text x="30" y="65">门控宽度（μs）</text><text x="30" y="135">低速核位图</text><text x="30" y="205">NPU 每窗完成块</text><text x="30" y="280">时间（ms）：0</text><text x="1000" y="280">40</text>']
        for x in ww:
            idx=int(x['slice'])-1; xx=180+idx*2.2; width=fnum(x.get('width','')); m=int(next(z['low_mask'] for z in perwin if z['case']==case and int(z['slice'])==idx+1),16)
            if width is not None: px.append(f'<rect x="{xx:.1f}" y="{105-width*3:.1f}" width="2.2" height="{width*3:.1f}" fill="#2679b5"/>')
            if m: px.append(f'<rect x="{xx:.1f}" y="145" width="2.2" height="15" fill="#c33"/>')
            for key,col,base in [('tiles0','#328b56',245),('tiles1','#e69c38',260)]:
                value=fnum(x.get(key,''));
                if value is not None and value>0: px.append(f'<rect x="{xx:.1f}" y="{base-min(value,12):.1f}" width="2.2" height="{min(value,12):.1f}" fill="{col}"/>')
        px.append('<text x="700" y="205" fill="#328b56">NPU0</text><text x="800" y="205" fill="#e69c38">NPU1</text></g></svg>'); (dest/(group+'_timeline.svg')).write_text(''.join(px),encoding='utf-8')
    (dest/'audit.txt').write_text(f'来源标识: {a.label}\n输入数: {len(groups)}\n有效混跑数: {len(detail)}\n配对数: {len(paired)}\n问题数: {len(problems)}\n'+'\n'.join(problems)+'\n',encoding='utf-8')
    if problems: raise SystemExit('发现审核问题，见 audit.txt；不得将输出视为已验收。')
if __name__=='__main__': main()
