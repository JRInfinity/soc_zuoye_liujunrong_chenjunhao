#!/usr/bin/env python3
"""Make a self-contained new-batch original reader; historical source read-only."""
from pathlib import Path
import hashlib
here=Path(__file__).resolve().parent
source=here.parent.parent/"5.4A/engineering/raw_proof.py"
raw=source.read_bytes();text=raw.decode()
old='SOURCE_BATCH_NAME="5.4A"'
assert text.count(old)==1
text=text.replace(old,'SOURCE_BATCH_NAME="5.4B"')
target=here/"raw_proof.py"
if target.exists():assert target.read_bytes()==text.encode(),"refusing to replace different tool"
else:target.write_text(text,encoding="utf-8")
(here/"raw_tool_origin.txt").write_text("source="+str(source)+"\nsource_sha256="+hashlib.sha256(raw).hexdigest()+
    "\nresult_sha256="+hashlib.sha256(text.encode()).hexdigest()+"\n",encoding="utf-8")
print(target)
