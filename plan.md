## 研究目标

设计一个通用的静动态联合可视化插件，使现有软件工程方法能够根据当前任务及分析需求，按需获取不同类型的软件工程图，并验证该插件在不同任务、不同基础框架下的有效性与通用性。

## 背景

- 近年来，基于大语言模型的软件工程方法已经能够通过代码搜索、源码阅读、命令执行等方式完成复杂的仓库级软件工程任务。
- 然而，软件系统并非简单的文本集合，而是由具有复杂依赖关系、交互行为和数据传递关系的程序实体组成。现有方法主要通过文本获取代码信息，需要在多轮探索过程中逐步建立对软件系统的理解。
- 在传统软件工程中，开发人员通常借助类图、调用图、时序图、数据流图等图形化表示，从不同维度理解复杂软件系统。
- 随着多模态大语言模型的发展，软件工程 Agent 也具备了直接获取和理解视觉信息的可能性。
- 已有研究始利用仓库图、结构化代码表示或视觉信息辅助软件工程任务，初步体现了显式程序关系对于仓库理解的价值。

## 现有方法局限

- 现有软件工程方法主要通过搜索和阅读源码获取信息。跨文件、跨模块的程序关系分散在大量代码和执行日志中，模型需要经过多轮探索和推理才能建立对这些关系的理解，可能产生额外的推理开销和信息理解偏差。
- 现有图增强方法主要关注代码包含关系、模块依赖关系、函数调用关系等静态信息。虽然这些信息能够辅助代码检索和仓库导航，但难以直接反映程序实际执行时的调用顺序、数据传递、对象状态变化和异常传播等行为。找到相关代码并不意味着充分理解其运行行为，而后者对于缺陷定位、程序修复和测试生成同样重要。
- 不同软件工程任务及其执行阶段对程序信息的需求存在差异。单一类型的仓库图难以满足所有分析需求。如何将多种互补的软件工程图统一提供给现有方法，并使其根据当前需求自主选择合适的视图，仍值得进一步研究。
- 现有研究已经探索了结构化程序信息和仓库可视化的作用，但静动态联合信息以视觉形式提供时，是否比等价文本更加有效，以及这种增强能力能否迁移至不同的软件工程任务和基础框架，仍需要系统评价。

## 改进思路

针对上述问题，提出一种**面向仓库级软件工程任务的静动态联合可视化插件**，从以下四个方面进行改进。

| 改进方向 | 具体思路 |
| --- | --- |
| 静动态联合分析 | 结合静态代码结构与动态程序执行信息，从多个维度建立对软件系统的理解 |
| 多视图视觉表示 | 将程序信息转换为不同类型的软件工程图，提供互补的视觉信息 |
| 自主按需查询 | 提供统一的工具接口，由 Agent 自主决定是否使用图片、使用何种图片以及查询范围，不预设固定流程 |
| 通用插件化集成 | 将可视化能力封装为独立模块，接入不同的软件工程框架，尽可能保留原有方法的执行机制 |

## 方法简述

提出一种面向仓库级软件工程任务的静动态联合可视化插件（Joint Static and Dynamic Visualization Plug-in）。

通过静态程序分析和动态程序分析，提取代码仓库的结构关系与运行时行为，构建相互关联的多种软件工程图，并提供统一的查询接口。

对于 Agent-based 方法，由 Agent 根据当前任务需求自主决定是否使用插件、选择何种图片以及查询范围；对于 Procedural 方法，通过适配层在原有流程的适当阶段调用插件。

插件尽可能保持基础方法的核心执行逻辑不变，仅扩展其程序信息获取能力。

### **3.1 方法组成**

| 模块 | 主要功能 |
| --- | --- |
| Static Analyzer | 提取模块依赖、函数调用、类关系等静态信息 |
| Dynamic Analyzer | 采集实际调用、参数、返回值、对象状态及执行覆盖等动态信息 |
| Unified Repository Representation | 关联静态程序实体与动态执行事件 |
| Graph Retriever | 根据查询目标检索相关程序实体与局部子图 |
| Visual Renderer | 将检索结果渲染为软件工程图 |
| Plug-in Interface | 提供统一的查询接口及不同框架的适配层 |

### **3.2 候选图片类型**

| 类别 | 图片类型 | 表达信息 |
| --- | --- | --- |
| 静态 | Module Dependency Diagram | 模块及文件之间的依赖关系 |
| 静态 | Static Call Graph | 函数之间可能存在的调用关系 |
| 静态 | Class Diagram | 类的继承、实现、组合及关联关系 |
| 动态 | Dynamic Sequence Diagram | 实际调用顺序、参数、返回值及异常 |
| 动态 | Object State Diagram | 对象状态变化及方法产生的副作用 |
| 动态 | Execution Coverage Diagram | 已执行与未覆盖的代码路径 |

