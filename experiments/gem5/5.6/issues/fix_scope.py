from pathlib import Path
import difflib,shutil
p=Path('review/audit56.py')
t=Path('issues/reviewer_warm_v1.py').read_text()
assert p.read_text()==t
s=t.replace('            start_bad=int(a["startup_sha256"]!=b["startup_sha256"])','''            # F42 uses 42 cycles from device warmup, other mixed roles use 40.
            # Their periods diverge 50 us before the first measured snapshot.
            pa,pb=(int(ww[0]["period"]) for ww in (x,y))
            require((pa,pb)==tuple(42 if z["role"]=="F42" else 40 for z in (a,b)),inp,"initial periods from controlled traces")
            same_warm=pa==pb
            raw_start_diff=int(a["startup_sha256"]!=b["startup_sha256"])
            if not same_warm:
                require(raw_start_diff and 50000%pa!=50000%pb,inp,"distinct actual pre-ROI clocks")
            start_bad=int(same_warm and raw_start_diff)''')
s=s.replace('                              first_different_action_window=first,matching_action_prefix_windows=kept,','''                              same_warmup=int(same_warm),warm_period_a=pa,warm_period_b=pb,raw_startup_different=raw_start_diff,
                              first_different_action_window=first,matching_action_prefix_windows=kept,''')
assert 'same_warmup=int' in s and 'raw_start_diff=int' in s
for fp in Path('review/output').glob('*.csv'):shutil.copyfile(fp,Path('issues/second_C_review')/fp.name)
Path('issues/review_warm.diff').write_text(''.join(difflib.unified_diff(t.splitlines(True),s.splitlines(True),'before/review/audit56.py','after/review/audit56.py')))
p.write_text(s)
