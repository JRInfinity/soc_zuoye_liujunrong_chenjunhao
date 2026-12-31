"""Read-only rehearsal of the repeat command. Never launches a simulator."""
from plan import *
from run import official
from archive_io import digest
from verify import inspect_ports
import sys,ast,csv
def check():
    part='--partial' in sys.argv
    for f in BATCH.glob('*.py'):
        ast.parse(f.read_text(encoding='utf-8'),str(f))
    total=0
    for c in all_cases():
        run=official(c)
        if part and not run:continue
        status=json.loads((run/'receipt.json').read_text())
        old=status['argv']
        assert old==arguments(c,Path(status['cwd'])),c.name
        assert Path(old[2]).read_bytes()==(run/'system_used.py').read_bytes()
        inspect_ports(run,old)
        fresh=arguments(c,ROOT/'runs'/'uncreated'/c.name)
        assert old[0]==fresh[0] and old[1]!=fresh[1] and old[2:]==fresh[2:]
        total+=1
    if not part:
        for file in ['run_inputs.csv','replay_dependencies.csv']:
            for item in csv.DictReader((BATCH/file).open()):
                assert digest(Path(item['path']))==digest(BATCH/item['copy'])==(int(item['bytes']),item['sha256'])
        assert digest(BINARY)[1] in [p.read_text().split()[0] for p in BATCH.glob('build.*/gem5.sha256')]
    print('PASS | cold command checks (no execution), isolated outdir, config ports, actual argv, exact config program',total)
if __name__=='__main__':check()
