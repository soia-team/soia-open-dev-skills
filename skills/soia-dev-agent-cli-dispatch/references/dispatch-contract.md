# 外部 CLI 调度契约参考

这是 `soia-dev-agent-cli-dispatch` 的详细调用契约。正文只保留选择和执行主流程；需要编排外部 CLI、恢复批量任务、核对模型或执行收尾门禁时再加载本文件。

## 内容导航

- 统一调用契约、输入输出字段与未知值处理
- 预检、模型完整性、断点恢复与完成回执
- 事后用量记录与本地聚合（字段复用 manifest，细节在 `references/usage-records.md`）
- 派发纪律、危险目录、反虚假修复门禁与执行面板收敛核对

## 统一调用契约 / Unified invocation contract

本节定义每一次外部 CLI 调度的输入/输出字段，供你自己的编排层和 `scripts/` 下的脚本共用。术语先对齐：

| 术语 | 含义 |
|---|---|
| `host_ai` | 调用本技能的宿主（任意兼容 Agent；可以是 Claude Code，也可以不是——本技能不绑定单一宿主） |
| `executor_cli` | 被调度的外部 CLI 进程；支持清单与验证状态以 `references/supported-agents.yml` 为准，不在 Markdown 重复维护 |
| `requested_model` | 本次调用要求使用的模型标识（可以是别名，见 `scripts/catalog_lib.py::find_model` 的宽松匹配规则） |
| `actual_model` | 执行器实际使用的模型标识；只有执行器自己在输出里回显时才能拿到，拿不到就是 `null`，不得编造 |
| `requested_reasoning_effort` | 请求的推理深度/强度参数（不同执行器命名不同） |
| `actual_reasoning_effort` | 执行器实际回显的推理档位；无法可靠读取时为 `null`，不得用请求值冒充 |
| `billing_class` | `subscription` \| `metered_api` \| `local` \| `unknown`。记录本次调用通道的计费类别，不表达执行器优先级或调用方偏好 |

**输入字段：**

| 字段 | 必填 | 说明 |
|---|---|---|
| `case_id` | 是 | 本次调用在批次内的唯一标识 |
| `provider` | 是 | `openai` / `anthropic` / `google` / `deepseek` / 其他；不要按底层模型厂商套订阅通道的 API 价 |
| `executor` | 是 | 见上文 `executor_cli` |
| `model` | 是 | `requested_model`；未显式指定时按「自动路由」选型后再填入 |
| `billing_class` | 否 | `subscription` / `metered_api` / `local` / `unknown`；按本次实际调用通道记录，无法确认时用 `unknown` |
| `reasoning` | 否 | `requested_reasoning_effort`；未指定时参考 catalog 的 `default_reasoning_level` |
| `dispatch_role` | 否 | 本次调用在协作结构中的角色：`coordinator` \| `executor` \| `verifier` \| `reviewer` \| `adversary` \| `mechanical`。缺省表示未声明角色，不触发任何角色门禁；`reviewer` 触发下方 Independence Gate |
| `executor_model` | 条件 | 被审实现者所用模型。`dispatch_role=reviewer` 时**必填**（见 Independence Gate）；其他角色不需要 |
| `quota_scope_key` | 否 | case 级额度封锁键：预检 `quota_observations[].bucket` 对应的桶名（无桶名时用 `executor:model`）。`scripts/run_matrix.py` 用它做 `blocked_quota` 封锁，缺省回退 `executor:model`；填了它，同一 provider 下别的桶不会被连带跳过 |
| `cmd_template` | 是 | 实际执行的 argv：字符串经 `shlex.split`（posix、comments），或已展开的 list。`scripts/run_matrix.py` **不经 shell** 调用。提示词文件用 `prompt_file`，不要把 `"$(cat …)"` 写进本字段。字符串模板拆出的 argv 里若出现命令替换（`$(`、反引号）、变量展开（`$NAME`、`${`）或独立的 shell 控制符（`|`、`||`、`&&`、`;`、`>`、`>>`、`<`、`2>&1` 等），该 case 记 `failed` 且不执行。list 模板视为已展开，不做这项检查。 |
| `prompt_file` | 否 | UTF-8 文件，内容原样追加为最后一个 argv 元素。文件不存在或为空则 case `failed`、不执行。脚本不自动插入 `--`；CLI 需要 `--` 时写在 `cmd_template` 末尾。 |
| `cwd` | 否 | 子进程工作目录，替代 `cd <dir> &&`。不是已存在的目录则 `failed`、不执行。 |
| `timeout_seconds` | 否 | 默认 600 秒（见 `scripts/run_matrix.py --timeout-seconds`） |

