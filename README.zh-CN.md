# omega-gpu-driver

<!-- languages -->
[English](README.md) · **简体中文**
<!-- /languages -->

用种子自举 Omega 编写的 GB10 GPU 驱动。状态：**W0 已在 QEMU 中 IMPLEMENTED 并 EXERCISED。现有驱动单元已在主机上对照 C 裁判程序和模拟器运行。下文新的有界启动镜像和 RPC 重放单元为 IMPLEMENTED 和 HOST_EXERCISED，具备精确的二进制一致性和行为变异体。尚未在 GB10 硬件上运行任何内容；这里没有任何内容经过鉴定。没有部署任何 NVIDIA 内核驱动替代品。**

父项目：[aien-dev/omega-mv](https://github.com/aien-dev/omega-mv)，即种子自举 Omega 编译器。本仓库保留两个显式的编译器固定版本。历史门禁和 W0 仍使用 `tools/omc.pin`：`397e67040fb74853c6814097fe02ae4e1ebd6f66`，SHA-256 `bcfa582892afca8f65e551fe56867d918d86e84540c7381be8fa9ef18d0cf0f6`（待处理：omega-mv#878/#890）。新的提供者/模型门禁和 `build/ogd` 使用 `tools/irq-omc.pin`：`78122a72a7bb7129271088b30093e8b3b9b52f8d`，SHA-256 `734bf4f3f858d56288902700cf581cdbaa4a24d1b3254a2beea014aaccf0fa38`（草案 [omega-mv#1045](https://github.com/aien-dev/omega-mv/pull/1045)）。该扩展新增类型化的 `eventfd`/`vfioirq` 效应；其信任变更仍需审查。两个编译器依赖都没有被悄悄当作已合并处理。

`DESIGN.md` 记录了拟议的隔离/提交/缓存模型，以及已实现、已在主机上运行的自有 DMA 窗口生命周期。硬件执行和 Linux 内核替换仍为 NOT_RUN。

2026-10-28 的候选版本修正了共模 GB10B MCTP 头部参照基准缺陷，并新增一条独立的、按源码选择的 GB20B COTv2 内存区和 SEC2 响应路径。精确的厂商/参考固定版本、不匹配时的拒绝、仅限主机的范围、组合启动器/原生效应缺口，以及**未执行的**最小 W0 授权流程，见 [GB20B.md](GB20B.md)。`fwprep` 仍仅支持 GB10B；`gpchip` 不会让 GB20B 进入现有的 GB10B 传输层。没有运行任何物理启动/RPC/计算。

## W0：绑定、读取标识、释放

`w0 BDF GROUP [HEXOFF]` 打开操作员已绑定到 `vfio-pci` 的一个 PCI 功能，读取其标识后释放。它从不写入设备，也从不调用 `DEVICE_RESET`。

1. 除非 `/sys/bus/pci/devices/BDF/iommu_group` 为 GROUP（退出码 3）、驱动链接为 `vfio-pci`（退出码 4）且 `/sys/kernel/iommu_groups/GROUP/devices` 恰好只列出 BDF（退出码 5），否则拒绝。
2. 容器 `/dev/vfio/vfio`：API 版本 0 且支持 TYPE1v2 扩展（退出码 6）。组：可用（退出码 7）、已附加、已设置 TYPE1v2（退出码 8）。按名称获取设备 fd（退出码 9）。
3. `DEVICE_GET_INFO`（必须是至少有 8 个区域的 PCI 设备），以及 BAR0（索引 0）和 CONFIG（索引 7）的区域信息（退出码 10）。
4. 通过对 CONFIG 区域执行 `pread` 读取配置标识：厂商/设备 0x00，版本/类别 0x08，子系统 0x2C。
5. 通过对 BAR0 执行 `pread` 读取 PMC_BOOT_0（0x000）、PMC_BOOT_1（0x004）和 PMC_BOOT_42（0xA00），再通过 BAR0 的只读 `vfiomap` 读取一遍（`mapget`，每次一个由 DSB 包围的 32 位加载）。可选的 HEXOFF 会通过映射再读取一个对齐的字；超出 BAR0 或未对齐的偏移会触发陷阱（退出码 103）。
6. 解除映射并关闭设备、组和容器。若 BOOT_0 读出 0xffffffff 则退出码为 11，映射与 pread 读到的值不同则为 13，映射失败则为 12。

**w0 并不能避免复位。** 它从不请求复位，但 Linux `vfio-pci`（v7.0）会自行复位设备：启用复位方法时，打开设备 fd 会对该功能执行 FLR；关闭设备 fd 时会设置 `needs_reset` 并调用 `pci_reset_bus`，即对父桥执行二级总线复位。向 `reset_method` 写入 `''` 只会禁用功能级路径；`pci_reset_bus` 会忽略 `reset_method`，只检查 `PCI_DEV_FLAGS_NO_BUS_RESET`。在 Spark 上，GPU 000f:01:00.0 位于根端口 10de:22d1 之后，而运行中的内核没有为该端口设置 NO_BUS_RESET 特例（只有 22ce 和 22d0 有），因此释放时会在该端口上触发 SBR。已在 QEMU 中用主机内核和 kprobe 跟踪 EXERCISED：`qemu/sbr/sbr-on-release.log`（CASE B：释放时在 `reset_method` 为空的情况下先 `pci_reset_bus`，再 `pci_bridge_secondary_bus_reset`；CASE C：w0 被拒绝，复位调用次数为零）。未在硬件上运行。

寄存器偏移（NVIDIA open-gpu-kernel-modules 580.173.02，`src/common/inc/swref/published/nv_ref.h`）：NV_PMC_BOOT_0 0x0 位于 :108，NV_PMC_BOOT_1 0x4 位于 :138，NV_PMC_BOOT_42 0xA00 位于 :149；NV_CONFIG_PCI_NV_0 位于 :52，NV_CONFIG_PCI_NV_2 位于 :66，NV_CONFIG_PCI_NV_11 位于 :81。VFIO ABI：Linux `include/uapi/linux/vfio.h`。

编译器强制执行设备边界：`vfioctl` 只接受白名单中按精确大小给出的字面 VFIO 请求，`vfiomap` 只以只读方式映射区域，因此通过 BAR0 句柄写入会触发陷阱。见 omega-mv `seed/host/MAPPING.md`。

## 构建与测试

    sh build.sh          # births the pinned omc from seed-0, checks its sha256, writes build/w0, build/fwprep
    OGKM=<open-gpu-kernel-modules 580.173.02 checkout> sh build.sh
                         # also runs build/fwprep on the installed gsp_ga10x.bin into build/fw (fw.manifest)
    KERNEL=img/boot/vmlinuz-7.0.0-1019-nvidia sh qemu/test.sh
                         # QEMU virt + SMMUv3, edu device on vfio-pci, 9 commands, all results checked
    KERNEL=... DEVICES='-device pcie-root-port,id=rp1,chassis=1,slot=1 -device edu,bus=rp1' \
      sh qemu/bench/run.sh build/w0 qemu/sbr/sbr.cmds qemu/sbr/sbr-on-release.log
                         # kprobe trace of the resets vfio-pci performs around w0 (see above)

QEMU 测试台（`qemu/bench/`）用 busybox 以及主机自己的 `iommufd`、`vfio`、`vfio-pci-core` 和 `vfio-pci` 模块启动主机的 Ubuntu 7.0.0-1019-nvidia 内核。`qemu/w0-edu.log` 是已提交的运行记录：edu 通过映射和 pread 两种方式都在 BAR0 0x0 读到 `0x010000ed`；错误的组、未绑定的 edu、virtio 设备、在 BAR0 大小处的访问以及未对齐的访问都会被拒绝。`qemu/mutant-*.log` 展示了两个编译器变异体（MAP_PRIVATE、错误的设备 fd 请求）在那里失败。

每个 QEMU 启动和测试命令都在 `nice -n 19 taskset -c "${AIEN_TEST_CPUS:-0-9,15-19}"` 下运行。`AIEN_TEST_CPUS` 是脚本绑定的唯一 CPU 列表。默认值 `0-9,15-19` 让脚本避开核心 10 至 14，这些核心由共享的 Spark 留给其在线服务；若要使用其他核心，请设置该变量，例如 `AIEN_TEST_CPUS=0-3 KERNEL=... sh qemu/test.sh`。

### 完整的主机测试套件

套件入口会运行除自身之外的每个 `tests/*.sh` 门禁，遇到第一个失败即失败关闭，并把每个门禁的输出和返回码保留在 `build/host-tests/` 中。它从不打开 GPU 设备。请显式设置所有参照基准路径：

每个主机/模拟/差分/变异体调用（包括下文较早的配方）都必须在无设备的命名空间中运行：`bwrap --dev-bind / / --dev /dev --proc /proc -- taskset -c 10-14 nice -n 10 <command>`。它提供一个最小的 `/dev`，隐藏主机的 NVIDIA、VFIO 和 CUSE 节点。不要在它之外重新运行失败的模拟；需要物理节点的模拟本身就有缺陷。此包装器不授权使用硬件，也不能替代单独的窗口门禁。

```sh
# tools/getomc.sh also accepts AIEN_OMC=<matching prebuilt compiler>.
sh tools/getomc.sh
# tests/run.sh separately acquires/verifies tools/irq-omc.pin; AIEN_IRQ_OMC
# may name the matching prebuilt compiler. It never replaces build/omc.
AIENUX=<aienux-at-a108b1144a064aa7b824374a622d627c6ba91fd1> \
OGKM=<open-gpu-kernel-modules-at-20e4e6e19cc26ba47b5cbe23130a396be100c427> \
FW=/lib/firmware/nvidia/580.173.02/gsp_ga10x.bin \
AIEN_TEST_CPUS=10-14 bwrap --dev-bind / / --dev /dev --proc /proc -- \
  taskset -c 10-14 nice -n 10 sh tests/run.sh
```

上面的显式 CPU 覆盖用于仅限主机的 CUDA 栈任务；其他场合请选择当前已授权的 CPU 列表。历史门禁编译器仍为 `omega-mv@397e67040fb74853c6814097fe02ae4e1ebd6f66`，SHA-256 `bcfa582892afca8f65e551fe56867d918d86e84540c7381be8fa9ef18d0cf0f6`。修正后的 aienux 参照基准是现有的内存区/RPC 门禁固定版本，而不是更早的 `c5bb3a4b` 前身。这些检出和已安装的固件只是验证参照基准：其中的任何内容都不会链接进 Omega 驱动。该套件需要 Linux/AArch64、shell、Python 3、C 编译器、binutils、coreutils、git、`qemu-aarch64`、`bwrap`（验收时使用 bubblewrap0.9.0），以及 ptrace 子进程的权限。Ptrace 仅由独立的 memfd/UAPI 验证器使用；它既不打开 GPU，也不附加到无关进程。本修订版没有自定义的 GitHub Actions 主机工作流；观察到的 CodeQL 运行是成功的。本地主机结果并不主张已经过 CI 执行。

### GSP 中断服务模型

`gsp/irq.om` 实现了下一个仅限主机的中断里程碑，并在 `gsp/irqsim.om` 中提供独立的镜像内对等实现。待处理源是状态、中断掩码和主机目标三者的交集。SWGEN0 在排空事件队列**之前**确认，绝不在之后：排空期间或最后一次读取状态时出现的新边沿仍保持待处理。有界的调用方预算、未激活的运行时 PM、过期的代次、对等方失败和不支持的源都会失败关闭。HALT 和其他源会被保留并隔离，而不会被错误地主张为已完成 CrashCat/ECC 处理。锁定通知会结束排空，之后不再访问或屏蔽任何寄存器。初始化是一次性的：不会引入复位/重新启用/回收或全局空闲权限。

源码契约是 NVIDIA open-gpu-kernel-modules 580.173.02，位于 `20e4e6e19cc26ba47b5cbe23130a396be100c427`：`kernel_gsp_tu102.c:1188-1203`、`kernel_falcon_ga102.c:318-320` 和 `dev_falcon_v4.h:26-35`。位常量已用 `WolframLanguageEvaluator: {2^6,2^4,BitOr[2^6,2^4]} -> {64,16,80}` 核对。独立的 C 裁判程序仅用于测试，不是运行时实现。该模型注入有限队列、一个并发边沿、对等方错误和锁定；它不是 GSP 固件仿真。这个隔离的历史门禁保留自己的显式接缝。

运行 `bwrap --dev-bind / / --dev /dev --proc /proc -- taskset -c 10-14 nice -n 10 sh tests/irq_host.sh`。它会检查：对照该裁判程序的精确输出、显式的边界预期、每个字节大小的原始 IRQ 状态与各种路由掩码组合的核对，以及可编译的行为变异体。这个历史测试夹具会在访问接缝之前拒绝物理模式。它的不可变凭证是 `tests/irq-host-receipt.txt`。组合后的后继版本以及范围更窄的物理提供者夹具证据在下文描述，不会追溯添加到该凭证中。

#### IRQ 硬件运行手册 / 受阻门禁

`build/ogd` 现已存在，但**只声明 `model` 和 `model-trace`**。它的默认命令和所有物理命令都会以状态 95 拒绝。它没有物理的 `ident`、`boot`、`hello` 或 `exec` 准入。D3 预检和重启后的运行器要求在 VFIO 绑定之前，模式查询成功且恰好包含 `exec`。仅模型的可执行文件、后缀匹配或失败的查询都会被拒绝。D2 的可选驱动步骤仍为 NOT_RUN。这些谓词并不授予硬件窗口。

下文的类型化 IRQ 租约和提供者已实现并在主机上运行。物理设备停止证明、一致性映射 RPC、实际的固件/引擎执行以及安全的物理 DMA 回收**均未**提供。特别是，物理提供者对设备停止返回 `-95`，并隔离和保留其映射/注册；IRQ 禁用、取消、eventfd 就绪或信号量进度，都不能替代针对具体设备的空闲证明。

1. 在尝试芯片之前，先实现并鉴定缺失的设备停止、一致性/缓存、固件/引擎执行和物理组合边界。保留先确认后排空、有序的不可变消费、锁定期间不访问寄存器的规则，以及保留已发布的后备存储。针对独立的建模/QEMU 设备演练正向用例和负向对照。
2. 冻结该组合候选版本及其编译器和固件哈希。取得 Drake 新的独占窗口批准，并明确涵盖服务停止/恢复、VFIO 绑定、固件执行、FLR/SBR 和重启。历史上读取 W0 标识的授权不等于本次批准。
3. 请遵循 `window/README.md`，不要临时发出 bind/module 命令。它的 D2 入口命令是 `sh window/d2-pre.sh --go D2`，会产生真实的重启、复位和服务影响。**不要为这个仅模型的候选版本运行它。** 目前 W4/W5 仍报告 NOT_RUN，因为该启动器没有物理模式。
4. 在未来获得授权的候选版本中，记录已送达/已路由的 IRQ 源、先确认后排空的顺序、被保留的并发边沿、有界溢出隔离、锁定后的停止以及故障/拆除行为。通过窗口现有的 R 路径恢复。只有注明日期的芯片凭证才能鉴定这些效应；本次变更让该层级保持 NOT_RUN，也不会提升 ROADMAP 中任何 nvidia.ko 状态。

### 组合主机模型与类型化 IRQ 提供者（2026-11-05）

使用 `taskset -c 10-14 nice -n 10 sh tools/buildogd.sh` 或 `sh build.sh` 构建。`tools/ogd.units` 是仅用于生产的组合清单：不会把任何测试驱动、C 裁判程序、Python 运行时或 UVM 实现链接进 `build/ogd`。运行 `bwrap --dev-bind / / --dev /dev --proc /proc -- taskset -c 10-14 nice -n 10 build/ogd model`；`model-trace` 在同一包装器下输出同一路径的二进制观测结果。合成端点在 INIT_DONE 之前启动，使用显式的合成内存区段；它**不是**签名固件、Falcon/GSP 固件仿真或物理回退。`tests/ogd_host.sh` 独立检查原生与 QEMU-user 的结果，以及可编译的行为变异体。

已实现的边界：

* `gsp/transport.om` 将不可变的捕获/校验（`qtstage`）、语义处理（`qthandled`）和恰好一次的消费者发布（`qtfinish`）拆分开。`gsp/irqqueue.om` 通过所持有的捕获驱动现有的 `drvstep`。其序列器结果 2 表示工作已分派，**而不是** IRQ 锁定。锁定只能来自实际发生、经过验证且使锁定生效的线路事件，也不会作为成功处理的消费者发布。失败即隔离；在一次结果不确定的存储之后，不会推断出任何游标回滚、语义重试或回收。
* `gsp/irqtypes.om`、`irqlease.om` 和 `irqprovider.om` 将租约和 MMIO 区间绑定到同一个代次/后备标识。串行化的处理程序/等待者所有者恰好退役一次；过期所有者、重复关闭、无效的对齐/范围以及锁定后的 MMIO 都会被拒绝。这些名义类型不提供进程隔离，不是编译器强制的线性性，也不是并发/线程安全的实现。
* 撤销会在禁用/取消/设备停止请求**之前**关闭准入。同步要求禁用/取消已被确认，且没有处理程序、等待者或持有的捕获。静默是一项独立的、由后端负责的证明，针对确切的撤销纪元/后备存储，在独立建模的排队/设备工作结束之后给出。只有在此之后，中断区间/事件源才能关闭。已发布的 DMA 会被保留。
* `gsp/irqvfio.om` 是真正的 Omega UAPI 后端：借用且已证明的设备 fd、经过检查的 BAR 区域、经过检查的 IRQ 索引/向量范围/能力、自有的非阻塞 eventfd、bind/mask/unmask/disable 以及等待取消。绑定和屏蔽不是原子操作；启用前的通知只是提示，不代表处理程序已准入或已完成。含糊的注册/禁用/关闭失败会保留所有权；关闭绝不会针对可能已被复用的数字 fd 重试。该提供者从不打开路径、绑定 PCI 设备、复位设备或关闭其借用的设备 fd。
* `tests/irqvfio_ref.py` 仅用于验证。它在子进程的 memfd 上拦截该子进程自己的 VFIO 请求，验证真实内核返回 ENOTTY，然后提供一个独立建模的 UAPI 响应。实际的 eventfd/read/write/wait/mapping 操作仍是内核操作。这里运行的是打包的 UAPI/所有权和失败顺序，**而不是**物理 VFIO 设备、GSP 或 QEMU-system 设备。
* `gsp/irqctl.om` 组合了现有的 IRQ 策略、有序接收和类型化所有者。锁定在清理之前即已粘滞，并禁止之后的 MMIO。组合模型依次处理 CPU 序列器、INIT_DONE 和随后生效的锁定；它会撤销、同步、观察到过早空闲被拒绝、等待建模的设备工作完成，只关闭中断存储，并保留已发布/已隔离的 DMA 内存区。

重点门禁（全部仅用于验证）：

| 门禁 | 独立的正向/边界用例 | 可编译的行为变异体 |
|---|---:|---:|
| `tests/irqqueue_host.sh` | 15 | 10 |
| `tests/irqlease_host.sh` | 117，其中包括 21 个具名边界 | 12 |
| `tests/irqvfio_host.sh` | 21 | 10 |
| `tests/ogd_host.sh` | 原生与 QEMU-user 组合，各 7 个物理拒绝 | 6 |
| `tests/irqcmd_host.sh` | 12 | 5 |

当前凭证：`tests/ogd-host-receipt.txt`。硬件层级仍为 **NOT_RUN**。

#### 剩余的 CUDA 栈驱动缺口和下一个可达事项

对照 CUDApp `ROADMAP.md` 第 1 节（位于 `575ba1884e91abf5c62c3dbc8229975d5fa2531b`），`nvidia.ko` 一行仍为 BUILDING：物理 BOOT_42 标识尚未读取，没有获授权的芯片窗口，物理固件/引擎启动以及一致的 RPC/DMA/IRQ 鉴定都还缺失，且 `nvrm/` 客户端仍在使用 NVIDIA ioctl。此模型不会迁移该客户端，也不会鉴定另外两条驱动路线中的任何一条。`nvidia-uvm.ko` 一行同样仍为 BUILDING：仍需要物理 MMU/TLB/故障/重放服务及其一致性/生命周期/完成证据。签名的 NVIDIA GSP 固件按设计仍是显式的外部依赖；显示模块不在本计算驱动范围之内。

下一个主机可达的 UVM 交接已经**开始并已运行**：`iqcommand(op,seq,va,pa,flags)` 接受一个有序的、含八条记录的模型队列，每条记录有五个小端 u64 字段（40 字节）。本地操作 1 是重放，操作 2 是失效；它们**不是 GSP RPC 标识符**。`gsp/irqcmd.om` 捕获一条不可变记录，要求以其确切序号确认一次，处理回绕/满/重复控制，并在不发布未确认消费者的情况下撤销。队列接受和消费者确认**并不等于 MMU/TLB 完成**。UVM 页表/服务实现仍归 UvmOmega/UvmService 通道负责；这里不主张任何 UVM 所有权或硬件鉴定。


## 驱动单元（已在主机上运行）

现有单元移植自 aienux PR #441 的 C 代码或固定版本的厂商契约。每个门禁都会把 Omega 的输出与一个独立的、仅用于测试的参考实现进行比较；变异体必须表现出可观察的行为差异，而不能只是编译或配置失败。

| 单元 | 移植来源 | 门禁 | 变异体 |
|---|---|---|---|
| `gsp/mmio.om`、`gsp/sim.om`（经由 SEC2 的寄存器级 GSP 启动、运行时 PM 门禁、SEC2+GSP falcon 模拟器） | `gpu/gsp_mmio.c`、`gpu/gsp_sim.c` | `tests/mmio_diff.sh`、`tests/pm_gate.sh` | `tests/mutants-mmio.sh` |
| `gsp/sysinfo.om`（GSP_SET_SYSTEM_INFO 载荷） | `tools/ck_gsp_sysinfo_encode.c` | `tests/sysinfo_diff.sh` | `tests/mutants-sysinfo.sh` |
| `gsp/seq.om`（GSP_RUN_CPU_SEQUENCER，CPU 端） | `gpu/gsp_seq.c` | `tests/seq_diff.sh` | `tests/mutants-seq.sh` |
| `gsp/sha2.om`、`gsp/inflate.om`、`gsp/fw.om`、`gsp/bindata.om`、`fwprep.om`（固件输入） | `ck_gsp_fw_inspect.c`、`ck_gsp_bindata_extract.c`、`argus/sha256.c` | `tests/fw_diff.sh` | `tests/mutants-fw.sh` |
| `chan/gmmu.om`、`chan/mem.om`、`chan/chan.om`、`chan/sim.om`（页表、缓冲区、通道；仅模拟器模式） | `gpu/gmmu.c`、`gpu_mem.c`、`gpu_chan.c`、`gpu_sim.c` | `tests/chan_diff.sh` | `tests/mutants-chan.sh` |
| `chan/dma.om`，即 `chan/gmmu.om` 的自有后端（Linux 用户态 VFIO；不是内核模块） | Linux VFIO ABI 和固定版本的 Omega 句柄契约 | `tests/dma_host.sh` | 同一门禁中的 11 个可编译的所有权/顺序/范围/错误变异体 |
| `chan/params.om`（面向 GSP-RM 的 RM 分配/控制记录，NVIDIA 580.173.02 布局） | NVIDIA 头文件 | `tests/params_diff.sh` | `tests/mutants-chan.sh` |
| `gsp/rpc.om`、`gsp/boot.om`（SWAP_RX 传输帧、启动握手、关联的 RM 事务和隔离；仅重放） | `dev/gb10_gsp_boot.c` 和固定版本的厂商协议 | `tests/rpc_diff.sh` | `tests/mutants-rpc.sh` |
| `gsp/arena.om`、`gsp/connect.om`（有界的 WPR/libos/log/radix/FMC/COT 组合以及预启动队列挂接） | `dev/gb10_gsp_boot.c` | `tests/arena_diff.sh` | `tests/mutants-arena.sh` |
| `gsp/sec2.om`、`gsp/sec2sim.om`、profile-2 `gsp/arena.om`（GB20B 安全启动/COTv2/MSGQ 冷启动生产候选版本） | NVIDIA 580.173.02 SEC2 GB20B HAL | `tests/sec2_host.sh` | `tests/mutants-sec2.sh` |
| `gsp/profile.om`、`gsp/transport.om`、`gsp/notify.om`、`gsp/service.om`（经过检查的映射队列机制和调用方泵；不是生产准入） | 固定版本的厂商 SWAP_RX/通知机制，加上显式的主机对等方 | `tests/transport_host.sh` | 可编译的传输/通知/服务变异体，外加生成栅栏检查器的负向对照 |
| `gsp/dispatch.om`（整流预校验和显式的主机序列器执行；硬件拒绝） | 固定版本的厂商序列器加上 aienux 序列器 | `tests/dispatch_diff.sh` | `tests/dispatch_mutants.sh` |
| `chan/complete.om`、`chan/rmchan.om`（信号量进度和异步 RM 生命周期；没有全局空闲证明） | 固定版本的 NVIDIA 头文件和独立的 C 裁判程序 | `tests/complete_diff.sh`、`tests/rmchan_diff.sh` | `tests/mutants-complete.sh`、`tests/mutants-rmchan.sh` |
| `gsp/irq.om`、`gsp/irqsim.om`（有界的 GSP IRQ 排空策略和显式模型；没有物理 IRQ 提供者） | 固定版本的厂商 pending/ack/lockdown 契约和独立的 C 裁判程序 | `tests/irq_host.sh` | 同一门禁中的 14 个可编译的行为变异体 |
| `uvm/fmt.om`、`uvm/pt.om`、`uvm/fault.om`（Blackwell VER3 页表、32 槽 VA 分配器、映射/解除映射、NVC369 故障重放；仅主机，不含设备字） | open-gpu-kernel-modules 580.173.02 的 VER3 字段位置，只读；不是 `chan/gmmu.om` 的移植 | `tests/uvm_diff.sh` | `tests/mutants-uvm.sh` |
| `uvm/range.om`、`uvm/ring.om`、`uvm/resident.om`、`uvm/service.om`、`uvm/ioctl.om`（有界的 UVM 服务，不含设备字） | 自研的区间/驻留策略、公开头文件的字段位置，以及由主机 cc 测得的 ioctl ABI；Python 仅作为独立的测试参照基准 | `taskset -c 10-14 nice -n 10 python3 tests/uvms_check.py --mutants` | 每个新单元两个可编译、可终止、产生字节差异的变异体 |
| `uvm/endpoint.om`、`uvm/notify.om`（每次打开独立的 CUSE 工作进程传输，以及名义上的模型故障 eventfd 绑定） | 自研 Omega，以及由主机 cc 测得的 Linux FUSE/CUSE ABI；Python 假内核和 C 消费者仅用于测试 | `taskset -c 10-14 nice -n 10 python3 -u tests/uvme_check.py --mutants` | 精确大小、跨客户端路由、过期句柄、继承的 fd、工作进程死亡 SIGPIPE、通知计数和已关闭令牌变异体 |
| `rm/{ioctl,handles,memory,model,uvmclient,import,dispatch,endpoint}.om`（RM escape 服务和按令牌导入的、每次打开独立的 CUSE 命名空间；仅限显式 HOST_MODEL） | NVIDIA 580.173.02 ABI/路由和带标签的夹具、现有的 `chan/params.om`/`gsp/rpc.om`；独立的 Python 模型和未修改的 CUDApp 客户端 | 在下文隐藏设备的命令下运行 `tests/rme_check.py --mutants` 和 `tests/rms_check.py --mutants --client /tmp/ogd-cudapp-client` | 十个结构类和十个服务类的可编译变异体、独立模型红色对照以及夹具拒绝 |


该服务叠加在草案 [#10](https://github.com/aien-dev/omega-gpu-driver/pull/10) 之上，即位于 `4917e4e218e392526351e05b9169bd00679ac724` 的 `feat/uvm-page-tables`。它组合了草案 [#11](https://github.com/aien-dev/omega-gpu-driver/pull/11)（其本身基于 #9）中**仅模型**的命令队列，固定在 `b06b3f9a3dd1e74a3099350760cb3d26a3f33577`。`UVM_QUEUE_ROOT` 用于定位包含该提交的检出；门禁读取其中已提交的队列单元，而不是可变的工作文件。`UVM_OMC` 必须与 #10 的 omc SHA `2c82480596bbdc50cda9626866209ef662d5834f278f839ff4ce0250c495029f` 一致。`OGKM` 用于定位位于 `20e4e6e19cc26ba47b5cbe23130a396be100c427` 的只读 580.173.02 头文件检出，供 `cc` 的 offsetof 参照基准使用。默认值与各通道的检出一致；不会链接任何驱动二进制或 NVIDIA 实现。容量、入口点、线路格式、拒绝规则和 NOT_RUN 芯片运行手册见 DESIGN 第 6 节。命令队列接受的是本地的重放/失效**记录**，而不是物理 GSP RPC。一条记录被接受或消费，并不能证明重放、TLB 失效、一致性操作或安全的物理内存回收已经完成。ioctl 分派器是服务器端模型，不是 Linux `/dev/nvidia-uvm` 端点。

端点后续工作是 `feat/uvm-endpoint`，叠加在位于 `e7aa07f34f5156b0ae129378f4aa46df6be11375` 的草案 [#12](https://github.com/aien-dev/omega-gpu-driver/pull/12) 之上。`uvm/endpoint.om` 通过 `sidispatch` 在隔离的派生工作进程中承载这八个 ioctl，每个打开的文件描述对应一个命名空间。复制或继承的 fd 有意共享其命名空间；独立的打开则不共享。生产传输完全是 `.om`，没有 C 或 Python 回退。它额外依赖的编译器是草案 [omega-mv#1045](https://github.com/aien-dev/omega-mv/pull/1045)，源码 `78122a72a7bb7129271088b30093e8b3b9b52f8d`，omc SHA256 `734bf4f3f858d56288902700cf581cdbaa4a24d1b3254a2beea014aaccf0fa38`，用于主机 `eventfd`。较早的服务/页表编译器固定版本保持不变。

端点门禁针对一个独立的假内核字节参照基准和两个并发客户端进程，运行真实的 Omega 进程、套接字和 eventfd。它从不打开设备。`--emit-dir /tmp/omega-uvm-endpoint` 会为 DESIGN 第 7 节中单独授权的 CUSE 运行手册保留通过测试的二进制。真实的 CUSE ioctl 跳转为 **NOT_RUN**（`/dev/cuse` 不存在）；可信的 RM 后备解析、物理 IRQ/TLB 效应、硬件安全的拆除和芯片鉴定均为 **NOT_RUN**。`--cuse` 从不凭空编造后备 PA，因此在没有可信 RM 所有权时 MAP 会拒绝。没有任何操作会安装 `/dev/nvidia-uvm`、替换模块或关闭 ROADMAP 中的这一行。

`fwprep FWFILE OGKMSRC OUTDIR` 读取签名的 `gsp_ga10x.bin`（未修改）和 NVIDIA 开源的 bindata 表，并写出 `fmc.img`、`fmc.hash`、`fmc.pubkey`、`fmc.sig`、`bl.img`，最后写出 `fw.manifest`。除模拟器（模式 0）之外的通道操作都会触发陷阱；在 GB10 上它们通过 GSP RPC 进行。

硬件后备的假设现在是显式的：`mmwinit` 保留模拟器数组；`mmwalloc` 拥有共享的匿名 `mapnew` 内存，CPU 访问使用活动句柄加偏移。IOVA、CPU 基址和 GPU VA 互不相同。`mmwdmap` 在 `mmwpublish` 之前完成映射；已做 DMA 映射但从未发布的窗口，会在释放后备存储之前解除其记录的整个范围的映射。从未映射过的后备存储直接释放。纪元检查会拒绝过期的使用者。发布是粘滞的：超时、不确定的映射/完成以及部分或意外的解除映射结果，都会使后备存储被隔离。目前没有文档化的空闲证明 API，因此已发布/已隔离的后备存储无法回收或复位。调用方独占容器/进程的生命周期；这并不是崩溃安全的隔离。确切的状态契约以及将来所需的 GSP 发布调用点，见 `DESIGN.md` 第 4 节。

`OMC=/path/to/pinned/omc sh tests/dma_host.sh` 通过 23 个主机重放/边界用例、真实无效 fd 下的 MAP_DMA 重试/丢弃拒绝，以及 11 个可编译的负向对照变异体。真实后端只运行匿名主机内存和无效 fd -1；DMA 成功/错误传输是显式的、仅用于测试的链接期重放。不执行任何设备打开/释放、DMA、硬件 MMIO 或复位。单独的模拟器差分在 391 行上保持字节一致。硬件：**NOT_RUN**。

仅用于测试的裁判程序和测试框架（已披露；从不链接进驱动）：`tests/seq_ref.c` 和 `tests/params_ref.c`（C）、由差分脚本重新构建的 aienux C 工具，以及 `tests/` 中的 shell 脚本。构建和测试路径中的主机工具：`sh`、`git`、`sha256sum`、`cc`、QEMU 8.2.2、busybox、zstd、cpio、gzip。

### RM 端点：IMPLEMENTED / HOST_EXERCISED，不是已部署的 nvidia.ko 替代品

服务后续工作叠加在位于 `742afd90` 的草案 [#14](https://github.com/aien-dev/omega-gpu-driver/pull/14) 之上。`rm/omc.pin` 保留种子自举服务编译器的 SHA `2c82480596bbdc50cda9626866209ef662d5834f278f839ff4ce0250c495029f`。该可执行文件要求显式给出 `--fake --host-model rm/host-model.fixture`。夹具是合成的，并标记为 **HOST_MODEL**，不是抓取结果或设备真值。它的 GR 静态响应使用真实的 GSP_RM_CONTROL RPC（76）；本地厂商清单/缓存调用在本地处理，不会分配虚构的 RPC ID。DESIGN 第 8 节引用了确切的 OGKM 580.173.02 路由和限制。

在本仓库之外准备一个**未修改的**只读消费者检出：

```sh
git -C /path/to/CUDApp worktree add --detach /tmp/ogd-cudapp-client origin/feat/c4-streams-submit
# Acceptance source pin: 16f11c47fa9587349b607d5ed174113b6fc9b504
```

所有测试、变异体、差分和编译出的消费者都在隐藏设备节点的情况下运行：

```sh
AIEN_TEST_CPUS=10-14 RM_OMC=/path/to/the/pinned/service/omc \
OGKM=/path/to/open-gpu-kernel-modules-580.173.02 \
bwrap --dev-bind / / --dev /dev --proc /proc -- \
  taskset -c 10-14 nice -n 10 python3 -u tests/rme_check.py --mutants

AIEN_TEST_CPUS=10-14 RM_OMC=/path/to/the/pinned/service/omc \
OGKM=/path/to/open-gpu-kernel-modules-580.173.02 \
bwrap --dev-bind / / --dev /dev --proc /proc -- \
  taskset -c 10-14 nice -n 10 python3 -u tests/rms_check.py \
    --mutants --client /tmp/ogd-cudapp-client
```

第一个门禁测量厂商布局、比较句柄行为并执行结构性 C 消费者。第二个门禁将页/映射策略与 Python 参考实现进行比较，消灭十个可编译的服务变异体，拒绝一个故意出错的参照基准以及损坏/未标记的夹具，并使用经过检查的 Omega 客户端策略构建并运行固定版本的**未修改** `nvrm.c`。只有它的 OS 传输由 C 假内核（`CUDAPP_NVRM_TEST_TRANSPORT=1`）插入替换。它完成打开、分配、控制、CPU/DMA/UVM 映射、一次 CPU 字节往返、释放和关闭。匿名 CPU 后备存储只存在于这个测试内核中；它不是真实的设备后备存储。

| 调用 | 状态 |
|---|---|
| CARD_INFO；GET_ID_INFO_V2；GR_GET_INFO；GET_CLASSLIST；GET_GID_INFO | SERVED_HOST_MODEL |
| MEMORY_SYSTEM / VIRTUAL / LOCAL_USER；USERMODE_A/B 分配 | SERVED_HOST_MODEL |
| CPU MAP / UNMAP；DMA MAP / UNMAP；VID_HEAP_CONTROL INFO | SERVED_HOST_MODEL |
| REGISTER_FD（仅限由活动端点签发的令牌） | SERVED_HOST_MODEL |
| CHECK_VERSION_STR（`ogd HOST_MODEL/1`，不是 NVIDIA 标识） | SERVED_HOST_MODEL |
| OS 事件分配/释放；未知的类/控制；不支持的堆函数 | REFUSED |
| 物理后备、锁页、真实门铃、内核 CUSE 跳转、在线 GSP/RM、VFIO、芯片鉴定 | NOT_RUN |

分配器拥有 1024 个页，跟踪句柄/映射引用计数，拒绝重叠和所有权违规，并在级联释放时回收 RM/UVM 映射和页。导入会为同一个命名空间建立别名，源描述关闭时不会销毁该命名空间。Python/C 仅作为测试参照基准；端点策略和工作进程都是种子自举 Omega。新凭证：`tests/rms-host-receipt.txt`。历史凭证 `tests/rme-host-receipt.txt` 和 `tests/rme-shared-receipt.txt` 保持不变。

## 启动镜像与 RPC 重放边界

新实现是种子自举的 `.om`，而不是藏在包装器后面的 C 驱动。它复用现有的 `siout` 系统信息编码器和 `pabuf`/`palen` 分配/通道编解码器。`brmalloc`、`brmctrl` 和 `brmfree` 冻结一个待处理请求，并把这些字节送入队列编解码器；被接受的成功回复会填充 `pareply`。头部成功和 RM 主体状态是两项独立的检查。失败的回复不会改变消费者的回复缓冲区。硬件 `chan/chan.om` 的 bind/disable/idle 仍会触发陷阱。

`arbuild` 将完整的 WPR/libos/日志页表/缓存参数/共享队列/radix3/引导加载程序/签名/FMC/FMC 参数/COT 镜像组合到 `arbuf` 中，大小受 `arcap <= 16777216` 限制；输入暂存区 `arin` 有相同的固定上限。`arsrc/arslen[0..7)` 用于选择 ELF、RM 签名、引导加载程序、FMC、FMC 哈希、FMC 密钥和 FMC 签名。`arcfg[0..10)` 携带显式的配置档、DMA 宽度、堆 IOVA/大小、GPU 实例、regkeys、引导加载程序代码/数据/清单偏移以及序列化注册表长度。`aroff/arsize` 描述所有区域；`arcmd/arstat` 是队列偏移，`araddr 15` 是 FMC 参数的 IOVA，`arcot/arclen` 是 COT 数据包，`artail` 是它的 EMEM 尾部。只要状态非零，输出即无效。注册表输入是规范的、有界的 PACKED_REGISTRY_TABLE 字节，而不是外部运行时。`arboot` 将此镜像的预启动队列计数器直接连接到启动握手，无需重建队列。

`gsp/owned.om` 将构建过程连接到自有的后备存储：只有在 IOVA 窗口、启动代次和未发布的 OWN/DMA 生命周期都匹配时，`arstage(epoch)` 才会通过经过检查的映射句柄复制确切的内存区字节。它从不发布，也从不通知硬件。`arlose(epoch)` 将被隔离的启动重放与对应的已发布后备存储的保留关联起来；它不能解除映射或回收该存储。最终的组合主机门禁 `sh tests/boot_dma.sh` 使用显式的链接期 DMA 参照基准、真实的匿名映射以及整个内存区的精确比较。暂存变异体和隔离变异体都能被检测出来。它的凭证是 `tests/boot-dma-host-receipt.txt`；这不是设备端点或栅栏。

主机凭证是 `tests/gsp-host-receipt.txt`：精确的发送方帧和启动状态/拒绝对照；五个完整的内存区夹具（包括多级 radix 和 DWORD/二进制/字符串注册表）；31 个无效的内存区夹具；19 个 RPC 变异体和 12 个内存区变异体。构建/配置失败以及意外的运行时陷阱不计为已检测到的变异体。这些测试使用合成的签名字节输入，并非有效的固件认证或固件执行。

队列布局采用非机密计算的 NVIDIA 580.173.02 协议：SWAP_RX、独立的元素序号和 RPC 序号、实际的对齐填充校验和验证、有界的回绕槽位以及整槽捕获。RM_ALLOC 有意将附加的参数排除在逻辑长度和校验和之外，与 `rpc.c:11194-11228` 的做法相同。这些尾部字节既不经过认证，也不计入校验和。支持的分配参数上限为 3984 字节；超大或续传请求会被拒绝，而不是被截断。这不是密码学意义上的信任边界。

启动重放要求依次具备：预启动系统信息和可选的非空注册表、显式的对等队列创建、INIT_DONE、SET_GUEST_SYSTEM_INFO 版本握手，然后是符合所提供预期大小的 STATIC_INFO。私有握手结果是一个 NV_STATUS：零表示成功（`rpc.c:8764`）；它不是版本值。版本重新协商会直接拒绝，而不是猜测。CPU_SEQUENCER 会挂起所收到的那个事件，直到通过 `gsp/dispatch.om` 分派了匹配的代次/事件令牌。完整的流在执行前预先校验；不会伪造完成，也不会凭空构造确认 RPC。

`REPLAY_READY` 只是主机状态，绝不是生产环境的解析器能力。等待预算按调用方轮询次数计，而不是按经过的时间计；无关事件不会补充预算。发布超时或损坏/无法关联的回复会隔离该重放，并保留待处理的标识。迟到的回复无法将其变为成功。`breset` 只处置重放镜像，并在映射传输已绑定时拒绝执行；它不能复位硬件、证明空闲、解除 DMA 映射或授权回收。未发布时因队列已满而拒绝，不会消耗序号。

该内存区的 GB10B/SEC2 配置档对于 Spark 目标仍未经验证。`gsp/profile.om` 分类的是已发布的 BOOT_42 架构/实现字段，而不是实测设备：厂商的 `nv_ref.h:149-182` 和 `nv_arch.h:51,111` 将其标识为 GB1XX/GB10B；生成的 FSP/SEC2 HAL 选择逻辑选用 SEC2/FMC COTv1，`nv-firmware-chip-family-select.h:58-62` 选择 `gb10y`。选择配置档时不会打开任何设备。

使用确切的 C 参考检出和固定版本的编译器运行仅限主机的命令：

```sh
AIENUX=<aienux-c5bb3a4b> OMC=<compiler-397e6704>/seed/out/omc sh tests/rpc_diff.sh
AIENUX=<aienux-c5bb3a4b> OMC=<compiler-397e6704>/seed/out/omc sh tests/mutants-rpc.sh
AIENUX=<aienux-c5bb3a4b> OMC=<compiler-397e6704>/seed/out/omc sh tests/arena_diff.sh
AIENUX=<aienux-c5bb3a4b> OMC=<compiler-397e6704>/seed/out/omc sh tests/mutants-arena.sh
```

参考固定版本：aienux `c5bb3a4b9898257658aba0b7178a3c73a0371c27`；NVIDIA `20e4e6e19cc26ba47b5cbe23130a396be100c427`（标签 `580.173.02`）；编译器 `397e67040fb74853c6814097fe02ae4e1ebd6f66`，sha256 记录在 `tools/omc.pin` 中。编译器 PR #878 和 #890 是待合并的依赖，而不是已合并的编译器能力。新的独立 C 裁判程序仅用于测试，使用 Ubuntu GCC `13.3.0-6ubuntu2~24.04.1` 编译；它从不链接进 `.om` 产物。Python `3.12.3` 只负责协调精确的参照基准比较和临时的变异副本。它不生成任何生产字节，在驱动运行时中没有任何角色；种子自举的 `.om` 已经完成编码。现有的 shell、coreutils、git 和 cc 仍是已披露的验证工具，而不是驱动的运行时依赖。

### 独立执行仍需完成的工作

硬件为 **NOT_RUN**。Linux 进程映射机制现已与主机重放绑定分开实现：只链接 `gsp/replay.om` 或 `gsp/transport.om` 之一（同时链接 `gsp/profile.om` 和 `gsp/notify.om`）。不存在隐式的传输回退。`qtattach` 要求确切的已暂存、已发布的自有映射纪元和启动代次。`rqprep`/`rqcommit` 将构建与发布分开；过期令牌无法再次发布。

`qtsend` 只写入自有槽位，用对齐的 `mapset` 发布命令 writePtr，然后向 PGSP_QUEUE_HEAD(0) 写入零。`qtsnap` 获取对等方的 writePtr，只捕获其有界的不可变前缀，`qtaccept` 在发布主机 readPtr 之前校验该捕获。SWAP_RX 的游标所有权得以保留。语义层面的 RPC 拒绝可能发生在传输层消费之后，此时会进行隔离，而不会回滚已经发布的游标。发布后的通知失败属于结果不确定，而不是可以重试的未发送请求。超时或出错时，已绑定的映射会继续保留。

`gsp/service.om` 提供 `drvstep useRM`，这是一个串行化的泵，会先分派被挂起的序列器事件，再允许启动策略或 RM 策略继续。`drvprep appVersion b0 b1 b2 b3` 将确切组合好的 COT/FMC 参数输入复制到现有 MMIO 启动序列器的输入缓冲区。它既不调用该序列器，也不授权设备效应；固件 appVersion 是经过校验的调用方输入。没有任何主机夹具会调用硬件模式，也没有添加生产解析器。

固定版本的进程编译器用 DSB SY 包围每次对齐的 `mapget`/`mapset`。这能保证访问顺序，但不能建立缓存一致性、内存属性、缓存维护、中断送达或设备完成。批量 mapread/mapwrite 是普通复制，从不是游标访问。主机对等方和指令检查都无法鉴定这些设备属性。致命的映射故障不是可恢复的状态，进程本地的隔离也不是崩溃安全的隔离。

映射传输、序列器分派、RM 通道和完成这几部分的主机凭证是 `tests/transport-host-receipt.txt`（全部 27 个 `tests/*.sh` 脚本、精确的哈希和工具版本）。`tests/window_sim.sh` 要求 `build/omc` 为 `tools/omc.pin` 中指定的编译器。

`chan/rmchan.om` 将现有的分配编解码器连接到异步 RM 的层级/调度/禁用/释放；`chan/complete.om` 使用 Blackwell 的完成信号量释放，从不使用并不存在的 USERD GPGet。`chprep` 只分配并编码通道后备存储（状态 2，已准备）：`rmbind` 只接受已准备的通道，仅凭调度 ACK 即可使其进入可提交状态（状态 1），禁用 ACK 则使其回到已准备状态。`chcreate` 保留旧版模拟器绑定，该绑定会拒绝自有映射。主机跟踪显示已排空，并不能证明 GSP 已停止访问启动内存区，也绝不授权回收该内存区。无论主机权限标志如何，硬件序列器分派都会拒绝：此固定版本中没有类型化的 MMIO 租约/区间，也没有特定引擎的核心效应。仅有完成信号量的进度并不等于缓存/引擎完成：厂商的 WFI/membar 序列是另一个必需的效应边界，既不由 CPU 栅栏提供，也不能从观察到的信号量值推断出来。

当前的编译器配置档是 Linux 进程 ELF/VFIO，而不是 Linux 内核代码。由 Linux 承载的 `.om` 用户态驱动可以替换 NVIDIA 模块，同时保留 Linux 的 VFIO/IOMMU 服务；但它不是 Omega 内核模块，也不是 Linux 的替代品。此固定版本不提供内核调用/陷阱 ABI、重定位/链接配置档、内核拥有的分配/资源区间、有序的 DMA/MMIO，或 IRQ/工作队列生命周期。拟议的类型化内核效应是另一个待处理的编译器扩展，而不是已实现的信任路径。实际的设备标识、一致的 DMA 所有权、固件认证、硬件启动/RPC、引擎复位/停机、中断处理以及文档化的全局空闲/恢复，仍需要在这些边界上实现并鉴定。没有采用任何 C/Rust 运行时替代品。

## 在 GB10 上（仅限获授权的独占窗口）

`window/README.md` 就是操作流程：W0 只读检查，W1 在暂不加载 nvidia.ko 的情况下重启，W2 绑定到 `vfio-pci`，W3 `build/w0 000f:01:00.0 20`，W7 释放，然后 R 恢复 nvidia.ko 和常驻的 35B。`tests/window_sim.sh` 针对模拟机器原样运行这些脚本，`tests/mutants-window.sh` 检查它能否发现每一个被移除的安全步骤。以上内容都尚未在 GB10 上运行。

W3 的预期结果：配置 vendor/device 为 0x2e1210de（lspci 报告 [10de:2e12]），且映射与 pread 的值一致。BOOT_0 的架构字段（位 28:24）定义在 nv_ref.h:129-136（GB100 0x1A，GB200 0x1B）；GB10 实际报告哪个值，正是本次运行要测量的，而不是本仓库所断言的。

## 人类主导的智能体工程

开发遵循人类主导的智能体工程（HDAE）：由人类定义目标、架构、约束、验收标准和停止点；智能体在这些边界内实现、执行检查、诊断失败并修订。人工审查对主张、验收和发布决策负有责任。

关于文档化的方法和一个系统软件案例研究，见 Gregory M. Kurtzer，[*Ginux: Building an Independent Kernel That Runs Linux Userspace through Human-Directed Agentic Engineering* (2026)](https://doi.org/10.5281/zenodo.23682548)。这不会改变仅限 QEMU 的状态，也不授权任何设备操作。

## 统一内存页表（2026-11-05）

`uvm/` 是面向 Blackwell VER3 格式的主机页表构建器。它为 HOST_EXERCISED。它不能替代 `chan/gmmu.om`，不含设备字，也不会打开 `/dev/nvidia*`。本节中的任何内容都没有在 GB10 硬件上运行过。芯片鉴定为 **NOT_RUN**。

主机门禁，核心 10 至 14：

    taskset -c 10-14 nice -n 10 sh tests/uvm_diff.sh
    taskset -c 10-14 nice -n 10 sh tests/mutants-uvm.sh

第一个命令使用任务分配的固定版本 `omega-mv` `e5b32567` 进行编译，omc sha256 为 `2c82480596bbdc50cda9626866209ef662d5834f278f839ff4ce0250c495029f`，并用 `tests/uvm_check.py` 检查跟踪结果。该检查器不调用 Omega 二进制。它遍历转储出的 qword，重建每个 32 字节的故障数据包，并重新计算每个状态。2026-11-05 的观测结果：退出码 0，`uvm_check: PASS (503 lines, independent walk)`。第二个命令要求先有该基线，会拒绝翻转了一个半字节的转储，并消灭五个可编译的变异体（PTE aperture 偏移、对齐保护、已映射页重叠、不可重放故障、预留重叠）。2026-11-05 的观测结果：退出码 0，`mutants-uvm: PASS (baseline green, gate killed, 5 mutants killed)`。

该门禁不使用 `tools/omc.pin`。那个固定版本是 VFIO 编译器。这些单元不调用 `vfioctl` 或 `vfiomap`。

芯片运行手册：本单元中没有任何可以指向 GPU 的命令。只有在 omega-gpu-driver 拥有经过鉴定的页表安装路径之后，后续的独占窗口才能将一个 32 字节的实例故障缓冲区条目与 `tests/uvm_check.py` 的解码结果进行比较。该比较为 **NOT_RUN**。不要打开 `/dev/nvidia*`，不要获取 `/tmp/aien-gb10.lock`，也不要把主机上的 PASS 当作鉴定。确切缺少的门禁是 Drake 的独占窗口，以及经过鉴定的实例 MMU 安装路径。见 `DESIGN.md` 第 5 节。

## 许可

Apache-2.0；见 `LICENSE`。`NOTICE` 注明了 NVIDIA open-gpu-kernel-modules 580.173.02（MIT），寄存器偏移、结构布局和常量均引用自该项目。任何成为 Linux 内核内代码的部分将改用 `MIT OR GPL-2.0-only`。
