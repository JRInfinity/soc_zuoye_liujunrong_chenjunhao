from offlineE import *
print('Files from source copies',hashed('baseline/proof.sha256'))
s=keyed('baseline/reference_summary.csv')
assert len(s)==256
for x in read('references.csv'):
    b=Path('baseline/proof')/x['case']
    assert sha(b/'receipt.json')==x['receipt'] and sha(b/'command.txt')==x['command']
scores(s,keyed('baseline/reference_masks.csv'),['baseline/C.csv.gz','baseline/D.csv.gz'])
