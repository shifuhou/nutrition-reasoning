# 营养推理引擎 (Nutrition Reasoning Engine)

一个自包含的**知识图谱 + 元路径 (meta-path)** 推理引擎，为患者推荐儿童肿瘤营养食谱，并以一条贯穿临床知识图谱的**可解释路径**说明*为什么*推荐每道食谱。

本引擎是从一个更大的营养聊天机器人中剥离出来的，以便推理核心能独立开发和测试。

## 它做什么

给定一份患者档案（年龄、性别、体重、诊断、症状、食物喜好/厌恶/过敏），它返回排序后的食谱，每道食谱都由一条或多条如下形式的**推理路径**支撑：

```
Patient → Symptom → (ClinicalRationale) → Constraint → FoodCategory → Recipe
（患者 → 症状 →（临床机制）→ 饮食约束 → 食物类别 → 食谱）
```

## 一条推理路径是怎么找到的

1. **硬过滤** —— 剔除含过敏原或禁忌食物的食谱。
2. **元路径束搜索 (beam search)** —— 只有一组固定的类型化模板才能把 Patient 连到 Recipe（见 `reasoning/recommender.py` 里的 `META_PATHS`）。束搜索每轮扩展一条边；食谱是终点。
3. **前沿剪枝** —— 当在途前沿超过 `beam_k1`（默认 20）时，按边权分数确定性地剪到 `beam_k2`（默认 5）。（这里可以接入 `llm_gate`，但**默认关闭**——见下文。）
4. **食谱级打分** —— 按食谱归并路径，累加若干条多样化的高分路径，再加上一个多锚点覆盖奖励。
5. **LLM 评判（最后一步）** —— 先保留确定性的 top-N（默认 20），然后让 LLM 对此时已完整的推理做一次**评判**：它读完每个候选的全部推理链，只保留那些理由确实站得住、值得推荐的食谱（可以少于 N 个）。

### 为什么 LLM 只在最后评判

到最后一步时，元路径搜索已经把每条推理链都物化并打好分了——*理由已固定、摆在明面上*。这正是 LLM 该出手的自然时机：不是去**编造**推理，而是去**评判**已经存在的推理。相比之下，在搜索中途剪枝前沿（第 3 步）发生在一条路径推理尚未完整之时，所以那一步默认交给确定性的边权分数。

### LLM 钩子

两个钩子在任何出错时都会回退到确定性行为，所以 LLM 永远不会破坏或阻塞流水线：

```python
from reasoning import Recommender
from reasoning.llm import make_bedrock_hooks

gate, judge = make_bedrock_hooks()              # gate 为 None；judge 在最后运行
rec = Recommender(llm_gate=gate, llm_select=judge)

# 如果你确实想要中途的 gate，再打开它：
gate, judge = make_bedrock_hooks(use_gate=True)
```

原始可调用约定（你也可以自己接）：

```python
rec = Recommender(
    llm_gate=lambda pv, frontier, k2: ...,    #（可选）搜索中途把前沿剪到 k2
    llm_select=lambda pv, recs, k: ...,       # 对完整推理做最终评判
)
```

## 两个知识图谱是怎么构建的

推理引擎运行在**两个在加载时合并成一个统一图的知识图谱**之上：

```
  KG1  临床营养本体                     KG2  食谱（来自 new_foods.pkl）
  (癌症 → 治疗 → 药物 →                      (Recipe 节点 + 食材)
   症状 → 目标/约束 → 食物)                       │
            │                                      │  共享 FoodCategory 节点
            └──────────────► unified_graph.py ◄────┘
                       (+ 每会话 Patient 叠加)
                                  │
                             recommender.py
```

`kg_schema.py` 定义共享本体：13 种节点类型（`CancerGroup`、`CancerSubgroup`、`Treatment`、`Drug`、`Symptom`、`NutrientGoal`、`Constraint`、`FoodCategory`、`Supplement`、`NutritionalRisk`、`AssessmentParam`、`FeedingRoute`、`ClinicalRationale`，外加运行时的 `Patient`/`Recipe`）和约 20 种关系类型，每种关系都带合法的 source/target。两个图都会对照它做校验。

### KG1 —— 临床营养图谱（`reasoning/extract_kg.py`）

来源：**ICCC-3** 儿童癌症分类（Steliarova-Foucher 等，*Cancer* 2005）和 **PAHO/WHO《儿童癌症营养照护指南》**（2022）。

KG1 由 **schema 引导的抽取**构建——这是一种**混合**方式，把干净的分类层级保持确定性，并*用 LLM 从论文里抽取临床知识*：

- **冻结部分**（人工整理，来自 `kg_nodes.py`）：ICCC-3 癌症分类层级（`CancerGroup`/`CancerSubgroup` + `has_subgroup`）、`Treatment` 锚点节点，以及 癌症→治疗（`treated_by`）桥。这是一个干净的外部分类表，抽取只会引入噪声。
- **抽取部分**（LLM，依据 PAHO 指南 PDF）：所有营养关系——`Drug → Symptom` 副作用、`Symptom → NutrientGoal / Constraint / 禁忌与有益食物`、`NutrientGoal → 食物`、补剂、`NutritionalRisk → 喂养途径` 等等。

  工作原理：指南 PDF 被切成页块，每块作为原生 **PDF 文档块**发给 Bedrock Claude，附带一个**由 schema 派生的 system 提示**（允许的节点类型、各关系及其合法 source/target，以及现有的规范节点 id 作为可复用的受控词表），该提示在各块间被缓存。模型返回受 schema 约束的 `{nodes, edges}` JSON（结构化输出）。各块结果随后被合并（去除重音地对照受控词表去重，使食物保持西班牙语并能桥接到食谱），用 `validate_graph()` 校验，并**修复**——丢弃悬空边以及端点类型违反本体的边并报告。每个抽取出的节点/边都带有 `source_pages` 溯源信息。

