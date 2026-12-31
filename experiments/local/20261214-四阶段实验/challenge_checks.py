"""Controlled negative tests in throwaway scratch data. No simulator jobs.

Each target is first checked on the unchanged data. The test then changes a
single entry only in a private copy. An unexpected exception is an error, never
a successful detection. The sole output in this folder is the audit report.
"""
from tempfile import TemporaryDirectory
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch
from io import StringIO
from importlib import import_module
import shutil
import sys
import auditlib as a
from auditlib import write


def challenge(draft=False):
    increment=lambda v:str(int(v)+1)
    alter_first_hex=lambda h:('1' if h[0]=='0' else '0')+h[1:]
    one_period=lambda seq:'28|'+seq.split('|',1)[1]
    tests=[
        ('1','s1_results.csv','npu0_tiles',increment,'stage1_check.analyze','完成块数增加一块'),
        ('2','s2_detail/original_rt.csv','slots',increment,'stage2_check.analyze','首个观测段增加一次发出机会'),
        ('3','s3_conservation_details.csv','isp_accepted',increment,'stage3_check.analyze','ISP 受理次数增加一次'),
        ('3','s3_tracks.csv','periods',one_period,'stage3_check.analyze','首个间隔从 24 改成 28 周期'),
        ('4A','s4a_conservation.csv','isp_deadlines',increment,'stage4a_check.analyze','视频到期数增加一行'),
        ('4S','s4s_results.csv','slots',increment,'stage4s_check.ablation','固定周期机会数增加一次'),
        ('4B','s4b_ipc_parts.csv','cpu0_inst',increment,'long_evidence.matched','第一颗核的指令数增加一条'),
        ('4C','s4c_functional.csv','output_sha256',alter_first_hex,'stage4c_check.check','输出摘要首位错误'),
        ('4C','s4c_rows.csv','ready',increment,'stage4c_check.check','首行就绪晚一个 tick'),
        ('4C','s4c_all_rows.csv','accepted',increment,'model_audit.count_transactions','首笔受理时间晚一个 tick'),
        ('4C','s4c_warm.csv','next',increment,'model_audit.verify_smokes','已排首个门控事件推迟一个 tick'),
        ('1B','warm_conservation.csv','display_requests',increment,'warmup_check.analyze','显示端新增请求多一笔'),
        ('1C','rr_match.csv','warmup_hash',alter_first_hex,'rr_check.audit','轮转预热摘要首位损坏'),
        ('4C','gran_conservation.csv','npu1_requests',increment,'granularity_check.analyze','NPU 1 新增请求多一笔'),
        ('4C','gran_activity.csv','selected_rows',increment,'granularity_check.analyze','某台 NPU 多选一行'),
        ('4E','switch_states.csv','warm_hash',alter_first_hex,'switch_check.analyze','一个用例的预热选择散列被改动'),
        ('3B','s3b_schedule.csv','permuted_sha256',alter_first_hex,'stage3b_check.analyze','已执行回放序列摘要首位错误'),
        ('3B','s3b_sample.csv','slots',lambda x:str(int(x.split('|')[0])+1)+'|'+x.split('|',1)[1],
             'stage3b_check.analyze','选例第 1 段机会数多一次'),
        ('3B','s3b_display_events.csv','received',increment,'deadline_audit.events','欠载行收到的字节数多一字节'),
        ('2D','dram_results.csv','read_bytes',increment,'dram_check.audit','DRAM 实际读字节多一个'),
        ('2D','dram_masks.csv','low_mask',lambda s:format(int(s[0],16)^1,'x')+s[1:],
             'core_attribution.count','首段核 0 的短时低段标志翻转一次'),
        ('2D','dram_ipc.csv','inst',lambda x:str(int(x.split('|')[0])+1)+'|'+x.split('|',1)[1],
             'cpu_windows.samples','首段提交多一条指令'),
        ('2F','dram_thresholds.csv','old_low_slices',increment,'precision.audit','旧口径的短段总数多一个'),
        ('2F','dram_discrepancies.csv','inst',increment,'precision.audit','恰好达到九成的指令计数多一条'),
        ('2F','dram_sources.csv','cpu0_rd_bytes',increment,'dram_owners.audit','CPU 0 的下游读取多一个字节'),
        ('2F','dram_ingress.csv','wr_pending_delta',increment,'dram_owners.audit','待安排的写请求增加一笔'),
        ('2F','s4a_baselines.csv','cpu0_ipc_34ms',lambda h:str(float(h)+1e-8),
             'core_instructions.audit','单跑 IPC 轻微变化后无法对应整数条指令'),
        ('2D','control_recovered_cores.csv','base_inst',increment,
             'work_units.analyze','基准指令数增加一条，与同核输入不再匹配'),
        ('归档','pc_processes.csv','stats_sha256',alter_first_hex,
             'pc_integrity.transfer','进程统计原件摘要有一个字符被改动'),
        ('归档','pc_fingerprints.csv','sorted_sha256',alter_first_hex,
             'pc_integrity.transfer','台式机表格排序后摘要首位变化'),
        ('归档','pc_binaries.csv','sha256',alter_first_hex,
             'pc_integrity.build_evidence','隔离版模拟器与首次构建的指纹不一致'),
        ('归档','pc_historical.csv','command_sha256',alter_first_hex,
             'pc_locations.historical_files','历史命令摘要首位变化'),
        ('归档','pc_mixed_index.csv','npu1_tiles',increment,
             'pc_locations.reconcile','台式机总索引里 NPU 1 比阶段原表多完成一块'),
        ('归档','pc_mixed_index.csv','baseline_evidence',lambda v:'r/357',
             'pc_locations.reconcile','将基准路径错指为另一场历史混跑'),
        ('归档','dram_ingress.csv','stats_sha256',alter_first_hex,
             'pc_locations.reconcile','内存控制器提取记录指向另一份原始统计')]
    evidence=[]
    source=a.DATA.resolve()
    with TemporaryDirectory(prefix='soc-negative-data-') as td:
        target=Path(td).resolve()/'data'
        assert not target.exists() and not target.is_relative_to(source)
        shutil.copytree(source,target)
        for stage,name,key,change,verify,note in tests:
            if draft and not (source/name).exists():continue
            fn,method=verify.split('.')
            func=getattr(import_module(fn),method)
            original=(source/name).read_bytes()
            assert (target/name).read_bytes()==original
            with patch.object(a,'DATA',target),redirect_stdout(StringIO()):
                func()  # Positive control must succeed first.
                records=a.read(name)
                q=records[0]
                val=q[key]
                altered=change(val)
                assert altered!=val
                q[key]=altered
                a.write(name,records)
                try:
                    func()
                except (AssertionError,ValueError) as exc:
                    detector=type(exc).__name__
                else:
                    raise AssertionError(('corruption went undetected',name,key))
                finally:
                    (target/name).write_bytes(original)
            assert (source/name).read_bytes()==original
            evidence.append(dict(stage=stage,source_table=name,field=key,data_row=1,perturbation=note,
                                 checked_by=verify,unmodified_pass=1,modified_rejected=1,exception=detector,
                                 source_sha256=a.sha(original)))
    assert draft or len(evidence)==len(tests)
    write('control_negative_audit.csv',evidence)
    print('Intentional one-cell changes rejected in scratch data:',len(evidence))
    return evidence


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    challenge('--draft' in sys.argv)
