# Codex 执行规范 / Codex rules

## 模式选择

- **交互式编码会话**：使用 `codex`，放在 PTY 会话中运行。
- **一次性批处理**：使用 `codex exec`。
- **差异评审**：使用 `codex review`。
- **去沙箱全权限（常见默认候选）**：`--dangerously-bypass-approvals-and-sandbox`（Codex CLI 0.159.2 起 `codex exec` 不再接受 `--full-auto`，见下方「2026-09-30 版本核对」；沙箱用 `-s` 收窄）。
- **多 Agent 并行**：`[features] multi_agent = true` 只适用于当前 Codex runtime 确实有可用 thread/collaboration 上下文的场景。外部 `codex exec` 不得仅因全局开关已启用就假设能 spawn；先做 capability probe。
- **去沙箱全权限模式**：`--dangerously-bypass-approvals-and-sandbox` — 仅在用户已明确同意（系统级或本次任务级授权）时使用；不要把它当成无需确认的默认状态。

## 模型分级

> ⚠️ 下表模型名称与版本号仅供参考，请以 `codex --version` 及 CLI 自身模型列表的实际输出为准；版本号会随时间推移而过期。

| 场景 | 模型（示例） | 使用规则 |
|------|------|----------|
| 新增 / 难任务 / 高风险变更 | 最新旗舰模型 + high reasoning | 复杂任务首选 |
| 复杂代码编辑（默认候选） | 编码专用模型 + high reasoning | 常见编码主力 |
| 代码审核 / diff review / evidence 验证 | 审查向模型 + high reasoning | 常见审查与证据验证主力 |

Codex CLI 支持 `-m/--model`；reasoning effort 通过 `-c model_reasoning_effort="high"` 指定。

### GPT-6 Sol / Luna 显式派发

每次派发都显式传 `-m`。本机 `~/.codex/config.toml` 中的默认模型可能不同；省略 `-m` 会让本次请求落到宿主默认值，不能据默认配置推断实际模型。

```bash
codex exec -m gpt-6-sol -c model_reasoning_effort="high" "<task>"
codex exec -m gpt-6-luna -c model_reasoning_effort="xhigh" "<task>"
```

2026-09-23 的 Codex CLI 0.156.0 冒烟中，Sol 的 stderr 会话头回显 `model: gpt-6-sol`、`provider: openai`、`reasoning effort: high`；Luna 回显 `model: gpt-6-luna`、`provider: openai`、`reasoning effort: xhigh`。以 stderr 会话头中的 `model:` 和 `reasoning effort:` 两行为证据；两者的模型自述都只有“GPT-6”，不作为身份依据。证据只证明模型身份、实际推理档和可服务，不证明任务质量。其他档位没有本次验证证据，模型目录只登记已跑档位且保持空 `routing_profile`。

**GPT-6.1 Sol（别名 `sol61`；Codex CLI 0.159.2 起可用，暂不进自动路由）**：调用形态与 6 Sol 相同，同样每次显式传 `-m`。

```bash
codex exec -m gpt-6.1-sol -c model_reasoning_effort="high" -s read-only "<task>"
```

2026-09-30 13:44:57 的冒烟（Codex CLI 0.159.2，ChatGPT 账号登录，`--sandbox read-only --json`）：退出码 0，回复 `SMOKE-OK`。rollout 的 `turn_context` 记录 `model: gpt-6.1-sol`、`effort: high`，`task_complete` 正常结束；`scripts/codex_session_info.py --session <id>` 读出 `actual_model: gpt-6.1-sol`（来源 `rollout_turn_context`）。用量 input 21828（其中缓存命中 7168）、output 20、reasoning 10 tokens。stderr 有非致命报错 `failed to refresh available models: request timed out`，不影响本次请求。证据只证明模型身份、`high` 档和可服务，不证明任务质量；其他档位没有验证，目录只登记 `high`，价格没有官方来源，全为 `null`。

- **版本坑**：ChatGPT 账号下该模型需 CLI ≥ 0.159。同日更早，Codex CLI 0.158.0 + 同一账号对它返回 400 `The 'gpt-6.1-sol' model is not supported when using Codex with a ChatGPT account.`，并有 `Model metadata for gpt-6.1-sol not found` 警告；0.159.2 通过。0.159.0 与 0.159.1 未测。遇到这个 400 先看 CLI 版本，不要当成额度问题。
- **路由状态**：Owner 2026-09-30 policy 暂时不用它，目录 `routing_profile` 为空，`route_model.py` 不会选它，Codex 首选仍是 `gpt-6-sol`。上面只是可用性的实测事实；启用路由需要 Owner 明确决定。