```bash
python -m reasoning.extract_kg                  # -> reasoning/clinical_graph_data_extracted.py
python -m reasoning.extract_kg --pages 1-12     # 廉价的单块冒烟测试（不写文件）
python -m reasoning.extract_kg --model claude-opus
# 把抽取出的图采纳为正式图：
python -m reasoning.extract_kg --out reasoning/clinical_graph_data.py
```

默认情况下，抽取器写入 `clinical_graph_data_extracted.py`，绝不覆盖在用的 `clinical_graph_data.py`。它需要仓库根目录 `.env` 里的 Bedrock 凭证（与 LLM 钩子相同）以及 `PyPDF2`。

### KG2 —— 食谱图谱（`reasoning/unified_graph.py`）

食谱来自 `new_foods.pkl`（带 `main_ingredients`、`cooking_methods`、`seasonings` 的食物/食谱行）。`UnifiedGraph.build()`：

1. 加载 KG1（`CLINICAL_GRAPH`），
2. 为每个食谱创建一个 `Recipe` 节点，
3. 对每个 `main_ingredient`，将其解析到一个已有的 `FoodCategory`（先精确、再去重音模糊匹配），**或自动创建**一个 `auto_*` 的 `FoodCategory` 节点，然后连一条 `Recipe —contains→ FoodCategory` 边。

因此食谱层通过**共享的 `FoodCategory` 节点**焊接到 KG1——正是这座桥让一条 Patient→Symptom→…→FoodCategory 的临床路径能抵达一道具体食谱。查询时，`inject_patient()` 在不改动基图的前提下叠加一个每会话的 `Patient` 节点（诊断、症状、治疗、喜好/厌恶/过敏，外加由 WHO 体重-年龄 z 分数推出的 `NutritionalRisk`）。

## 目录结构

```
reasoning/
  kg_schema.py                      本体：节点/关系类型 + 校验
  extract_kg.py                     KG1：从 PAHO 指南 PDF 做 schema 引导抽取
  kg_nodes.py / kg_nodes_part2.py   冻结的癌症分类 + 治疗锚点（被 extract_kg 使用）
  build_kg.py                       遗留毛坯：早期的规则版 KG1 草稿
  clinical_graph_data.py            临床图谱（KG1，CLINICAL_GRAPH）
  unified_graph.py                  KG1 + 食谱（KG2）+ 每会话 Patient 叠加
  recommender.py                    META_PATHS 束搜索 + 打分 + LLM 钩子
  llm.py                            Bedrock Claude：推荐器钩子 + 抽取客户端

KG1 来源（论文）：
  ICCC-3 Steliarova-Foucher 2005 ... .pdf           儿童癌症分类
  Nutritional Care Guide for Pediatric Cancer.pdf   PAHO/WHO 指南（抽取进 KG1）

KG2 来源（食谱）：
  new_foods.pkl                     unified_graph.py 消费的食谱数据
  TABLAS_ALIMENTOS.pdf              墨西哥食物成分表（食谱来源）
  build_dataset.ipynb + data.pkl    从成分表构建 new_foods.pkl 的管线

static/data/who/growth_data.json    WHO 体重-年龄 LMS 表（z 分数 → 风险）
```

## 使用

```bash
pip install -r requirements.txt
python example.py
```

## Web 界面

一个交互式演示（标准库 `http.server` + 单个 HTML 页面），可输入患者档案、运行推荐器、并在临床知识图谱上可视化推理路径。四个视图：排序的**推荐**、交互式**推理图**（点击某道食谱以隔离其路径）、**元路径**模板 + 边权表，以及临床图谱的 **KG 浏览器**。

```bash
python -m web.server          # http://127.0.0.1:8000
python -m web.server 8080     # 自定义端口
```

LLM 评判开关（Bedrock Claude，见下文）在凭证可用时自动启用；否则运行确定性流水线。

> 图渲染从 CDN 加载 cytoscape.js + vis-network，所以浏览器首次需要联网。Python 后端除 `boto3` 外没有第三方依赖，而 `boto3` 仅 LLM 评判时需要。

### LLM 钩子（Bedrock Claude）

`reasoning/llm.py` 把最后一步的**评判**（`llm_select`）接到 AWS Bedrock Claude Sonnet 4.5。它从仓库根目录被 gitignore 的 `.env` 读取凭证（`AWS_BEARER_TOKEN_BEDROCK`、`AWS_REGION`），并需要 `boto3`（`pip install boto3`）。中途的 `llm_gate` 默认关闭（用 `make_bedrock_hooks(use_gate=True)` 启用）。两个钩子在任何出错时都回退到确定性行为。

从 PAHO 指南重新生成临床图谱（KG1）：

```bash
python -m reasoning.extract_kg                          # -> clinical_graph_data_extracted.py
python -m reasoning.extract_kg --out reasoning/clinical_graph_data.py   # 采纳为正式 KG
```

## 许可证

TODO