各执行器 reference 里仍可能出现给人在终端里手敲的 shell 一行（`$(cat …)`、`cd <dir> &&`）。那些不是 `run_matrix.py` 的 `cmd_template`。拷进 cases.json 前改成 argv（字符串或 list）+ `prompt_file` + `cwd`。

**输出字段：**

| 字段 | 说明 |
|---|---|
| `status` | 见下方状态枚举 |
| `exit_code` | 子进程退出码；超时未取到时为 `null` |
| `input_tokens` / `cached_input_tokens` / `cache_write_tokens` / `output_tokens` | 分项 Token；执行器不提供时为 `null` |
| `total_tokens` | 已知分项之和；只有总量时可单独填写总量并把 `usage_status` 标为 `partial` |
| `usage_status` / `usage_source` | `measured` / `partial` / `unavailable`，以及数据来自哪个 CLI JSON/stdout |
| `actual_model` | 见上文；解析不到为 `null` |
| `requested_reasoning_effort` / `actual_reasoning_effort` | 请求档位与实际回显档位分开记录 |
| `billing_class` | `subscription` / `metered_api` / `local` / `unknown`；见输入字段 |
| `estimated_api_equivalent_usd` | 由结构化价格和分项 Token 计算；缺少 input/output 拆分时为 `null`，不能把总 Token 全算成 output |
| `total_cost_unavailable_reason` | `estimate_cost.py` 的总价为 `null` 时说明缺少哪个必要价格；例如有缓存命中 Token、目录却没有缓存命中价 |
| `provider_reported_cost_usd` | CLI JSON 自报成本，仅作观测值，不自动等同真实账单扣费 |
| `actual_charge_usd` | 只有可靠账单证据时填写；订阅制通常为 `null` |
| `pricing_source` / `pricing_date` | catalog 来源和生效日期 |
| `notes` | 字符串数组，记录本次调用的例外情况（降级、无法解析、计费 tier 回退等） |

**状态枚举全集**（与 `scripts/run_matrix.py` 的 `ALL_STATUSES` 一致）：

`pending` / `running` / `passed` / `failed` / `unsupported` / `blocked_auth` / `blocked_quota` / `blocked_paid_api` / `blocked_independence` / `pending_quota` / `timeout` / `fallback_or_downgrade` / `actual_model_unverified` / `interrupted` / `not_tested`

**unknown / unsupported 约定：**

- 解析不到的字段一律写 `null`（JSON）或字符串 `"unknown"`，**禁止用 0、空字符串或猜测值填充**——那会被下游误读成"确实是 0"或"确实是这个值"。
- `unsupported` 专指执行器明确表示"不支持该模型/参数"，不要和"我们没测过"的 `not_tested` 混用。触发条件有两类：stdout/stderr 命中 `not supported` / `invalid model` / `unknown model`；或 claude 专有的 `[claude-code:unrecognized_model]` stderr 标记（2026-09-02 CLI 2.1.257 实测，退出码 1，模型侧未产生任何调用）。后者必须把 stderr 原文写进 `notes`，不要只写"不支持"。
- `blocked_independence` 专指 Independence Gate 拒绝了本次 reviewer 派发，**调用没有发生**；不要和"审完没发现问题"混用，也不要降级成 `not_tested`。
- 任何标记为 `unknown` / `unsupported` / `unavailable` 的字段，禁止在客户可见的总结文字里被复述成确定结论（不能说"token 用量为 0"，只能说"token 用量未知，原因是 xxx"）。

## 额度预检 / Quota precheck

对某个 executor 发起**第一次真实调用**之前（尤其是新会话、或距上次调用较久之后），先跑一次预检并向客户展示报告。报告必须**把额度观测绑定到最终要执行的那个模型**：`quota_observations[]` 每项都带它对应的 `model`，`proceed` 只采信 `selected_model` 自己那条观测；不接受用执行器级的一个标量代表整个 CLI。探测可以先于选型（`SKILL.md` 第 3–4 步）：先逐桶观测，选定模型后把 `selected_model`、`quota_scope_key`、`recommendation` 回填进同一份报告。

