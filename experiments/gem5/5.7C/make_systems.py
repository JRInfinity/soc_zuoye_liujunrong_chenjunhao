from pathlib import Path
import difflib
with open('engineering/systems.diff','x') as f:
    for s in ['direction','activity']:
        src='system_'+s+'.py'
        name='system_'+s+'_c.py'
        old=Path(src).read_text()
        new=old.replace('    parser.add_argument("--cpu0-binary", type=Path)','    parser.add_argument("--cpu0-binary", type=Path)\n    parser.add_argument("--map-core2", action="store_true")').replace('    (out / "mapping.json").write_text','    if args.map_core2:\n        from extra_map import map_second\n        map_second(system,cpus,maps)\n    (out / "mapping.json").write_text').replace('if 8000 <= code < 8080:', 'if 8000 <= code < 8300:').replace('                when=args.dynamic_epoch_ns*1000+j*500000000','                from extra_map import mark_target\n                when,label=mark_target(args.cpu0_binary.name,args.dynamic_epoch_ns,j)').replace("{['compute','stream'][j%2]}","{label}")
        assert 'map_second(system' in new and '{label}' in new and '--map-core2' in new
        compile(new,name,'exec')
        Path(name).write_text(new)
        f.writelines(difflib.unified_diff(old.splitlines(True),new.splitlines(True),src,name))