第一阶段优先实现静态调用图、模块依赖图和动态调用时序图，其余视图根据 Pilot Study 的结果决定是否加入。

## 实验任务与数据集

第一阶段统一使用 Python 仓库，降低静动态分析工具的跨语言适配成本。后续再考虑扩展至 Java、C/C++ 等语言。（加粗的先做，有时间再做另一个）

| 实验任务 | 数据集 | 评价指标 |
| --- | --- | --- |
| Test Generation | SWT-bench Verified | Issue Reproduction Rate |
| Test Generation | **TestGenEval-Lite** | Coverage、Mutation Score |
| Repair | **ChainSWE** | Resolve Rate |
| Repair | **SWE-bench Lite** | Resolve Rate |

## Baselines

**宿主方法**

| 实验任务 | 方法 | 发表出处 | 方法类型 | 核心机制 | 论文链接 | 仓库链接 |
| --- | --- | --- | --- | --- | --- | --- |
| Repair | mini-SWE-agent | NeurIPS 2024（关联论文） | Agent-based | 轻量级自主软件工程 Agent | Paper | GitHub |
| Repair | Agentless | FSE 2025 | Procedural | 分层缺陷定位、补丁生成与验证 | Paper | GitHub |
| Unit Test Generation | OpenHands | ICLR 2025 | Agent-based | 自主仓库探索、测试生成与执行验证 | Paper | GitHub |
| Unit Test Generation | CoverUp | FSE 2025 | Procedural | 基于覆盖率反馈的迭代测试生成 | Paper | GitHub |

**竞争插件**

| 方法 | 发表出处 | 原生实验任务 | 核心机制 | 静态信息 | 动态信息 | 文本 | 图片 | 论文链接 | 仓库链接 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RepoGraph | ICLR 2025 | Issue Resolution | 仓库级代码图构建与子图检索 | ✓ | — | ✓ | — | Paper | GitHub |
| SeeRepo | ASE 2026 | Issue Resolution | 仓库结构图可视化与自主查询 | ✓ | — | — | ✓ | Paper | GitHub |
| **Ours** | TBD | 计划覆盖三个任务 | 静动态联合可视化与多视图按需查询 | ✓ | ✓ | — | ✓ | — | — |

## **RQs**

**RQ1. Effectiveness and Generality（有效性与通用性）**

静动态联合可视化插件能否有效增强不同软件工程方法，并适用于不同的仓库级软件工程任务？

实验设计：比较不同宿主方法接入插件前后的表现。

| 实验任务 | 数据集 | 宿主方法 |
| --- | --- | --- |
| Issue Resolution | SWE-bench Verified | mini-SWE-agent、Agentless |
| Code Completion | CrossCodeEval | RepoCoder、RepoFormer、DraCo |
| Unit Test Generation | TestGenEval | OpenHands、CoverUp、SymPrompt、LSPRAG |

对照设置：Host Method vs. Host Method + Ours。

**RQ2. Comparative Effectiveness（竞争方法比较）**

与现有仓库理解增强插件相比，我们的方法是否具有更好的有效性与效率？

实验设计：固定宿主方法、基础模型及数据集，比较不同增强插件。

| 实验任务 | 对照设置 |
| --- | --- |
| Issue Resolution | Original / + RepoGraph / + SeeRepo / + Ours |
| Code Completion | Original / + RepoGraph / + Ours |

仅在竞争插件原生支持的任务上开展比较。

**RQ3. Static-Dynamic Complementarity（静动态信息互补性）**

静态结构信息与动态行为信息分别具有怎样的贡献，两者是否具有互补性？

实验设计：

| 实验设置 | 静态图 | 动态图 |
| --- | --- | --- |
| Baseline | — | — |
| Static Visualization | ✓ | — |
| Dynamic Visualization | — | ✓ |
| Joint Visualization（Ours） | ✓ | ✓ |

**RQ4. Contribution of Visual Representation（视觉表示的贡献）**

在提供相同程序信息的情况下，视觉表示相对于等价文本表示是否具有优势？

实验设计：

| 信息来源 | 文本增强组 | 图片增强组 |
| --- | --- | --- |
| 静态信息 | Static Text | Static Image |
| 动态信息 | Dynamic Text | Dynamic Image |
| 静动态联合信息 | Joint Text | Joint Image |

控制程序信息、检索机制及查询接口一致，分析视觉表示的独立贡献。

## **Discussion**

- **执行效率：** Token 消耗、API 调用次数、运行时间及费用。
- **插件使用行为：** 使用频率、调用阶段、视图类型及视图切换行为。
- **案例分析：** 可视化发挥作用的典型场景及失败原因。
- **适用范围与局限性：** 不同任务、宿主方法及程序特征对插件有效性的影响。