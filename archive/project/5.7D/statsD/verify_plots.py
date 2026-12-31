#!/usr/bin/env python3
"""Independent basic audit of source CSV and generated SVG documents."""
import argparse, csv, xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

def main():
    a=argparse.ArgumentParser(); a.add_argument('--summary',type=Path,required=True); a.add_argument('--out',type=Path,required=True)
    z=a.parse_args()
    with z.summary.open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
    roles={'F40','P40','P12','BOOST','JOINT','ZERO12','ZERO20','P16','P20'}
    chosen=[r for r in rows if r['role'].upper() in roles and 'HEAVY' not in r['input'].upper()]
    keys=[(r['input'],r['role'].upper()) for r in chosen]
    assert len(keys)==len(set(keys)), '重复输入/角色'
    for r in chosen:
        assert int(r['npu0_tiles'])+int(r['npu1_tiles'])==int(r['tiles']), r['case']
        assert 0<=int(r['low_slices'])<=400 and r['pass40'] in ('0','1'),r['case']
    ns={'s':'http://www.w3.org/2000/svg'}
    f1=ET.parse(z.out/'01_低窗与完成量.svg').getroot()
    f2=ET.parse(z.out/'02_逐输入门槛.svg').getroot()
    f3=ET.parse(z.out/'03_困难点分设备.svg').getroot()
    # One circle per measured point plus one legend symbol per observed role.
    nroles=len(set(r['role'].upper() for r in chosen))
    assert len(f1.findall('.//s:circle',ns))==len(chosen)+nroles
    alltext=[x.text for x in f2.findall('.//s:text',ns)]
    for inp in sorted(set(r['input'] for r in chosen)): assert inp in alltext,inp
    hard=['V2-H1-75','V2-H1-90','I48-H0-XV2-75','V2-H0-XI48-75','V2-H0-XI48-90']
    text3=[x.text for x in f3.findall('.//s:text',ns)]
    for i in hard: assert i in text3,i
    assert all(not e.tag.endswith('script') for root in (f1,f2,f3) for e in root.iter())
    print('PASS: 唯一键、NPU完成数守恒、低窗范围、3份SVG XML及点数、输入与困难点；输入数=',len(set(r['input'] for r in chosen)),'角色行数=',len(chosen))
    print('角色计数:',dict(Counter(r['role'] for r in chosen)))
    print('说明：此检查不重新计算统计、验收或确认原始仿真。')
if __name__=='__main__': main()
