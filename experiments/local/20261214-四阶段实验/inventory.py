"""CSV lineage and stable fingerprints for the independent review copy."""
import ast
import csv
import hashlib
import io
from pathlib import Path
from collections import defaultdict
from auditlib import DATA,ROOT,sha

NAME='数据索引.csv'
BATCH_CODES={'reference':'参考','s1':'1','s2':'2','s3':'3','s4a':'4A','s4s':'4S','s4b':'4B',
             's4c':'4C 单机','warm':'1B','gran':'4C 混跑','rr':'1C','switch':'4E','dram':'2D','pc':'归档','control':'控制动作','s3b':'3B'}
DESIGN={'s4a_design.csv','s4a_expected_seeds.csv','s4a_expected_order.csv'}
DESIGN.update({'s3b_design.csv','s3b_inputs.csv'})


def generators():
    """Find the explicit write('filename.csv', rows) calls in review scripts."""
    names={}
    for p in sorted(ROOT.glob('*.py')):
        tree=ast.parse(p.read_text(encoding='utf-8'),p.name)
        for node in ast.walk(tree):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='write' and node.args:
                arg=node.args[0]
                assert isinstance(arg,ast.Constant) and isinstance(arg.value,str),(p,node.lineno)
                target='data/'+arg.value
                assert target.endswith('.csv')
                assert target not in names,target
                names[target]=p.name
    return names


def normalize(path):
    """Preserve all string cells including sign and decimal precision. Normalize quotes, BOM and EOL."""
    with path.open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.reader(f,strict=True))
    assert len(rows)>1 and len(rows[0])==len(set(rows[0])) and all(rows[0]),path
    assert all(len(row)==len(rows[0]) for row in rows),path
    def digest(rows):
        s=io.StringIO(newline='')
        csv.writer(s,lineterminator='\n').writerows(rows)
        return sha(s.getvalue().encode('utf-8'))
    norm=digest(rows)
    ordered=digest([rows[0],*sorted(rows[1:])])
    return len(rows)-1,len(rows[0]),norm,ordered


def source_details(rel,scripts):
    p=Path(rel)
    if rel in ('混合负载总表.csv','实验批次统计.csv','四种策略作图表.csv'):return '总表','合并索引','catalog.py'
    if p.parts[0]=='inputs':return '输入','人工登记及原始佐证',''
    if p.parts[0]=='执行记录':return '归档','台式机回执及索引',''
    assert p.parts[0]=='data',p
    stage=BATCH_CODES.get(p.parts[1].split('_')[0])
    if p.name.startswith(('control_exact_90','control_recovered_cores','control_instruction_evidence',
                          'dram_threshold','dram_discrepancies','dram_first_pair','dram_ingress',
                          'dram_sources','dram_export_receipt','dram_expected_totals','dram_cpu_sources','dram_admission_gaps',
                          'dram_owner_','dram_program_means','dram_queue_bounds')):stage='2F'
    if p.name.startswith(('control_report_audit','control_negative_audit')):stage='归档'
    assert stage is not None,rel
    if rel in scripts:
        cat='事前设计' if p.name in DESIGN else '独立计算的模型参考' if p.name.startswith('s4c_ref_') else '本机复算'
        return stage,cat,scripts[rel]
    if p.parent.name=='reference':return stage,'冻结的历史输入',''
    return stage,'台式机转存或字段摘录',''


def inventory():
    scripts=generators()
    entries=[]
    for p in sorted(ROOT.rglob('*.csv'),key=lambda p:p.relative_to(ROOT).as_posix()):
        rel=p.relative_to(ROOT).as_posix()
        if rel==NAME:continue
        stage,kind,code=source_details(rel,scripts)
        rows,width,raw,ordered=normalize(p)
        entries.append([stage,rel,kind,code,rows,width,p.stat().st_size,raw,ordered])
    with (ROOT/NAME).open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f,lineterminator='\r\n')
        out.writerow(['所属阶段','文件','来源','本机生成脚本','数据行数','列数','文件字节','规范化 SHA-256','按完整行排序后 SHA-256'])
        out.writerows(entries)
    print('CSV index:',len(entries),'tables. Derived on this machine:',sum(bool(e[3]) for e in entries))
    return entries


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    inventory()
