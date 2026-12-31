from pathlib import Path
from native_support import csv_rows,table
from plan import *
from archive_io import now,digest
from run import official
def verify_dev():
    assert Path('PROTOCOL.md').is_file()
    for stage,n in [('A',24),('B',8)]:
        rs=csv_rows(Path('stages')/stage/'crosscheck.csv')
        assert len(rs)==n and all(row['errors']=='0' and row['windows']=='400' for row in rs)
    proof=[]
    for c in probes():
        p=official(c)
        info=json.loads((BATCH/'analysis'/c.name/p.name/'audit.json').read_text())
        clk=list(csv.DictReader(open(p/'switches.tsv'),delimiter='\t'))
        assert len(clk)==info['switch_count'] and all(int(x['actual_tick'])-int(x['target_tick'])==int(x['error_ps']) for x in clk)
        first=[next(x for x in clk if x['cpu']==str(i) and x['state']=='stream') for i in (1,3)]
        assert [int(x['target_tick']) for x in first]==[c.epoch_ms*10**9+v*10**6 for v in (c.first1_us,c.first3_us)]
        assert info['pulses'] and info['intervals_checked']==c.window_us//100 and info['native_memory_segments']==c.window_us//100
        assert not info['max_opportunity_error']
        proof.append(dict(case=c.name,epoch=c.epoch_ms,hz=c.hz,slices=c.window_us//100,marks=len(clk),first1=c.first1_us,first3=c.first3_us,error1_ps=first[0]['error_ps'],error3_ps=first[1]['error_ps'],isp=info['isp_due'],display=info['display_due'],pulses=info['pulses'],gate=info['gate_windows'],slots=info['slots'],max_error_slots=info['max_opportunity_error'],command_sha256=digest(p/'command.txt')[1]))
    table(BATCH/'timing_checks.csv',proof)
    print(now(),'2 development timing checks passed; 32 cases double checked')
if __name__=='__main__':verify_dev()
