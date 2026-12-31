from offlineD import *
p=Path(sys.argv[1])
scores(keyed(p/'summary.csv'),keyed(p/'low_masks.csv'),[Path('baseline/C.csv.gz'),Path('baseline/B.csv.gz'),p/'windows.csv.gz'])