| 字段 | 说明 |
|---|---|
| `executor` | 目标执行器 |
| `slot` | 可选。本次探测所用的账号槽位名（`references/account-slots.md`）；缺省即默认登录。额度按账号分开：`route_model.py --slot` 必须与它一致，否则 `quota_binding_conflict` |
| `cli_installed` | `true` / `false`（`which <command>` 或等效检测） |
| `cli_version` | 实际探测到的版本字符串，或 `"unavailable"` |
| `executor_config_default_model` | 目标 CLI **自身配置**里配好的**默认**模型（如 codex `~/.codex/config.toml` 的 `model`），或 `"unknown"`。它只是默认值，CLI 参数/项目配置/profile 都会覆盖它；不要写成本次实际执行的模型。仅采用默认值或排查配置覆盖时读取，见下方「按需解析配置默认值」 |
| `auth_status` | `ok` / `expired` / `unknown` / `blocked_user_action`；优先本地 auth-status。没有该命令时，不得未经确认用模型调用代替 |
| `selected_model` | **本次将执行的模型**（显式 `-m` 或调用契约的 `model`，或自动路由在可用桶内选出的模型）。额度观测必须绑定到它；为空或 `"unknown"` 时不得 `proceed` |
| `quota_scope_key` | `selected_model` 对应的额度封锁键：优先用执行器的桶名（如 `codex_bengalfox`），没有桶名时用 `executor:model`。派发时写进 cases.json，`scripts/run_matrix.py` 用同一个键做封锁 |
| `quota_observations[]` | **逐桶**实时观测数组，每项字段见下表。不得用别的桶的 `available` 代表 `selected_model` 的桶 |
| `last_known_quota_state` | 上一次派发记录里的额度状态；没有记录就是 `"unknown"`。**仅作历史对照，不构成当前可用性证据** |
| `recommendation` | `proceed` / `hold` / `skip`，附一句理由 |

`quota_observations[]` 每项固定字段：

| 字段 | 说明 |
|---|---|
| `bucket` | 执行器的额度桶标识（如 `codex_bengalfox`、codex 默认档 `codex`）；取不到写 `"unknown"` |
| `model` | 该桶对应、将要用它执行的模型 id（catalog `model_id`）。**没有 `model` 的观测不能用来支持 `proceed`**；bucket 名不是模型 id 时两者都要写 |
| `state` | `available` / `exhausted` / `unknown`。**必须来自本次只读实时探测，不得用 `last_known_quota_state` 顶替** |
| `source` | 本次探测的来源（只读探测工具或官方只读状态命令） |
| `probed_at` | 本次探测时间 |
| `reset_at` | 额度耗尽时的重置时间（执行器自报，如 `2026-09-15 10:44`）；取不到写 `"unknown"`。它决定该等还是该换 |

`recommendation=proceed` 的必要条件（同时成立，缺一不可）：

1. `auth_status=ok`；
2. `selected_model` 对应的那条 observation 的 `state=available`——`available` 必须属于最终将执行的那个模型对应的桶，别的桶可用不算；
3. 该 observation 来自本次只读实时探测（`source`、`probed_at` 齐全），不是历史值或推断值；
4. 以下任一条成立即不得 `proceed`：`selected_model` 对应 observation 为 `exhausted`；为 `unknown`（含缺失）；`auth_status != ok`。这三条禁止项不接受任何批准豁免。

预检默认不消耗真实模型调用额度（只做版本探测与官方本地状态检查）。浏览器登录、账号选择或任何 `-p` 模型调用不属于默认预检；前者进入 `blocked_user_action`，后者必须先确认可能的额度/费用。

`recommendation` 为 `hold` 或 `skip` 时，不得继续派发，除非客户明确批准。**「客户明确批准」只覆盖费用与等待这类偏好**：客户可以决定「值得等」「这笔钱可以花」「换更贵的桶也行」，但批准**不能**把 `unknown` 或 `exhausted` 改写成「可用」这个事实，也不能让 `proceed` 成立。批准记录必须写明它覆盖的是哪一项偏好；写成「已批准，所以可用」按伪造额度观测处理。额度未知或耗尽时只有三条路：等重置、换一个已观测为 `available` 的桶/执行器、或按 `hold` / `skip` 阻断。

**机械入口：`scripts/route_model.py` 只认这份报告的 JSON 形式。** 自动路由与显式选型都必须带 `--quota-observations <预检报告.json>`：

```bash
python3 scripts/route_model.py --executor codex --complexity medium \
  --quota-observations precheck.json [--model <显式模型>] [--reasoning <档位>]
```

下列校验逐条机械执行，任一条不成立即向 stderr 输出 `{"selection_status": "blocked", "error": "..."}` 并以非 0 退出：

