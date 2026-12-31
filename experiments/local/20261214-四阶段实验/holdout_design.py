"""Fixed timing derivation for independent checks of the held-out test matrix."""
from fractions import Fraction
from itertools import product
from auditlib import read,write

TICKS=10**12
DISPLAY_DELAY=50_000_000
ROW_BYTES=1920*3
LINES=1080
PACKETS_PER_LINE=ROW_BYTES//64


def row_period(hz):
    return Fraction(TICKS,hz*LINES)


def phase_ticks(hz,phase):
    period=row_period(hz)
    if phase=="original":return 0
    separation={'half':Fraction(1,2),'quarter':Fraction(1,4),'align':0}[phase]
    return round((DISPLAY_DELAY-period*separation)%period)


def nearest(hz,phase):
    period=row_period(hz)
    late=(DISPLAY_DELAY-phase_ticks(hz,phase))%period
    return min(late,period-late)


def period_cap(hz):
    return min(96,4*(10**9//(4*2*PACKETS_PER_LINE*LINES*hz)))


def deadlines(hz,phase,stream,us=34_000,skip_us=0):
    # event i>=1 at epoch + ceil(i*T). Count exactly in (start, end].
    assert stream in ("isp","display")
    epoch=DISPLAY_DELAY if stream=="display" else phase_ticks(hz,phase)
    start=DISPLAY_DELAY+skip_us*10**6
    end=start+us*10**6
    count=lambda tick: max(0,((tick-epoch)*hz*LINES)//TICKS)
    return count(end)-count(start)


def generate():
    assert [phase_ticks(75,x) for x in ('original','align','half','quarter')]==[0,617284,6790123,9876543]
    assert phase_ticks(90,'quarter')==6275720
    assert [period_cap(h) for h in (75,90,105,120)]==[68,56,48,40]
    for r in read("reference/phase_matched.csv"):
        f,ph=int(r['fps']),r['phase']
        assert int(r['isp_delay_ticks'])==phase_ticks(f,ph)
        assert int(r['cap'])==period_cap(f)
        for device in ('isp','display'):
            assert int(r[device+'_raster_lines'])==deadlines(f,ph,device)
        assert abs(int(r['nearest_min_ticks'])-nearest(f,ph))<=1
        assert abs(int(r['nearest_max_ticks'])-nearest(f,ph))<=1
    table=[]
    for hz in (75,90,105,120):
        phase='quarter' if hz<100 else 'original'
        seeds=[1,2,3] if hz<100 else [0] # labels are ordinal; 0 means the original program
        for seed,pol,confirm in product(seeds,('rt','guard1024'),(1,2)):
            table.append(dict(group='unseen' if seed else 'regression',seed_index=seed,fps=hz,
                              cycles=256 if seed else 16,phase=phase,isp_delay_ps=phase_ticks(hz,phase),
                              display_delay_ps=DISPLAY_DELAY,line_period_ps=round(float(row_period(hz)),6),
                              nearest_ps=round(float(nearest(hz,phase)),6),cap=period_cap(hz),
                              policy=pol,confirm=confirm,slices=340,
                              isp_deadlines=deadlines(hz,phase,'isp'),display_deadlines=deadlines(hz,phase,'display')))
    assert len(table)==32
    assert {(r['fps'],r['isp_deadlines'],r['display_deadlines']) for r in table}=={
        (75,2754,2754),(90,3305,3304),(105,3856,3855),(120,4406,4406)}
    write('s4a_design.csv',table)
    return table

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    print(len(generate()),'conditions')