## 会话取证与续接（2026-09-25，Codex CLI 0.156.1）

`codex exec` 的证据有两处，都用 `scripts/codex_session_info.py` 只读提取：

- **stderr 会话头**：`OpenAI Codex v<版本>` 之后依次是 `workdir:`、`model:`、`provider:`、`approval:`、`sandbox:`、`reasoning effort:`、`reasoning summaries:`、`session id:`。派单时把 stderr 重定向到文件，`--stderr-file` 即可读出会话 ID 与实际模型，不再手工抠。
- **rollout 落盘**：`$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<时间>-<session id>.jsonl`（默认 `~/.codex`）。`session_meta` 给 CLI 版本与来源；每轮 `turn_context` 给实际 `model`、`effort`、`sandbox_policy.type`、`approval_policy`；`event_msg/token_count` 的 `total_token_usage` 是累计用量；`task_complete`、`turn_aborted` 记录每轮如何结束。子代理线程是独立 rollout，其 `session_meta.session_id` 指向父会话，脚本按此单列子代理模型与用量。
- **用量口径**：codex 的 `input_tokens` 已包含 `cached_input_tokens` 与 `cache_write_input_tokens`（本机 450 个 rollout 中 `input + output = total` 全部成立）。脚本输出的 `input_tokens` 是扣除缓存后的未命中部分，与其他执行器口径一致；订阅登录下估算只是 API 等价值。
- **额度快照**：`token_count.rate_limits.primary` 的 `used_percent`、`window_minutes`、`resets_at` 以 `rate_limit_primary_last_seen` 输出，只是历史观测，不是派发前的实时额度探测。积分余额与套餐字段不输出。

```bash
codex exec -m <model> -c model_reasoning_effort="high" ... "<task>" 2> <stderr.log> -o <last-message-file>
python3 scripts/codex_session_info.py --stderr-file <stderr.log> --cwd-check "$PWD"
python3 scripts/codex_session_info.py --stderr-file <stderr.log> | python3 scripts/usage_record.py from-codex --info - --requested-model <model> --append
```

**续接**：`codex exec resume` 不接受 `-s/--sandbox` 与 `-C/--cd`，沙箱与审批要用 `-c` 传；它按当前目录筛选会话（`--all` 才跨目录），所以要在原会话的 cwd 下执行。脚本按最后一轮的 `turn_context` 生成模板：

```bash
cd <original-workdir> && codex exec resume -m <model> -c model_reasoning_effort='"<effort>"' \
  -c sandbox_mode='"danger-full-access"' -c approval_policy='"never"' -o <last-message-file> <session-id> "$(cat <prompt-file>)"
```

`--cwd-check` 只输出当前目录是否与原会话一致，不输出原路径。长任务判活与退出原因归类（例如执行者交还决策、沙箱拒绝写 `.git`）见 `references/executor-watch.md`。

## 2026-09-30 版本核对（Codex CLI 0.159.2）

只用 `--help` 与参数解析核对（例如 `codex exec --full-auto --help`：未知参数排在 `--help` 前会先报错），没有发任何模型请求：

- `codex exec` 仍接受本文用到的 `-m`、`-c`、`-s`、`-o`、`-C`、`--skip-git-repo-check`、`--dangerously-bypass-approvals-and-sandbox`、`--disable`；`codex exec resume` 仍接受 `-m`、`-c`、`-o`、`--all`，仍不接受 `-s`（与上文一致）。
- **已变**：`--full-auto` 已移除，`codex exec --full-auto` 退出码 2、`unexpected argument`；`codex review` 不接受 `-m/--model`（退出码 2），只接受 `-c`、`--base`、`--uncommitted`、`--commit`、`--title`。两处都已改在本文的命令模板里；更早版本是否接受，当时没有留档。
- **帮助里现有**：`codex exec --approve-for-me`（帮助文字为 Route approval requests through automatic review using the workspace-write sandbox）。它是否等价于旧 `--full-auto` 没有验证，本技能不使用。
- `scripts/codex_session_info.py --session <id>` 在 0.159.2 写出的 rollout 上仍能读出 `actual_model`、推理档、CLI 版本与分项用量。