| 检查 | 失败前缀 |
|---|---|
| 提供了报告，且 `auth_status=ok` | `quota_evidence_missing` / `auth_not_ok` |
| 报告是 JSON 对象（不是裸列表），`quota_observations[]` 非空，每条 observation 带非空 `bucket`/`model`/`state`/`source`/`probed_at` | `quota_evidence_malformed` / `quota_evidence_incomplete` |
| observation 的 `model` 能在 catalog 中解析，且该 `bucket` 属于这个模型（其 `quota_scope_keys`，catalog 未声明时按实际桶名）；别名、大小写或空白归一不得把冲突洗成合法 | `quota_binding_conflict` |
| 报告的 `selected_model` 与 `quota_scope_key` 必须成对出现，并与授权该模型的 observation 的 model/bucket 一致；冲突时不改选、不归一。报告已绑定模型时按绑定确认（能力未验证则记 `explicit_unverified`），自动路由不会改选别的可用桶 | `quota_binding_conflict` / `explicit_required` |
| 报告的 `executor` 与本次 `--executor` 一致 | `quota_binding_conflict` |
| `recommendation` 为 `hold`/`skip` 时不得继续 | `recommendation_blocked` |
| 选中的模型必须有一条 `state=available` 且绑定到它自己那个桶的 observation | `quota_unavailable` |

客户批准（`customer_approval` 或任何等价字段）不是上述任何一条的输入：它不能把 `unknown`/`exhausted` 变成 `available`，也不能让 `auth_status != ok` 通过。裸模型名入口 `--available-model` 自 2.0.0 起移除——单个模型名既没有 `auth_status`、桶、`source` 也没有 `probed_at`，构不成预检证据；旧命令以 `quota_evidence_missing` 和非 0 退出。回执的 `quota_scope_keys` 取授权该模型的 observation 桶（桶名为 `unknown` 时回退 `executor:model`），`quota_filter.selected_observation` 保留该观测的 bucket/model/source/probed_at，供写进 cases.json 与事后核对；`quota_filter.applied` 恒为 `true`，因为不存在无预检证据的成功回执。

**`auth_status=ok` 不构成 `recommendation=proceed` 的充分条件。** 登录态只回答「凭据还在不在」，不回答「现在还有没有额度」；`selected_model` 对应 observation 为 `unknown` 时 `recommendation` 不得为 `proceed`。2026-09-12 实测事故：主控跑 `codex login status` 得到 `Logged in using ChatGPT` 就判定 codex 可用并从模型目录里挑了 `terra`，而该模型所在档位当周额度余量已经是 0%；当次探测里 `available` 的那个桶属于 Spark，却被执行器级标量挪用给了 terra——观测没有绑定到对象，这一步就无法被机械发现。登录成功与有额度是两件事。度量见 `references/codex-cli.md` 的额度分桶一节。

**实时额度的只读探测来源，按此顺序取：**

1. 调用方项目若提供**只读**额度探测器，预检必须使用它（例如 SoiaDeck 的 `scripts/quota_probe.py`，支持 codex / deepseek / claude 三个 provider）。本技能不依赖任何特定项目的脚本路径，调用方没有该工具就进下一条。
2. 按对应执行器 reference 里的**官方只读状态命令**取。
3. 两条路都取不到时，把 `selected_model` 对应的那条 observation 的 `state` 记 `"unknown"` 且 `recommendation` 置 `hold`；不得拿 `last_known_quota_state` 或 `auth_status` 推一个值填进去。

**按需解析配置默认值。** 显式指定模型时，将参数记为 `selected_model`，不为填回执读取用户配置；未读取的 `executor_config_default_model` 记 `unknown`。采用 CLI 默认值或排查覆盖冲突时，才沿对应执行器的配置优先级读取必要非秘密模型字段，注明来源层级。不要整份输出宿主配置。

显式参数、配置默认值和实际模型是三个不同证据：前两者用于解释选型，只有可信执行回显可填写 `actual_model`。无论是否读取默认配置，都必须把本次实时额度 observation 绑定到最终的 `selected_model` 与 `quota_scope_key`；默认值未知不代表额度可以未知，登录成功也不能替代额度观测。

