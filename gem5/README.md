# gem5 实验系统与调度接口

实验使用 gem5 的 timing 模式。四个 1 GHz RiscvO3CPU 核各有 16 KiB 指令缓存和 64 KiB 数据缓存，共享 256 KiB 二级缓存。CPU 和设备流量通过 SystemXBar 进入同一条 DDR3_1600_8x8 通道。

## 设备与程序

| 源码 | 功能 |
|---|---|
| [TileNpu.py](soc_final_npu/TileNpu.py) 与 [SConscript](soc_final_npu/SConscript) | 定义 SimObject 参数，导出 C++ 方法并注册源码 |
| [tile_npu.cc](soc_final_npu/tile_npu.cc) | 读取矩阵分块、模拟计算延迟并写回结果，处理请求重试和写完成确认 |
| [stream_dma.cc](soc_final_npu/stream_dma.cc) | 逐行模拟视频采集写入与显示读取，统计缓冲区溢出或显示缺数 |
| [dma_budget.cc](soc_final_npu/dma_budget.cc) | 在共享发送机会选择设备，执行 NPU 暂停决定，记录原始候选、阻止和实际授权次数 |
| [pointer_chase.S](workloads/pointer_chase.S) 与 [streaming.S](workloads/streaming.S) | RISC-V 基础负载示例，分别演示依赖读取和连续读写 |

NPU 获得发送机会、互联接收请求和完整计算块写回是三个不同的事件。互联暂时不能接收请求时，设备保留请求并等待重试。实验比较的完成量采用两台 NPU 实际完成的计算块数。

## 反馈与执行顺序

1. 在实验环境中将 `soc_final_npu` 置于 gem5 源码的 `src/` 下，由 SCons 注册设备。两台 TileNpu 按 NPU0、NPU1 的顺序接入 NpuDmaBudget 的 `clients`，两路 StreamDma 接入 `streams`。实验设置 `period_cycles=40`、`real_time=True`、`dynamic=False`，关闭额外的借用和动态优先级选项。类定义中的默认值不代表实验设置。
2. 内存控制器按请求来源、读写方向、Rank 与 Bank 记录累计已调度的突发数。CPU 只取数据读，NPU 读写合计。CPU 侧另取各核提交指令、周期、L1D 读目标与累计读等待时间。读等待时间和 [历史校准表](../model/upstream/calibration.csv) 用于对照指标 S，Multi12 的 `choose` 不读取 S。
3. 以计分开始为相对时刻 0，先取一次累计快照。每隔 100 μs 完成该时刻已有的事件后再采样。第一次决策发生在 500 μs，末尾 40,000 μs 只读取统计。400 个窗口中前 5 个不额外限速，其余 395 个由反馈决定。
4. 每个 100 μs 窗口分为 5 段 20 μs，每段以 4 μs 为间隔设置一次 `budget.setProbeGate(mask, False)`。`mask` 为 0、1、2 时分别允许正常发送、暂停 NPU0、暂停 NPU1。第二个参数关闭暂停后转给另一台的行为。C++ 的 `step()` 仍按 40 个时钟周期调度一次。这里只限制新的 DMA 发送机会，不撤回已发出的请求。
5. 四核无 DMA 基准 U 以及每次程序切换的标记用于离线评价。调度器只读取已经发生的访问和提交计数。

## 模型接口

[drive.py](../model/drive.py) 给出独立于具体 gem5 实例名的调用顺序。调用方在计分起点提供两个回调与一个设备对象。

```python
from model.drive import drive
from model.runner import Snapshot

# advance_to(t) advances the simulated system through t microseconds of the ROI.
# snapshot(t) returns Snapshot(t, banks, cpu) from cumulative hardware counters.
# budget is the NpuDmaBudget object.
actions = drive(advance_to, snapshot, budget, duration_us=40_000)
```

`banks` 是 6 × 16 的整数元组，先放核 0 至核 3，再放两台 NPU。列索引为 `8 * rank + bank`。`cpu` 是 4 × 4 的整数元组，每行依次为已提交指令数、周期数、L1D 读目标数和累计等待时间（ps）。计数在计分区间内不能清零。测试 [test_event_loop](../tests/test_model.py) 使用模拟回调和设备对象检查这一顺序。

本目录的设备文件和 [最终仿真目录](../simulation/hardware/soc_final_npu/) 一致。实际系统还使用 [gem5 内存控制器和缓存补丁](../simulation/hardware/gem5-final.patch)。构建基线、程序与各阶段依赖见[仿真源码说明](../simulation/README.md)。独立运行与结果复核见[项目首页](../README.md)。

完整仿真可从 [独立运行步骤](../reproduce/README.md) 开始。