## 推荐命令模板

### 1. 交互式会话（PTY）

```bash
codex
```

适用：

- 需要多轮交互。
- 需要 agent 在工作目录中持续探索和改动。

### 2. 一次性批处理

```bash
codex exec "Implement the approved patch and explain the changes"
```

适用：

- 单次任务。
- 需要脚本化收集最终结果。

### 3. 去沙箱全权限（常见默认候选）

`run_matrix.py` case（argv，不经 shell）：

```yaml
cmd_template:
  - codex
  - exec
  - -m
  - <model>
  - -c
  - model_reasoning_effort=high
  - --dangerously-bypass-approvals-and-sandbox
  - --skip-git-repo-check
prompt_file: <prompt-file>
cwd: <project-path>
```

终端手敲（不是 `cmd_template`）：

```bash
codex exec -m <model> -c model_reasoning_effort="high" \
  --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
  "$(cat "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/<task-id>/prompt.txt")"
```

适用：

- 已明确授权，任务边界清晰、风险可控。
- ⚠️ 需要收窄权限时改用 `-s read-only` 或 `-s workspace-write`，不要再写 `--full-auto`（0.159.2 起被拒）。

### 4. 差异评审

```bash
codex review -c model="<model>" -c model_reasoning_effort="high" --base main
```

适用：

- 评审当前分支相对基线的差异。
- 输出 pre-landing 风险意见。
- `codex review` 在 0.159.2 不接受 `-m/--model`（退出码 2），模型改用 `-c model=...` 覆盖；这个写法只核过参数解析，没有实跑（不发付费调用），实际是否按所填模型评审要用会话头或 rollout 的 `model:` 核对。

### 5. 新增 / 难任务 / 高风险变更

`run_matrix.py` case 与第 3 节相同：`cmd_template` 为 argv list，`prompt_file` 追加提示词，`cwd` 为项目目录。

终端手敲（不是 `cmd_template`）：

```bash
codex exec -m <model> -c model_reasoning_effort="high" \
  --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
  "$(cat "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/<task-id>/prompt.txt")"
```

适用：

- 新增核心能力、跨模块重构、高风险修复。
- 需要更强复杂推理或更高一次通过率的任务。

## 非 git 目录

有些项目根目录本身不是 git repo（例如某些多仓库编排层的根目录，或临时工作区）。执行 `codex exec` 时，若报错 `Not inside a trusted directory`，可以加 `--skip-git-repo-check` 绕过检查：

`run_matrix.py` case 在第 3 节模板上加 `--skip-git-repo-check`（若尚未包含）。终端手敲（不是 `cmd_template`）：

```bash
codex exec -m <model> -c model_reasoning_effort="high" \
  --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
  "$(cat "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/<task-id>/prompt.txt")"
```

**但仍强烈建议在真实 git 仓库根目录（包括 `git worktree` 创建的工作树）内运行 codex**，不要把“加了 `--skip-git-repo-check` 就能在任意目录跑”当成默认做法：

- 实测发现，仅依赖这个参数在部分场景下表现并不符合预期（例如某些沙箱/权限组合下行为不一致）。建议自行复核实际产物，不要只看参数是否已加、退出码是否为 0。
- 优先做法：在真实 git 仓库（或其 worktree）内运行；只有确认目录不受信任检查影响、且已复核过实际行为时，才把 `--skip-git-repo-check` 当作退路使用。

## 退出码约定

`codex exec` 的退出码 **不能单独作为成功的证据**：

- 实测出现过“报错 `Not inside a trusted directory` 但退出码仍是 `0`”的假成功案例——如果只看 exit code，会误判任务已完成。
- 每次任务结束后，必须核对：
  1. stdout 实际内容是否包含预期的错误/警告文字（不要只看 exit code）。
  2. 产物是否真的产生：`git diff --stat`（代码类任务）或直接检查目标输出文件是否存在、内容是否符合预期。
- 只有“exit code 为 0 + stdout 无异常 + 产物核实存在”三者同时成立，才能判定本次执行成功。

## 外部 exec 的多 Agent 降级边界（2026-07-11 实测）

