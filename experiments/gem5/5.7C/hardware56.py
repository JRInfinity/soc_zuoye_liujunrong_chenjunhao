"""Portable evidence check. Uses only accepted configuration, mapping and timestamp records."""
from pathlib import Path
import configparser,re,struct,json,hashlib,csv,sys
from collections import Counter
R=Path(__file__).resolve().parent
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def active(code):
    return [(512,512),(1024,0),(0,1024)][['B','H0','H1'].index(code)]
def check(spec,where):
    c=configparser.ConfigParser(strict=True,interpolation=None)
    c.optionxform=str
    c.read(where/'config.ini',encoding='utf-8')
    def verify(section,**kwargs):
        for k,v in kwargs.items():
            assert c[section][k]==str(v),(where,section,k,c[section].get(k),v)
    verify('system',cache_line_size=64)
    verify('system.clk_domain',clock=1000)
    for i in range(4):
        verify('system.cpu'+str(i),type='BaseO3CPU',clk_domain='system.clk_domain')
        verify(f'system.cpu{i}.dcache',type='Cache',size=65536)
        verify(f'system.cpu{i}.icache',type='Cache',size=16384)
    verify('system.l2cache',type='Cache',size=262144)
    verify('system.membus',type='CoherentXBar')
    verify('system.mem_ctrl.dram',addr_mapping='RoRaBaCoCh',device_rowbuffer_size=1024,devices_per_rank=8,banks_per_rank=8,ranks_per_channel=2,tCL=13750,tRP=13750,tRCD=13750)
    for i in (0,1):
        verify('system.npu'+str(i),type='TileNpu',compute_cycles=256,max_in_flight=8,output_ring_tiles=64)
        verify('system.stream'+str(i),type='StreamDma',fps=spec['hz'],height=1080,buffer_lines=3,phase=0,prefill=50000000)
    verify('system.dma_budget',period_cycles={'U':24,'F42':42}.get(spec['role'],40),real_time='true',dynamic='false')
    meta=json.loads((where/'run.json').read_text(encoding='utf-8'))
    t=int(spec['epoch_ms'])*10**9
    assert meta['roi_start']==t and meta['roi_end']==t+40000000000 and meta['cpu_count']==4 and meta['npu_count']==2 and meta['memory_channels']==1
    assert meta['npu_start_ticks']==([None,None] if spec['role']=='U' else [t-50000000]*2)
    assert max(meta['workbegin_ticks'])<t-50000000
    mm=json.loads((where/'mapping.json').read_text())
    cp=mm['cpu_pages'];np=mm['npu_pages']
    assert mm['cached'] and mm['cpu_va']==0x60000000 and [len(a) for a in np]==[17,17]
    if int(spec['version'])<=2:
        layouts=[tuple(map(int,spec['layout'][1:].split('_')))]
    else:
        codes=spec['layout'].split('-')
        layouts=[active(codes[1]),active(codes[-1])]
        assert mm['second_va']==0x60400000
    assert len(cp)==len(layouts)*1024
    used=cp+np[0]+np[1]
    if spec.get("group")=="dual":
        cp2=mm["cpu2_pages"]
        assert mm["cpu2_cached"] and mm["cpu2_va"]==mm["cpu_va"] and len(cp2)==1024
        assert hashlib.sha256(struct.pack("<1024Q",*cp2)).hexdigest()==mm["cpu2_map_sha256"]
        assert not ({p//8192 for p in used}&{p//8192 for p in cp2}) and all((p//8192)%16==1 for p in cp2)
        used+=cp2
    else:assert "cpu2_pages" not in mm
    assert all(0<=v<512*1024**2 and v%4096==0 for v in used)
    assert len(set(used))==len(used)
    rows=set()
    for pages,(zero,one) in zip([cp[k:k+1024] for k in range(0,len(cp),1024)]+np,layouts+[(17,0),(0,17)],strict=True):
        assert Counter(v//8192%16 for v in pages)==(Counter({j:128 for j in range(8)}) if (zero,one)==(128,128) else Counter({0:zero,1:one}))
        bank_rows={v//8192 for v in pages}
        assert not rows & bank_rows
        rows.update(bank_rows)
    assert hashlib.sha256(struct.pack('<%dQ'%len(cp),*cp)).hexdigest()==mm['cpu_map_sha256']
    with (where/'switches.tsv').open(encoding='utf-8') as fp:
        clocks=list(csv.DictReader(fp,delimiter='\t'))
    for core in ('1','3'):
        marks=[z for z in clocks if z['cpu']==core]
        first=int(spec[f'first{core}_us'])
        times=[0]+list(range(first,40000,500))
        assert [int(z['target_tick']) for z in marks]==[t+u*1000000 for u in times]
        assert all(int(z['actual_tick'])-int(z['target_tick'])==int(z['error_ps'])>=0 for z in marks)
        assert all(z['state']==('stream' if j%2 else 'compute') for j,z in enumerate(marks))
    return mm['cpu_map_sha256']
def main(groups):
    records=read(R/'cases.csv')
    maps={}
    done=0
    for g in groups:
        d=R/'tables'
        lookup={z['case']:z for z in read(d/'summary.csv')}
        for item in records:
            if item['group']!=g:continue
            where=R/lookup[item['case']]['run']
            m=check(item,where)
            key=(item['version'],item['layout'])
            assert maps.setdefault(key,m)==m
            done+=1
    print('PASS configuration, physical pages and guest clocks',groups,done,len(maps))
if __name__=='__main__':main(sys.argv[1] if len(sys.argv)>1 else ['chain','stream','phase','dual'])
