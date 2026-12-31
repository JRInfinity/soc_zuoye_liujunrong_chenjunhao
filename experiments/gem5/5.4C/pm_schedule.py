"""Count-only input, lexicographically first minimum L1-cost legal placement."""
def make(n):
    assert 0<=n<=40
    states={0:(0,())}
    for i in range(n):
        l=6+i*395//n;r=6+(i+1)*395//n
        preferred=l+(r-l)*[1,5,2,4,3,0][i%6]//6
        nxt={}
        for j in range(l,r):
            options=[(cost+abs(j-preferred),path+(j,)) for last,(cost,path) in states.items() if last+5<=j and (j-6)//10>(last-6)//10]
            if options:nxt[j]=min(options)
        assert nxt
        states=nxt
    return list(min(states.values())[1])
def lock(c,n):
    import json,hashlib
    from plan import pm_path
    from archive_io import now
    f=pm_path(c)
    doc=dict(source=c.name.replace('-pm','-ps'),case=c.name,n=n,windows=make(n))
    if f.exists():
        data=json.loads(f.read_text());del data['at']
        assert doc==data
    else:
        with f.open('x') as s:json.dump(dict(**doc,at=now()),s,indent=2)
    h=hashlib.sha256(f.read_bytes()).hexdigest()+'  pm/'+f.name+'\n'
    path=f.with_suffix('.sha256')
    if not path.exists():
        with path.open('x') as s:s.write(h)
    assert path.read_text()==h
    return h