- 外部 `codex exec` 即使读到 `multi_agent=true`，也可能没有可派生的 thread；实测表现为 spawn 返回 `no thread`，随后模型仍尝试等待，最终形成“对 0 个 agent 等待”的空转。
- 需要 SOL/Codex 只做 leader 裁决而不依赖子 agent 时，显式加 `--disable multi_agent`，并在 prompt 里写明“禁止 spawn/wait”。这不是能力降级伪装，而是把本轮角色固定为单 leader。
- 确实需要多 Agent 时先探针：必须拿到至少一个成功的 spawn receipt 与非空 agent id；spawn 失败或 agent 集合为空时立即返回 `blocked_subagent_unverified`，禁止调用 wait。
- 只读沙箱可能禁止 `mktemp`/临时测试写入；这种环境失败只能标为 `environment_blocked`，不能推断代码测试失败。由宿主在正常可写环境重新跑并单独出回执。

## 沙箱能力边界：workspace-write 禁止本地 TCP 监听（2026-08-30）

在 Codex `0.150.x` 的 `codex exec -s workspace-write` 实测中，沙箱内对
`127.0.0.1` 的任意端口执行 `bind()` 都报 `PermissionError: [Errno 1] EPERM`。因此，真实本机
HTTP 回环、端口监听或依赖起本地服务的验证任务在该沙箱中不可执行；Codex 如实回报 `blocked`
是正确结果，不得归因为被测应用失败。

派发前先判断验收是否需要 `bind`/`listen`。需要时改派给已获授权的无沙箱执行者，或交给宿主
内置 agent；不要在 `workspace-write` 沙箱内反复重试。无沙箱执行仍须遵守本次任务的权限、工作
目录与高影响操作授权，不能因为此限制自动启用绕过模式。

## 额度分桶与实时探测（2026-09-12 实测）

**codex 的额度是分桶的，不是 CLI 级的一个数。** 默认档与 `codex_bengalfox`（`GPT-5.3-Codex-Spark`）各自持有独立窗口；**一个桶耗尽不等于整个 CLI 不可用**。因此：

- 额度判断必须**按桶**做，并选一个**还有额度**的桶，不能拿一个桶的状态给整个 codex 下结论。
- `codex login status` 返回 `Logged in using ChatGPT` 只证明凭据有效，**不提供任何额度信息**，不能据此推「codex 可用」。
- 派发前先读 `~/.codex/config.toml` 的 `model`，但它是**默认**模型、不是无条件的 effective model：官方配置优先级是 CLI 参数（`-m/--model`）→ 项目 `.codex/config.toml` → profile → 用户 `~/.codex/config.toml`，用户配置排第四。显式 `-m` 会覆盖它：2026-09-12 当天该配置写的是 `model = "gpt-5.3-codex-spark"`（本机实测），而主控派发本轮独立评审用的命令是 `codex exec -m gpt-5.6-sol ...`，实际执行的是 `gpt-5.6-sol`——把用户配置里的 `model` 记成 `executor_config_default_model`，把被覆盖后真正请求的模型记成 `selected_model`，不要把前者写成本次实际会用的桶。跳过配置读取的代价同样真实：当次探测到的两个桶里，该配置指向的 Spark 桶正是唯一还有额度的那个。
- 探测结果要作为**选型的输入**，不是选完再复查：把这次探测写成预检报告（`auth_status=ok`；默认档一条 observation、Spark 桶一条，每条都带非空 `bucket`/`model`/`state`/`source`/`probed_at`），用 `scripts/route_model.py --quota-observations <预检报告.json>` 交给路由。路由只在报告中 `state=available` 且绑定到候选模型自己那个桶的条目里选；显式指定或报告绑定的桶不可用时脚本拒绝并写明 `quota_unavailable`，不会静默换桶。裸模型名入口 `--available-model` 自 2.0.0 起移除——单个模型名没有 auth_status、桶、source、probed_at，不构成预检证据，旧命令以 `quota_evidence_missing` 和非 0 退出。

**度量样本（2026-09-12，调用方只读额度探测器 `scripts/quota_probe.py --provider codex` 原样输出）：**

| 桶 | 窗口与余量 | 重置 | 判定 |
|---|---|---|---|
| codex（默认档） | 周窗 已用 100% · 余量 0% | 2026-09-15 10:44 | 已用尽 |
| `codex_bengalfox`（`GPT-5.3-Codex-Spark`） | 5h 余量 100%；周窗 余量 98% | — | 可用 |

同次探测附带的原样备注：`credits has_credits=False unlimited=False balance=0`；`rate_limit_reached_type=rate_limit_reached`。

