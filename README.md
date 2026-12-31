# soc作业_刘君榕_陈均浩

《现代 SoC 芯片架构设计》期末项目 · **面向 CPU、双 NPU 与视频设备共享内存的实时 DMA 调度**

四个 CPU 核、两台 NPU、视频采集和显示设备共用一条内存通道。CPU 运行的程序不同，即使访问同一个 DRAM 存储体（Bank），受干扰的程度也可能不同。我们在 gem5 中实现了 **Multi12**，先找出与 NPU 频繁访问相同 Bank 的 CPU 核，再根据这些核最近的读取活动决定暂停 NPU 发送请求的时间。

在冻结参数后的 24 组新条件中，Multi12 有 **22 组**同时满足 CPU 和视频约束。固定 40 周期方案通过 9 组。两组失败条件和吞吐代价见下文。

**源码导航**　[最终仿真系统](simulation/README.md) · [分阶段实验与清单说明](archive/README.md) · [完整源码清单](source-index.csv)

## 从零运行 gem5

请先阅读 [Ubuntu 依赖、构建与复现实验步骤](reproduce/README.md)。推荐 Ubuntu 22.04 x86-64，在 Linux 文件系统的全新下载目录执行。构建过程会获取指定提交的 gem5，应用七个文件的补丁，编译九个 CPU 程序并生成两份输入矩阵。

```bash
python3 reproduce/run.py plan
python3 reproduce/run.py build --jobs 6
python3 reproduce/run.py run --suite smoke --jobs 6
python3 reproduce/run.py compare --suite smoke
python3 reproduce/run.py run --suite full --jobs 10
python3 reproduce/run.py compare --suite full
```

先对一个动态场景运行六种角色，再完成其余条件。并发数可降低。两步合计启动 144 次仿真。新测的窗口和汇总数据写入 `.gem5-run/full/`。只有单独的 `compare` 步骤会读取发表时的 [参考表](results/)。完整命令和参数见 [独立运行说明](reproduce/README.md)。

## 仅检查模型和已有结果

在仓库根目录使用 Python 3.10 或更新版本，只需要标准库。

```bash
python check_sources.py
python demo.py
python verify_results.py
python -m unittest discover -s tests -v
```

- [check_sources.py](check_sources.py) 逐项校验台式机源码清单对应的 1,661 个路径，包括 865 份独立源码和补丁、796 个复用路径。
- [demo.py](demo.py) 固定 Bank 位置，依次模拟单核读取、双核读取、密集读取和纯计算。查看 `pause_us` 列，可以看到 4 → 12 → 20 → 0 μs。输入为合成计数，输出的授权次数只用于演示。
- [verify_results.py](verify_results.py) 从 [gem5 实验汇总](results/) 重新计算达标数、共同达标条件下的完成块数和两组失败条件。
- [tests/test_model.py](tests/test_model.py) 检查阈值、样本不足、分支优先级、轮换顺序、时间边界及评分规则。

## 项目源码入口

| 研究问题 | 直接查看源码 |
|---|---|
| 四核、双 NPU 和视频设备在 gem5 中怎样连接？ | [最终系统配置](simulation/project/5.7F/system_activity_e_f.py) · [设备和内存观测补丁](simulation/hardware/) |
| CPU 实际执行了哪些程序？ | [七份 RISC-V 汇编和生成器](simulation/project/5.7F/firmwareF/) · [早期动态负载](simulation/project/4.1/dynamic.S) |
| 哪些核与 NPU 访问了相同的存储体？ | [分来源计数与重合度计算](simulation/project/5.7F/bank_control.py) |
| 根据读取行为怎么限速？ | [Multi12 决策函数](simulation/project/5.7F/activity_control_e.py) · [采样与限速时序](simulation/project/5.7F/activity_driver_f.py) · [C++ 授权器](simulation/hardware/soc_final_npu/dma_budget.cc) |
| 如何安排实验、检查结果？ | [5.7F 实验调度](simulation/project/5.7F/dispatchF.py) · [独立复核](simulation/project/5.7F/verifyF.py) · [本地汇总检查](verify_results.py) |

[仿真源码与构建说明](simulation/README.md) 对应实际项目。早期实验见 [历史源码目录](archive/project/)，另有 [分阶段控制与分析代码](experiments/gem5/) 和 [本地核验程序](experiments/local/)。同名文件可能随实验阶段变化，复查最终算法请使用上表的 5.7F 目录。

历史脚本保留了当时的批次和归档核对逻辑。新环境请使用 [复现入口](reproduce/run.py)，无需旧实验目录、收据或二进制文件。上游源码在构建时获取。

## 从计数器到下一次授权

1. **采样。** 每 100 μs 读取一次累计计数。用最近 500 μs 的两次快照之差，统计各 CPU 核的数据读和各 NPU 的读写在 16 个 Rank/Bank 位置上的分布。开始的 500 μs 不额外限速，仍计入成绩。
2. **确定相关核。** 令 $c_{ib}$ 和 $n_{jb}$ 分别表示核 $i$ 与 NPU $j$ 对位置 $b$ 的访问次数。计算下式，得到两者独立抽取一次访问时落在同一位置的概率。仅当该核与两台 NPU 各有至少 32 笔访问时，该核参与计算。

