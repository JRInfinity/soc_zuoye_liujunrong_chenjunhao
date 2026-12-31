from pathlib import Path
import difflib
p=Path('build_root.txt').read_text().strip()
assert Path(p)==Path.home()/Path.cwd().name
f=Path(p)/'gem5/src/mem/mem_ctrl.cc'
old=f.read_text()
assert old==Path('../5.4C/model/mem/mem_ctrl.cc').read_text()
a='    ++source.selected;'
assert old.count(a)==1
new=old.replace('#include "mem/mem_ctrl.hh"','#include "mem/mem_ctrl.hh"\n#include <fstream>').replace(a,a+"""
    // SOC55, observation only. Run cwd is a fresh attempt. Probe schema
    // independently asserts requestor 6 is cpu0.data. No event is inserted.
    if (id == 6 && direction == 0) {
        static std::ofstream stream("cpu0_service.bin",
            std::ios::binary | std::ios::out);
        const uint64_t record[8] = {curTick(), packet.entryTime, column_at,
            packet.readyTime, packet.addr, packet.rank, packet.bank, packet.row};
        stream.write(reinterpret_cast<const char *>(record), sizeof(record));
        panic_if(!stream, "SOC55 error writing CPU0 service trace");
    }
""")
assert '#include <fstream>' in new
Path('mem_ctrl.old.cc').write_text(old)
Path('mem_ctrl.cc').write_text(new)
Path('mem_ctrl.diff').write_text(''.join(difflib.unified_diff(old.splitlines(keepends=True),new.splitlines(keepends=True),'a/src/mem/mem_ctrl.cc','b/src/mem/mem_ctrl.cc')))
f.write_text(new)
Path('patched.ok').write_text('pass\n')