`scripts/run_matrix.py` 在每次运行开始时会对本批次涉及的 executor 做只读版本探测（`<executor> --version`）并写入 manifest 的 `cli_versions` 字段；`--resume` 时会重新探测并在版本变化时打印警告。**当前脚本不做认证状态检查，也不做实时额度探测**——它只在调用输出命中 `usage limit` / `quota` 类文本后把该 case 反应式地标成 `blocked_quota`（那一刻调用已经发生、额度已经消耗），并按该 case 的 quota scope（`case.quota_scope_key`，缺省 `executor:model`）只封锁同一个桶的剩余 case，**不再按 provider 封锁**；manifest 的 `blocked_quota_scopes` 与 `stop_reason` 都按 scope 记录。因此 `auth_status`、`quota_observations[]`、`quota_scope_key` 与 `selected_model` 仍需派发者在预检报告里核实或另行探测；`executor_config_default_model` 按上述条件读取，否则记 `unknown`；脚本本身不会为了验证登录态或额度而发起真实模型调用。

## Independence Gate

按已选独立性政策核对"审的人"和"做的人"。Model Integrity Gate 管的是"用的模型
对不对"，本门禁管的是"这个模型有没有资格审这份产物"。

触发条件：`dispatch_role=reviewer`。其余角色（`coordinator` / `executor` /
`verifier` / `adversary` / `mechanical`）只记录、不设限。

规则：

1. `dispatch_role=reviewer` 时必须提供 `executor_model`（被审实现者所用模型）。
   缺失即 `blocked_independence`——没有对照对象就无法证明独立性，不得默认放行。
2. `--independence-policy` 由用户/项目政策决定。默认 `different_family` 比较 catalog 的 `provider` 与 `model_family`；显式 `different_model` 比较解析 alias 后的规范 `model_id`。同一规范模型在两种政策下均阻断，未知对照模型仍阻断；记录采用的政策，执行后的 actual_model 仍需核验。

3. `executor_model` 不在 catalog 中时同样 `blocked_independence`：无法比对模型身份就
   不能宣称独立，应先登记该模型。
4. reviewer 模型不在 catalog 中时不阻断，但独立性标记为 `unverified`，回执必须写明
   这一点，不能写成"已独立复核"。
5. 跨代同厂（如 `claude-opus-5` 审 `claude-opus-4-8`）在 catalog 中是不同
   `model_family`，因此**放行**。这是刻意的取舍：默认政策机械拦截同族自审；显式不同模型政策则拦截同一规范模型，
   跨代是否足够独立由派发者按任务风险自行判断，脚本不替你下这个结论。

机械判定：

```bash
python3 scripts/route_model.py --executor <executor> --complexity <level> \
  --role reviewer --executor-model <被审模型> [--model <reviewer 模型>] \
  [--independence-policy different_family|different_model] \
  --quota-observations <预检报告.json>
```

reviewer 派发同样受额度预检约束：报告必须授权 reviewer 模型自己的桶；`blocked_independence` 与 `quota_evidence_missing` 都表示调用没有发生，不得改写成「已审、未发现问题」。

冲突时脚本向 stderr 输出 `{"selection_status": "blocked", "error": "independence_gate: ..."}`
并以非 0 退出；放行时回执带 `independence_gate` 字段。

## Model Integrity Gate

保证"客户以为用的模型"和"实际用的模型"一致；出现偏差必须如实报告，不能包装成"任务成功"。