$$
R_{ij}=\sum_b\frac{c_{ib}}{\sum_k c_{ik}}\frac{n_{jb}}{\sum_k n_{jk}},\qquad P=\max_{i,j}R_{ij}
$$

3. **决定时长。** 对满足 $\max_j R_{ij}>0.85$ 的相关核，读取刚结束的 100 μs 内 DRAM 数据读突发数 $r$、一级数据缓存读目标数 $h$ 和已提交指令数 $I$。按下表从上到下选取第一条满足的规则。程序名、切换标记、无 DMA 基准都不参与在线决策。

| 刚结束的窗口中观察到的情况 | 接下来每 20 μs 暂停一台 NPU 的时长 |
|---|---:|
| 没有可计算重合度的核 | 保持上次时长 |
| 有效且 $P\leq 0.85$ | 0 μs |
| 至少一颗相关核有指令提交，且 $r\geq1024$ 或同时满足 $r\geq256$ 和 $h\geq1536$ | 20 μs |
| 所有相关核均有指令提交，且 $r=h=0$ | 0 μs |
| 至少两颗相关核各有指令提交，且各自 $r+h>0$ | 12 μs |
| 其余高重合情况 | 4 μs |

4. **执行。** 共享授权间隔始终为 40 个时钟周期。视频设备优先。每 20 μs 在 NPU0 和 NPU1 之间轮换暂停对象，沿用全局时间顺序。若原本选中的 NPU 正在暂停，就让这次机会空过，不转给另一台。暂停 20 μs 时，另一台仍有发送机会。

源码依次见 [重合度计算](model/bank_control.py)、[Multi12 决策](model/activity_control_e.py)、[轮换逻辑](model/slots.py) 和 [C++ 授权实现](gem5/soc_final_npu/dma_budget.cc)。[gem5 接入说明](gem5/README.md) 介绍实验系统、设备和采样时序。

**参数依据。** 前期实验比较了 39 和 40 周期，以及 0.80、0.85、0.90 三个重合度阈值。基于这些对照选用 40 周期与 0.85。20 μs 轮换和 4 μs 普通暂停沿用前期设计。在密集读取和双核并发实验后分别加入 20 μs 和 12 μs。以上参数在本轮验证前已固定，未证明是全局最优值。

## CPU 程序变化如何影响调度

固定 75 Hz 视频、核 0 的 K44 程序和两核的 Bank 位置（核 0 在 Bank 0，核 2 在 Bank 1），改变核 2 的程序。下表统计 400 个时段中，至少一颗核未达到同期基准 90% 的时段数，越少越好。

| 核 2 的程序 | Multi12 在启动后的暂停时长 | 仅看重合度的 P40 | Multi12 |
|---|---|---:|---:|
| L36，持续依赖读取 | 12 μs | 52 | 22 |
| V5，密集跨步读写 | 20 μs | 120 | 21 |
| T275，计算与依赖读取交替 | 4 与 12 μs 切换 | 41 | 25 |

这三组中，P40 都选择每段暂停 4 μs。Multi12 根据读取活动调整时长，使三组的未达标时段数都降至 40 以内。可在 [summary.csv](results/summary.csv) 查找 `K44-H0-X` 开头、`H1-75` 对应的记录，对照 [widths.csv](results/widths.csv) 中各档持续的窗口数。

## 独立验证结果

12 组程序与地址映射组合各配 75 Hz、90 Hz 两种视频帧率。每个条件运行四核无 DMA 基准 U 和五种调度方案，共 144 次正式仿真。

**评价目标**是在 CPU 与视频均达标时，尽可能提高两台 NPU 合计完成的计算块数。每次比较相同的 40 ms，要求每颗核全程 IPC 至少为对应 U 的 90%，短时未达标次数不超过 40/400，视频采集与显示损失均为零。

| 策略 | 高重合时的处理 | 达标条件数 |
|---|---|---:|
| F40 | 固定 40 周期，不额外暂停 | 9/24 |
| P40 | 暂停 4 μs | 13/24 |
| P12 | 暂停 12 μs | 18/24 |
| Zero20 | 根据读活动选择 0、4、20 μs | 19/24 |
| **Multi12** | 增加双核及以上同时读取时的 12 μs 选择 | **22/24** |

- 与 P12 相比，多通过 4 组。在双方共同达标的 18 组中，NPU 总完成块数增加 **8.92%**。
- 与 Zero20 相比，多通过 3 组。在双方共同达标的 19 组中，NPU 总完成块数减少 **4.57%**。增加保护会牺牲部分 NPU 吞吐。
- **失败条件**为 K44 和 L36 持续读取不同物理页且都集中在 Bank 0。75 Hz 和 90 Hz 下分别有 264 和 199 个时段未达标，五种方案在这两组都未通过。

[inputs.csv](results/inputs.csv) 记录输入与配对基准，[branches.csv](results/branches.csv) 统计决策分支，[phase.csv](results/phase.csv) 和 [latency.csv](results/latency.csv) 记录动态程序的分阶段结果和切换延迟。复核脚本使用每核总指令数重算全程 IPC 比例。短时未达标数取自仿真时按窗口统计的 `low` 列，汇总表不能还原每个窗口的原始计数。