读法：默认档已用尽、要等到 2026-09-15 10:44 才重置。按 `references/dispatch-contract.md` 的预检字段表，这次探测要写成两条 `quota_observations[]`：默认档一条 `state=exhausted`、`reset_at=2026-09-15 10:44`；Spark 桶一条 `bucket=codex_bengalfox`、`model=gpt-5.3-codex-spark`、`state=available`。`selected_model` 必须绑定到 `available` 的那条 observation（`proceed` 的必要条件），等不起就换桶（如上面的 Spark 桶，`quota_scope_key=codex_bengalfox`）或用 `recommendation=skip` 改派别的执行器，不要直接派默认档。探测器不可用时按契约把对应 observation 记 `unknown` 并 `hold`，不得用登录态顶替；客户批准只能覆盖等待/费用偏好，不能把 `unknown` 或 `exhausted` 改写成「可用」。

## Prompt 注入防护

含单引号、特殊字符的 prompt **不能**直接嵌入 `bash -c "..."` 或 `"..."` 参数，否则 shell 解析会崩溃。
**必须**先写 temp 文件。`run_matrix.py` 用 `prompt_file` 把文件内容追加为最后一个 argv，不要把 `"$(cat …)"` 写进 `cmd_template`：

```yaml
cmd_template:
  - codex
  - exec
  - -m
  - <model>
  - -c
  - model_reasoning_effort=high
  - --dangerously-bypass-approvals-and-sandbox
  - --skip-git-repo-check
prompt_file: <prompt-file>
cwd: <project-path>
```

在终端里手敲时仍可先写文件再用 `$(cat …)`（那不是 `cmd_template`）：

```bash
# 1. 把 prompt 写入临时文件（按任务 ID 隔离，避免多任务冲突）
mkdir -p "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/task-01/"
cat > "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/task-01/prompt.txt" << 'PROMPT_EOF'
你的 prompt 内容，可以包含任意引号和特殊字符...
PROMPT_EOF

# 2. 终端手敲：用 $() 传入 codex
codex exec -m <model> -c model_reasoning_effort="high" \
  --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
  "$(cat "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/task-01/prompt.txt")"
```

**prompt 文件命名规范**：`${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/<task-id>/prompt.txt`
- 不同任务放不同子目录，避免并行派发之间 task ID 冲突
- 必须先 `mkdir -p "${TMPDIR:-/tmp}/soia-dev-agent-cli-dispatch/<目录>/"`

## 关键约束

- 一律显式指定工作目录；如果由宿主工具支持，优先传 `-C/--cd` 或外层 `workdir`。
- 不要把 `dangerously-bypass-approvals-and-sandbox` 当默认模式。
- 需要 scratch 任务时，优先临时 git repo 或 `git worktree`。
- 若用于 review，不要在 live 主工作目录切分支污染现场。

## 实战控制规程（2026-07 云盘战役校准，七条全部有实证）

1. **actual_model 的唯一权威是会话头 `model:` 行**。codex v0.144.x 在 models cache 损坏时（症状：stderr 出现 `ERROR codex_models_manager…failed to load models cache`）自报身份失灵：五次实跑 sol/terra，回执分别自称 gpt-5.6-luna（四次）与 gpt-5（一次）；任务书写明"以会话头为准"也拦不住。主控必须自己 grep 输出中的 `model:` 行定 actual_model，并核验/修正 codex 写进产物的署名（SKILL.md `updated_by`、commit `Co-Authored-By`）。
2. **长执行进程禁止由 codex 启动**。codex exec 会话结束会杀死其子进程（四次实证：扫描器/预检器随会话退出被杀）。耗时执行（全盘扫描、批量写入、构建）一律由主控 `nohup … &` 直跑并用监控哨看护；codex 只做规划、编码、审计。
3. **完成以证据文件为准，不信叙述**。codex 曾两次以"正在运行"结束会话而进程已死。任务书要求前台同步等待+产物落盘；主控验收看文件与退出码，不看回执的过程描述。
4. **派发前主控做基线核验**。建分支前确认目标仓工作树目标文件无未提交改动、且 main 与 origin/main 对齐。实证：本地 main 曾挂着一个未推 commit，codex 基于污染基线建分支，PR 卷入无关变更，需 cherry-pick 重建。注意口径：无关的他人未提交文件**不构成阻塞**（见下条），不要把本条放大为"工作树必须全净"。
5. **无关未提交文件：列明、不 add、回执申明**。任务书写明"工作树可能存在无关未提交文件（列出或描述特征），不得 add，只提交本任务文件"；codex 完成后在回执申明"无关文件未纳入 commit"。同一脏工作树上四次派发零误提交的正面模式。
6. **heredoc 写 prompt 前必 `mkdir -p`**（两次踩坑）：目标目录不存在时 `cat > $DIR/prompt.txt` 静默失败，codex 收到空输入照样开跑。
7. **回执模板增补两行**：①原文引用会话头 `model:` 行；②"无关未提交文件未纳入 commit"申明。