1. **requested vs actual**：每次调用后比对 `requested_model` 与 `actual_model`。
2. **降级判定**：
   - `codex`：stdout 头部若有 `model: xxx` 行，与 `requested_model` 不一致时，状态标记为 `fallback_or_downgrade`（`scripts/run_matrix.py::detect_actual_model` 已实现，只扫描 stdout 前 2000 字符内的 `model:` 行）。
   - `claude`：**P4（2026-07-10）更新**——纯文本模式（`cmd_template` 不含 `--output-format json`）下 headless 输出仍然**没有**可靠的模型回显机制，任何成功调用一律标记 `actual_model_unverified`，**不允许**因为"看起来跑成功了"就报告为 `passed`。但当 `cmd_template` 显式带 `--output-format json`（或 `--output-format=json`）时，`scripts/run_matrix.py::detect_actual_model` 会解析 stdout JSON 的 `modelUsage`（键名即模型 id）或顶层 `model` 字段作为 `actual_model`，与 `requested_model` 比对后可以正常判定 `passed` / `fallback_or_downgrade`，不再一律 `actual_model_unverified`。比对前会先剥离两种已在真实 CLI（2.1.206，2026-07-10 实测验证，非猜测）上观察到的修饰后缀：不带 `--model` 时回显可能带方括号执行模式后缀（如 `claude-opus-4-8[1m]`）；用短别名（如 `haiku`）请求时回显可能带日期后缀（如 `claude-haiku-4-5-20251001`）；显式传完整 catalog `model_id`（如 `claude-haiku-4-5`）时回显通常精确匹配、无后缀。stdout 不是合法 JSON 时仍然回退到 `actual_model_unverified`，不假装已验证。细节与原始验证 payload 见 `reports/benchmark-2026-07-10.md`。**2026-09-02（CLI 2.1.257）补充三条**：(a) `--output-format stream-json` 的 `type=system` 事件可能带 `original_model`/`fallback_model`，出现即判 `fallback_or_downgrade`，`actual_model` 取 `fallback_model`——json 模式看不到该事件；(b) `modelUsage` 恒含 CLI 自身的辅助模型（`claude-haiku-4-5-20251001`，登记在 catalog `providers.anthropic.auxiliary_models`），多键时必须先排除辅助模型再取剩余唯一键，剩余 0 个或多于 1 个一律 `actual_model_unverified`；单键 map 不做排除，因为直接派发 haiku 本身是合法场景；(c) stderr 命中 `[claude-code:unrecognized_model]` 判 `unsupported` 并保留原文。证据见 `reports/claude-model-probe-2026-09-02.md`。
   - `pi`：调用必须使用 `--mode json`。`scripts/run_matrix.py` 从最终 assistant `message_end` 读取 `message.model` 和结构化 `usage`；模型叶子名与请求不一致时标记 `fallback_or_downgrade`，缺少 JSONL 模型证据时标记 `actual_model_unverified`。2026-08-04 已用 Pi 0.83.0 + `deepseek-v4-flash@low` 实测，边界见 `references/pi-cli.md`。
   - 其他执行器（gemini/kimi/opencode/qwen）：Phase 1 未实现模型回显检测，`notes` 会如实写明"model-echo verification is not implemented for this executor"，不假装已覆盖。
3. **宿主模型变化**：`host_ai` 自身运行在哪个底层模型上，属于**仅可观测、不可控**的信息——本技能不能对宿主自己的模型完整性做强制门禁。如果宿主环境暴露了自身模型标识，记录下来即可；拿不到就写 `unknown`，不要推断。
4. **能力限制声明**：任何一次 Model Integrity Gate 判定为 `actual_model_unverified` 或 `fallback_or_downgrade` 的调用，最终回执必须包含这次判定，不能只在内部日志里留痕、对客户只报"完成"。
5. **严格版本别名**：方括号执行模式后缀可以剥离；日期版模型标识不得通用截断，只能通过 catalog 的 `actual_model_aliases` 显式映射。未登记的日期版本必须判为 mismatch，防止真实换模被归一化掩盖。

## 可恢复执行 / Resumable execution

面向需要跑一批（多 case、多 executor、多模型）派发矩阵的场景，使用 `scripts/run_matrix.py`（严格串行，一次只跑一个 case，不并发）。

**Manifest 位置**（遵循 `SKILL_SPEC.md`「脚本写盘决策规则」B 类——可追溯、记录状态变化的审计记录，不是一次性临时文件）：

```text
${SOIA_SKILLS_STATE_HOME:-<user-state>}/soia-skills/soia-dev-agent-cli-dispatch/runs/<run_id>/manifest.json
```

**首次运行：**

```bash
python3 scripts/run_matrix.py --cases <cases.json> --run-id <run_id>
```

**断点续跑**（进程被杀、额度耗尽、或手动中断后）：

```bash
python3 scripts/run_matrix.py --cases <cases.json> --run-id <run_id> --resume
```

自定义目录时，两次调用都传同一个 `--manifest-dir <user-state-run-dir>`。manifest
中的 `resume_command` 只保存脱敏命令骨架，私有 cases/state 路径需要调用方重新提供。

行为约定：

- 每个 case 跑完后立即原子写 manifest（临时文件 + `os.replace`），中途被杀不会破坏 manifest 文件本身。
- `run_id` 只允许字母、数字、点、下划线和连字符，防止路径穿越。
- 默认最多保留 50 个 run；达到上限时阻断新 run，不自动删除。客户检查并授权清理后才能释放名额。
- 某个 case 命中 `blocked_quota` 后，只有**同一 quota scope** 的剩余 case 标记 `pending_quota`（不再实际执行子进程）：scope 取 `case.quota_scope_key`（来自预检的桶名），缺省回退 `executor:model`。同一 provider 下别的桶照常执行——一个桶耗尽不等于整个 CLI 不可用。manifest 的 `blocked_quota_scopes` 与 `stop_reason` 都按 scope 记录。
- `--resume` 时，已是终态（`passed` / `unsupported` / `blocked_paid_api` / `fallback_or_downgrade` / `actual_model_unverified`）的 case 直接跳过；残留 `running`（上次进程被杀留下的）会先标记 `interrupted`（证据保留在该 case 记录的 `previous_attempt` 字段里，不丢弃），再重新尝试一次。
- `--resume` 时会重新探测本批次涉及执行器的 CLI 版本，和上次 manifest 里记录的版本不一致会打印警告（结果可能不可比较，但不会阻止运行）。

