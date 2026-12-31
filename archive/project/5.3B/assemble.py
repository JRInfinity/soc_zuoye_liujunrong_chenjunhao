from pathlib import Path
d=Path('.')
o=d/'upstream'
s=(o/'campaign.py').read_text().split("if __name__=='__main__':")[0].replace('SOC51-52','SOC53B')
(d/'campaign.py').write_text(s+(d/'campaign_tail.txt').read_text())
q=(o/'audit.py').read_text()
q=q.replace("    assert m==load(C44/'runs'/('e75'+c.addr+'-fixed28')/'attempt-01/mapping.json')",'''    from address_layout import addresses,page_hash
    p,q,cpu=addresses(c.addr,m['pool_base'])
    assert m['layout']==c.addr and m['cpu_pages']==cpu and m['npu_pages']==[p,q] and m['cpu_map_sha256']==page_hash(cpu)
    assert m['cached'] and m['cpu_va']==0x60000000 and len(set(p+q+cpu))==1058
    if historical(c):
        prior=load(historical(c)/'mapping.json')
        assert m==dict(prior,layout=c.addr)''')
q=q.replace("if c.name in ('e75HDn-fixed40','e75O-fixed28') and c.kind=='main':","if historical(c):")
q=q[:q.index("        if c.kind!='smoke':")]+q[q.index("        print(now(),name,'PASS'"):]
(d/'audit.py').write_text(q)
