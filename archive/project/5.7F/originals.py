from verifyE import *
os.chdir(ROOT)
proof()
inventory(True)
transfer()
S=keyed('tables/summary.csv');M=keyed('tables/low_masks.csv')
scores(S,M,['baseline/C.csv.gz','baseline/D.csv.gz','tables/windows.csv.gz'])
compare(S)
from verify_mechanism import validate_actions
validate_actions(S)
print('ORIGINAL FILES VERIFIED')