## 调用总结回执 / Call summary receipt

每次调用（无论成功、失败、超时、额度不足还是降级）结束后，必须输出以下最低回执格式：

回执或领单中的执行者标识应包含实际模型，采用 `<cli>-<model>` 形式，例如
`dsh-mimo-v2.6-flash`。只写 `dsh` 无法追溯本次调用使用的模型。

dsh 回执应分别记录主会话的实际模型与子代理的实际模型；两者可能不同。用量优先采用
`scripts/dsh_session_usage.py` 的按模型拆分结果（会话格式 v3/v4），并继续区分未命中输入、缓存命中、缓存写入和输出。

```text
完成：<一句话说明本次调用做了什么>

执行器与模型：
- executor: <executor_cli>
- requested_model: <requested_model>
- actual_model: <actual_model，或 "unverified"，或 "unknown">
- requested_reasoning_effort: <请求档位，或 "unknown">
- actual_reasoning_effort: <实际回显档位，或 "unverified">
- billing_class: <subscription | metered_api | local | unknown>

Token 与费用：
- input_tokens: <数字，或 "unknown">
- cached_input_tokens: <数字，或 "unknown">
- cache_write_tokens: <数字，或 "unknown">
- output_tokens: <数字，或 "unknown">
- total_tokens: <数字，或 "unknown">
- usage_status: <measured | partial | unavailable>
- usage_source: <CLI JSON/stdout 来源，或 "unavailable">
- estimated_api_equivalent_usd: <金额，或 "unavailable">
- provider_reported_cost_usd: <金额，或 "unavailable">
- actual_charge_usd: <可靠账单值，或 "unknown">
- pricing_source: <catalog source，或 "unknown">
- pricing_date: <价格生效日期，或 "unknown">
- confidence: <exact | estimated | unavailable>
- 订阅制下实际扣费≠此估算（api_equivalent_estimate）

状态：
- status: <见「统一调用契约」状态枚举全集>
- 降级/异常说明：<Model Integrity Gate 判定结果；没有异常写"无">

问题与下一步：
- <缺 key / 额度不足 / 需要客户确认 / resume_command；没有则写"无">
```

单次调用用这份回执；批量矩阵额外参考 manifest 的 `completed_cases` / `remaining_cases` / `stop_reason` 汇总整批状态。

计费口径：`billing_class=subscription` 时，目录价格或 CLI 按官网价计算的 `costUSD` / `total_cost_usd` 只能写成 API 等价估算，不得写成实际扣费；只有可靠账单证据才能填 `actual_charge_usd`。`metered_api` 表示按量 API，`local` 表示本地推理，`unknown` 表示无法确认。选择“优先走订阅”之类的偏好属于调用方策略；本技能只提供计费类别与证据判据，不规定哪个执行器优先。

### 用量记录 / Usage records

回执面向本次调用；需要跨调用比较执行器与模型时，再把终态结果转成 `soia.dispatch.usage-record/v1` 记录。记录字段沿用本节与 manifest 的同名字段（`requested_model`、`actual_model`、`billing_class`、各 token 分项、`usage_status`/`usage_source`、三类费用、`pricing_source`/`pricing_date`、`started_at`/`completed_at`、`status`），另加 `outcome`（`passed`/`failed`/`blocked`）、`outcome_basis`、`failure_category`、`actual_model_source` 与 `model_verified`；不复制 `notes`、`cmd_template`、`case_id` 原值或任何正文。manifest 用 `scripts/usage_record.py from-manifest`，dsh 用 `from-dsh`，codex 会话用 `from-codex`，单次 codex/claude/pi 输出用 `from-output`。长任务判活与退出原因归类见 `references/executor-watch.md`。状态映射、各执行器取证映射、存储与 Jev 聚合输入见 `references/usage-records.md`。用量记录是事后观测，不是额度证据，不进入 `route_model.py`。

