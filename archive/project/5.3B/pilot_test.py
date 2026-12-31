from verify import *
if __name__=='__main__':
    p='checkpoints/audit-27/partial-'
    rows=bycase(p+'summary.csv')
    meta={c:dict(attempt=Path(v['run']).name,path=v['run'],exit='0',selected='1') for c,v in rows.items()}
    score(rows,meta,bycase('review/independent.csv'),bycase(p+'low_masks.csv'))
