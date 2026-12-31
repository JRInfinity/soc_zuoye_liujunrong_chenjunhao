from pathlib import Path
from datetime import datetime
p=Path('BOUNDARY_ADDENDUM.md')
with p.open('x',encoding='utf8') as f:
    print('# SOC53B　边界口径补记',datetime.now().astimezone().isoformat(),file=f)
    print('收到原候选函数说明，保留 PROTOCOL.md 及其散列不变。旧函数 A<0.09、0.09≤A<0.25、A≥0.25，以精确有理数与冻结版 ≤0.25 归中并排复核，分别记录 A 及 A0 恰等 0.09/0.25 的窗数、全窗例数、类别变化与判别差异。A 的两种口径均为离线分层。D 严格 ±0.25、主验收及运行矩阵不变，不增加仿真。',file=f)