`estimate_cost.py` 的缓存命中缺价行为：若提供了缓存命中 Token，但所选价格档没有 `cached_input_per_1m`，则 `total_cost` / `total_cost_decimal` 返回 `null`，并在 `total_cost_unavailable_reason` 给出原因；不得把缺失价格按零计入。这是有意的兼容性变更：基线估算器曾在缺价时返回遗漏缓存费用的数值总价。

## 派发纪律 / Dispatch disciplines

以下纪律来自 2026-08-20 本地端点（dsh + mlx OpenAI 兼容端点）真实派发暴露的失败模式；对云端执行器按同样条件适用。第 5 条来自 2026-09-11 项目技能交付通道修复前后的执行端会话取证。

1. **给必要线索，不代做全部探索**：通常只提供目标、已知入口、范围和约束，让执行器在授权范围内定位实现。只有目标模型已有探索失败证据或工具能力受限时，才补最小文件清单/接口片段；本地弱模型的历史失效不作为所有模型禁用探索的理由。
2. **pi×本地端点的工具任务限制（2026-08-21 二分细化）**：中文×工具任务稳定死循环（高频短请求打转超时零产物）；长 prompt×工具曾零请求挂死（2026-08-20 两次）。英文短任务×工具实测 7s 可过、中文纯问答可过。纪律：pi 派本地端点只给英文任务或纯问答，中文工具任务改派 dsh（细节见 `references/pi-cli.md` 已知限制节）。
3. **派发到本地/自建端点必须验证请求真到目标端点**：对照目标与非目标端点服务日志的请求计数确认新增请求落点——配置叠加层可能被持久层静默压制（dsh `--patch` 被 `~/.dsh/settings.yaml` 压制的假对照实例见 `references/dsh-cli.md`），执行器"跑成功了"不等于"目标模型跑的"。
4. **自指危险（服务生命周期类任务）**：派发「管理服务启停脚本」类任务时，agent 超范围自验 `start` 命令会先杀掉旧服务——而那可能正是它自己赖以对话的模型端点，导致 TRANSPORT 断连（产物其实已完成但会话死亡）。对策：此类任务的验收命令显式禁止真实执行 start/stop（用 status/dry-run 验收），或给 agent 配独立端点。
5. **适用技能按需声明**：保留 `applicable_skills` 字段；无匹配技能可写 `[]`，不阻断普通任务。列出的必要技能必须实际加载，回执说明未加载项及其影响；不得为满足字段而扩大工作流。

## 危险目录 / Dangerous directories

以下目录默认禁止直接执行编码代理：

- `~/.ssh/`
- `~/.aws/`
- `~/.config/`
- 任何含生产凭据、token 的目录，或你自己 AI 工具的私有配置/登录态目录（如 `~/.claude/`、`~/.codex/` 等）

若确需读取，必须只读，不在其中生成代码或临时文件。

## Anti-Fake-Fix Gate

外部 Agent 自报“完成”和退出码 0 都只是待验证输入。主控按任务风险独立验收：

1. 对写任务检查真实 diff/产物，并确认只触及授权范围；只读任务不以“diff 为空”判失败。
2. 运行目标仓规定的最窄相关测试、构建、lint 或内容校验；不固定要求所有任务重复三次。
3. 只有发现不稳定迹象时才重复运行，并把 flaky 作为问题报告，不能标记忽略后继续宣布完成。
4. 组合命令使用 fail-fast 或逐条核对退出码，防止最后一条成功掩盖前序失败。
5. 测试通过后再从另一条路径复核最脆弱假设，例如检查下游消费者、边界输入或生成物内容。
6. 核对执行者的任务面板/计划项完成度与其回报声明一致：回报含「执行面板已全部收敛」而面板仍有进行中项，或存在未完成项而回报未逐项说明原因时，记录回报缺陷并核查实际状态；可验证的产物继续验收，未完成项不能标完成（回执硬要求见 `task-brief.md` 的执行面板收敛一节）。
7. 核对回报第一节的技能加载清单与任务书「适用技能」字段是否对得上：少加载而没有原因、或声称加载了清单里没有的技能，记录回报缺陷并核查实际加载，不把字段缺项直接当成代码缺陷；缺失必要技能导致的行为未验证仍须说明。自动发起的独立评审报告同样是待验证输入，不代替主控验收；评审结论与执行者自报冲突时，主控按两方证据自行裁决，两方说法都要留在验收记录里（口径见 `soia-dev-implement-task` 正文第 6 步）。

没有任务质量证据时，最多报告“外部调用完成”，不能报告“任务完成”。

---
