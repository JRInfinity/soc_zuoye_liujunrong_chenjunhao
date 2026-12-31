from plan import *
from run import launch
from concurrent.futures import ThreadPoolExecutor
# Premeasurement only; evidence for common-epoch decision. No formal results.
if __name__=='__main__':
    tests=[Case(s,'fixed40',kind='reference',window_us=1000) for s in ('C-H0','C-H1','C-B','M-H0-B','M-H1-B','M-B-H1')]
    with ThreadPoolExecutor(max_workers=6) as pool:print(list(pool.map(launch,tests)))
