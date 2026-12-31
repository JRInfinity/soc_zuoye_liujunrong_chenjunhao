# 5.7F 完整复现实验

本目录使用 5.7F 的实际系统配置与实跑参数，独立构建并运行 24 个条件，每个条件包含 U、F40、P40、P12、Zero20 和 Multi12。实验入口在 [run.py](run.py)。仓库自带的成绩表只供最后一步 `compare` 比较。

## 1. 准备环境

推荐 Ubuntu 22.04 x86-64 原生 Linux 或 WSL2。使用 Python 3.10 及以上版本，GNU RISC-V Binutils 2.38。WSL 请在 Linux 文件系统中构建，避免含空格的目录。若环境已有这些依赖，可省略安装命令。

```bash
sudo apt-get update
sudo apt-get install -y build-essential git scons python3 python3-dev m4 pkg-config \
  zlib1g-dev libprotobuf-dev protobuf-compiler libprotoc-dev libgoogle-perftools-dev \
  libboost-all-dev libpng-dev libhdf5-dev python3-pydot binutils-riscv64-linux-gnu
```

在一个空的工作位置下载公开仓库，并进入项目根目录。后面的命令都在仓库根目录运行。使用 GitHub 下载的 ZIP 也可以，从解压后的根目录开始，文件需保留 LF 换行。

```bash
git -c core.autocrlf=false clone https://github.com/JRInfinity/soc_zuoye_liujunrong_chenjunhao.git
cd soc_zuoye_liujunrong_chenjunhao
python3 reproduce/run.py plan
```

`plan` 检查 144 条命令、9 份汇编、策略对应关系和两份矩阵的散列，不启动 gem5。请使用本次新下载的目录，初次执行时不应存在 `.gem5-run`。

## 2. 从源码构建

```bash
python3 reproduce/run.py build --jobs 6
```

内存紧张时将 `--jobs` 降到 1 或 2。构建失败可在修正依赖后重复同一条命令。保留编译过程输出有助于定位问题。

- [build.py](build.py) 使用 [builds.json](builds.json) 的参数将 9 份汇编编译、链接为 RV64IM ELF。每个 ELF 都必须和原实验使用的文件散列一致。两个旧程序分别来自 [pointer-O.S](../simulation/project/4.4C/seeds/e/pointer-O.S) 和 [blind_dynamic.S](../simulation/project/5.5/inputs/blind_dynamic.S)，其余七份来自 [firmwareF](../simulation/project/5.7F/firmwareF/)。
- 如果使用本地解压的 Ubuntu 22.04 工具包，在 `build` 命令最后追加 `--binutils /path/to/extracted/usr`，该目录下应有 `bin/riscv64-linux-gnu-as`、`bin/riscv64-linux-gnu-ld` 和配套库。遇到 ELF 散列不一致应核对工具链和版本。
- 通过 [matrices.py](../simulation/project/matrices.py) 和两个固定种子生成 768 字节的矩阵文件，核对散列。直接使用已公开的 4.2M 校准表，在线决策不需要验证集成绩。
- 在 `.gem5-run/gem5` 下载上游提交 `c8222cc67a399bfc01e8658dd14b30d5bfd634f9`。检查并应用 [内存与缓存补丁](../simulation/hardware/gem5-final.patch)，核对七个修改后的文件，再编译含 [自定义设备](../simulation/hardware/soc_final_npu/) 的 RISCV 目标。可用 `--upstream` 指定包含该提交的 Git 镜像地址，仍会检查提交及补丁。
- 默认使用系统链接器。若有 LLVM lld 且链接内存紧张，可追加 `--linker lld`。构建成功后可查看 `.gem5-run/build.json` 中的输入和模拟器标识。

## 3. 先跑一个条件

```bash
python3 reproduce/run.py run --suite smoke --jobs 6
python3 reproduce/run.py compare --suite smoke
```

这一组是在 75 Hz 下固定核 0 的 K44，让核 2 执行 T275，两者分别使用 Bank 0 和 Bank 1。每个角色都运行完整的预热和 40 ms 计分区间。输出位于 `.gem5-run/smoke/`。判断通过的依据是六次新测的指定指标与同名参考行相符。单个条件的结果不代表全部 24 个条件。

## 4. 跑完 24 个条件

```bash
python3 reproduce/run.py run --suite full --jobs 10
python3 reproduce/run.py compare --suite full
```

`--jobs` 表示同时运行的 gem5 进程数。按可用内存、CPU 和磁盘调整。第一次已经完成的六次运行可复用，因此按顺序执行两个套件合计需要 144 次独立的新仿真。若只运行 `full`，也会执行其中全部 144 次。中途退出后可重试同一命令。程序只接受本次工作目录内模拟器、源码、参数和输入标识匹配的已完成记录，失败的尝试会保留日志。

若需要完全独立的第二轮，请在 `build`、`run` 和 `compare` 的每一条命令上追加相同的 `--work` 和新的空目录路径。默认只保留命令、计数、文件散列及评分所需的数据。若需完整日志，在首次 `run` 时附加 `--keep-raw`。全套原始输出约 48 GB，另需预留编译目录和并行任务的临时空间。

## 如何判断是否复现

[planned.jsonl](planned.jsonl) 将每次正式运行的实际参数保存为数组，保留原顺序，去除了原机器路径。`run` 只替换程序、输入、模拟器及输出目录的位置。每次运行独立启动 gem5，读取 `run.json`、`mapping.json`、`probe_schema.json` 及 `probe.jsonl` 等新输出。

[score.py](score.py) 从 401 个累计快照计算 400 个窗口的差值。每核每窗应有 100,000 个周期。混跑与同条件的 U 按核、时间和映射配对，比较整数指令数。任何一核在窗口中低于自身基准 90%，该窗只计一次。全程每核至少 90%、不达标窗口最多 40 个、视频零损失时记为通过。

| 新生成的文件 | 主要内容 |
|---|---|
| `.gem5-run/cases/<运行名>/measured.json` | 每次运行的命令、400 个窗口计数、映射、运行时间和探针文件散列 |
| `.gem5-run/full/windows.csv` | 57,600 行窗口指令数与各核不达标标志 |
| `.gem5-run/full/summary.csv` | 每核总指令、低于基准的窗口数、两台 NPU 进度、视频损失和达标标志 |
| `.gem5-run/full/widths.csv` | Multi12 在各档暂停时长上的窗口数 |
| `.gem5-run/full/latency.csv` | 动态场景按切换方向统计的切换次数和实际授权变化次数 |

`compare` 独立读取仓库参考数据，比对每行的主要整数指标、窗口判据、Multi12 各档计数和动态切换次数。存在差异时返回非零状态并列出 `differences.csv`。两组同 Bank 的未达标场景也必须如实复现。此流程针对最终 5.7F 的主要结论，未逐一重算历史阶段、完整时延分布或所有诊断表。
