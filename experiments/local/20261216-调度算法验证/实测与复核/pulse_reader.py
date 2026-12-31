"""Offline lookup for one 10 ms experiment at a time. Combines only identical measured windows."""
import json
from checks import *
from layouts import LAYOUTS
from sources import ARMS,sign
from fractions import Fraction

def pulse_data():
    old=load('43B/observations.csv')
    orig=indexed(old,'input','t','w','cpu')
    tens=[('原始地址','43B',orig,('D','V'))]
    a=(IN/'44A/paired.csv').is_file()
    b=(IN/'44B/paired.csv').is_file()
    if a:
        added=indexed(load('44A/paired.csv'),'input','t','w','cpu')
        require(added.keys()==orig.keys())
        tens=[('原始地址','44A',added,('D','V'))]
    if b:
        addr=indexed([dict(r,w='100') for r in load('44B/paired.csv')],'layout','t','w','cpu')
        tens.append(('地址互换','44B',addr,LAYOUTS))
    all_data={}
    for title,stage,db,order in tens:
        exposure={};bank={};residues={}
        if stage!='43B':
            for z in load(stage+'/dose.csv'):
                key=z.get('input') or z.get('layout')
                item=exposure.setdefault((key,z['t']),{})
                arm=z['arm'].lower()
                residues.setdefault((key,z['t']),{})[arm]=int(z['residual'])
                require(arm not in item)
                item[arm]=[int(z[field]) for field in ('n0','n1','video','forced_idle','natural_idle','replaced','slots')]
                require(item[arm][6]==sum(item[arm][:5]))
            for z in load(stage+'/service.csv'):
                if z['src'] not in ('c0','c1','c2','c3') or z['rw']!='R':continue
                vals=[int(z[f]) for f in ('total','hit','closed','conflict','wait_select_ps','wait_cmd_ps')]
                require(vals[0]==sum(vals[1:4])>0)
                key=(z['input'],z['t'])
                counts=bank.setdefault(key,{}).setdefault(z['arm'],[None]*4)
                i=int(z['src'][1]);require(counts[i] is None)
                counts[i]=vals
        for name in order:
            periods={}
            for t,w in sorted({(t,w) for i,t,w,c in db if i==name},key=lambda e:tuple(map(int,e))):
                ds=exposure.get((name,t),{}) if w=='100' else {}
                if stage!='43B' and w=='100':
                    require(set(ds)==set(ARMS if stage=='44A' else ('a','b0','b1','b01')),stage,name,t)
                cpus=[]
                for c in '0123':
                    key=name,t,w,c
                    item=db[key]
                    if stage!='44B':
                        o=orig[key]
                        frame=dict(pre=int(o['b0']),u=int(o['u1']),a=int(o['a1']),b01=int(o['b1']))
                        require(o['a0']==o['b0'])
                        if stage=='44A':
                            require(all(int(item[f])==frame[f] for f in ('u','a','b01')))
                            frame.update({f:int(item[f]) for f in ('b0','b1','r0','r1')})
                    else:frame={f:int(item[f]) for f in ('u','a','b0','b1','b01')}
                    require(min(frame.values())>=0 and frame['u']>0)
                    if 'b0' in frame:
                        for prefix in (('b','r') if 'r0' in frame else ('b',)):
                            x,y=frame[prefix+'0'],frame[prefix+'1']
                            frame['direction_'+prefix]=sign(Fraction(x-y,frame['u']))
                    cpus.append(frame)
                dr=bank.get((name,t),{}) if ds else {}
                g=residues.get((name,t),{}) if ds else {}
                require(ds.keys()==dr.keys()==g.keys())
                periods.setdefault(t,{})[w]=dict(counts=cpus,service=ds,reads=dr,residual=g)
            require(len(periods)==(2 if stage=='44B' else 12))
            all_data[name]=dict(stage=stage,title=title,entries=periods)
    return all_data

def build():
    d=pulse_data()
    tpl=(HERE/'inputs/pulse.html').read_text(encoding='utf-8-sig')
    require(tpl.count('__OBSERVATIONS__')==1)
    j=json.dumps(d,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('<','\\u003c')
    output=tpl.replace('__OBSERVATIONS__',j).replace('\r\n','\n')
    n=sum(len(obj) for r in d.values() for obj in r['entries'].values())
    require(n in (72,96))
    (HERE/'单次干预对照.html').write_bytes(output.encode('utf-8'))
    print('Single pulse tables',len(d),'inputs',n,'windows',4*n,'core observations')
if __name__=='__main__':build()