## GPT-6 Astra（2026-09-05 前向验证）

- **验证覆盖的角色**：下述前向验证只覆盖只读深审（审核、重点方案和建议）。本次担任的角色与写入范围按本次任务授权；审核、主控协调与代码实现是不同职责，获准担任主控不自动授予代码实现权限，也不推广到其它项目。
- 上述只读深审的调用形态：`codex exec -m gpt-6-astra -c model_reasoning_effort=medium -s read-only … < /dev/null`；其它角色按本次授权选择权限。
- 前向验证证据（SoiaDeck TASK-G0.0.4-067 深审）：requested=actual=`gpt-6-astra`（会话头 `model:` 行核验），medium；9 项审查全部 file:line 证据、抓到 1 个实现层 REFUTED + 3 项最小处方，返工证实全部有效，零幻觉引用。仅 medium 档已验证。
- 配额（订阅侧 Pro 5x，5 小时窗口本地消息估算）：Astra 25-225 · Sol 50-500 · Terra 125-1,000 · Luna 1,250-10,000 · 5.4-mini 300-1,750。Astra 最稀缺，排程时优先留给最高价值深审。

### 按任务选择推理档（Owner 使用建议）

下表是 Owner 的使用建议，不是新增能力验证；实际职责和写入范围依调用方最新适用裁决及本次任务授权。

| 建议档 | 适合的任务 |
|---|---|
| light（轻量；实际参数映射为 `low`） | 查资料、解释代码、小修改的补丁建议、文案、日常问答 |
| `medium` / `high` | 复杂调试分析、架构设计、长任务；按当前步骤难度选择，不因耗时长就全程使用 high |
| `xhigh` / `ultra`（ultra 仅限目标宿主明确支持时） | 极难推理、重要审计、长期研究；机械步骤不默认使用高档 |

- 显式模型和档位优先；执行前核对所选模型在目标宿主上的支持情况。不可用时报告差异，不静默替换。
- 本仓只有 `medium` 已有本地前向验证；其余建议不标记为 verified，不扩大自动路由，也不修改 `model-catalog.yml` 的验证数据。显式选择未验证组合时按主文件记录 `explicit_unverified`，requested/actual model 与 reasoning 分开记录。
- “小修改”在仅审核/建议的任务中指补丁建议；任务授权了实现时按其明确文件范围执行。档位建议本身不授予实现权限。

### API、外部 CLI 与宿主参数

以下 API 支持信息于 2026-09-05 核对；跨接口不得照搬字段或推断枚举等价。

| 调用入口 | 推理参数 | 支持边界 |
|---|---|---|
| OpenAI Responses API | `reasoning.effort` | Astra 支持 `low`、`medium`、`high`、`xhigh`、`max` |
| OpenAI Chat Completions API | `reasoning_effort` | 使用该 API 的正式枚举；不是 CLI 配置字段 |
| 外部 Codex CLI | `-c model_reasoning_effort="<level>"` | 核对目标 CLI 版本与所选模型支持的档位；不能用 API 或桌面宿主枚举代替检查 |
| Codex 桌面或其它宿主工具 | 以实际工具 schema 为准，例如 `thinking` / `reasoningEffort` | 只传该工具对所选模型明确支持的值；宿主支持 `ultra` 不证明外部 CLI/API 也支持 |

API 枚举来源：[Astra 官方模型页](https://developers.openai.com/api/docs/models/gpt-6-astra)；API 字段区别见[官方参数说明](https://developers.openai.com/api/docs/guides/latest-model#gpt-6-astra-update-api-and-model-parameters)。`max` 是 API 正式档位，不能遗漏，也不能与宿主的 `ultra` 擅自等同或互换。`light` 是建议用语，只有目标接口支持 `low` 时才按该映射传参；API 不原样接收 `light` 或 `ultra`。支持某档不代表本仓已验证该档。
