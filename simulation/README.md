# gem5 仿真源码

最终实验使用 5.5 阶段构建的硬件模型，在 5.7E 确定 Multi12 规则，在 5.7F 固定规则并更换输入进行验证。各阶段代码按依赖关系保留，便于从真实负载追踪到发送决策和评价结果。

**在新环境重跑实验请使用 [复现步骤](../reproduce/README.md)。** 下面介绍各模块和手动构建方法。新的启动脚本使用 [144 份可移植运行参数](../reproduce/planned.jsonl)，无需历史运行目录。

## 读取一次完整决策

1. [K44.S](project/5.7F/firmwareF/K44.S)、[L36.S](project/5.7F/firmwareF/L36.S) 使用依赖读取。[V5.S](project/5.7F/firmwareF/V5.S) 按固定步长读写。[T275.S](project/5.7F/firmwareF/T275.S) 在计算与读取之间切换。[生成器](project/5.7F/firmwareF/build.py) 还生成 K20、K56 和 T725。
2. [system_activity_e_f.py](project/5.7F/system_activity_e_f.py) 配置 CPU、缓存、互联、设备和内存，按模拟时间推进。[address_layout.py](project/5.7F/address_layout.py) 与 [addrF.py](project/5.7F/addrF.py) 处理物理布局。
3. [gem5-final.patch](hardware/gem5-final.patch) 在 MemCtrl、DRAM 接口和缓存中补充计数。Python 驱动通过 `probeBankSnapshot()` 和 `readTargetSnapshot()` 读取计数。
4. [bank_control.py](project/5.7F/bank_control.py) 的 `score` 计算重合度。[activity_control_e.py](project/5.7F/activity_control_e.py) 的 `Observer.sample` 用过去的计数求差，调用 `choose` 算出下一窗口的暂停时长。
5. [activity_driver_f.py](project/5.7F/activity_driver_f.py) 的 `mask_at` 决定暂停对象，`setProbeGate(mask, False)` 把结果交给 [dma_budget.cc](hardware/soc_final_npu/dma_budget.cc)。`NpuDmaBudget::step` 决定这次共享发送机会是否继续发给原先选中的设备。
6. [freezeF.py](project/5.7F/freezeF.py) 固定实验输入和代码，[dispatchF.py](project/5.7F/dispatchF.py) 安排运行。[compareF.py](project/5.7F/compareF.py) 进行配对比较，[witnessF.py](project/5.7F/witnessF.py) 核对实际授权变化。

## 无需 gem5 的检查

从仓库根目录运行以下命令。第一条直接测试实验控制器。第二条还会比较独立模型与 5.7F 的关键函数，并按固件生成算法重建七份汇编文本，逐一对照随附源码。

```bash
python simulation/project/5.7F/unitE.py
python -m unittest discover -s tests -v
python verify_results.py
```

## 手动构建硬件（可选）

实验的上游基线是 [gem5 提交 c8222cc](https://github.com/gem5/gem5/tree/c8222cc67a399bfc01e8658dd14b30d5bfd634f9)。下面示例需要 Linux、Git、可用的 gem5 构建依赖和 SCons。从本仓库根目录开始，在独立源码目录中应用补丁。

```bash
set -e
SOC_SOURCE="$PWD/simulation"
git clone https://github.com/gem5/gem5.git gem5-upstream
cd gem5-upstream
git checkout --detach c8222cc67a399bfc01e8658dd14b30d5bfd634f9
git apply --check "$SOC_SOURCE/hardware/gem5-final.patch"
git apply "$SOC_SOURCE/hardware/gem5-final.patch"
scons build/RISCV/gem5.opt EXTRAS="$SOC_SOURCE/hardware/soc_final_npu" -j4
```

[设备目录](hardware/soc_final_npu/) 内含 SConscript、SimObject 参数和 C++ 实现。`project/npu` 与 `project/system.py` 对应早期实验。5.7F 请使用上面的硬件目录及其配套系统配置。

## 历史脚本的使用范围

- 固件构建依赖 RISC-V GNU binutils。`firmwareF/build.py` 使用 `FINAL_GEM5_WORK` 下的 `binutils/usr` 目录和 [I48.S](project/5.7F/firmwareC/I48.S) 模板。随附的七份汇编可以直接阅读。
- 历史运行使用相邻阶段的构建目录、事先生成的矩阵输入、地址布局和冻结清单。脚本中的机器路径已改为相对路径或参数，批次目录按阶段名整理。启动批量脚本前需要根据本地环境准备这些依赖。原始绝对路径与归档指纹不适用于重新整理的源码。
- 仓库提供源码和[汇总数据](../results/)，不含编译产物、完整运行目录或全部逐窗口跟踪记录。旧的归档审计脚本依赖当时的原始文件。检查已发表的统计结果请运行根目录的 [verify_results.py](../verify_results.py)。
- 复现实验通过独立入口创建构建目录、生成输入和采集计数。历史归档核验不属于新一轮仿真的前置条件。
