# Changelog

本文件由 soia-meta-skill-release 在每次正式发版时自动更新，与 GitHub Release 同源；
更早的版本演进见 git 提交历史与 GitHub Releases。

## v2.14.0 — 2026-12-02

dispatch：矩阵脚本不再经 shell 执行（技能 2.9.0）。字符串模板里若还带命令替换、变量展开或独立的 shell 操作符，该用例直接记为失败、不执行；提示词文件与工作目录改用 `prompt_file`、`cwd` 两个字段

## 修复
- fix(dispatch): run matrix cases as argv without a shell; refuse shell syntax in string templates; add prompt_file and cwd (2.9.0) (#174)

## 维护
- chore(release): open next train after v2.13.0 (#173)

## v2.13.0 — 2026-11-30

dispatch：下线 agy 命令行派发通道（技能 2.8.0）。agy 无头调用容易触发账号风控；Antigravity 改走桌面端或经支持 ACP 的宿主应用驱动

## 移除
- feat(dispatch): drop agy CLI dispatch channel, slots and quota probe (2.8.0) (#171)

## 维护
- chore(release): open next train after v2.12.1 (#170)

## v2.12.1 — 2026-11-18

dispatch：技能说明补多账号槽位、登录检测与各账号额度查看

## 维护
- docs(dispatch): surface multi-account slots and per-account quota view in description and capability list (2.7.1) (#168)
- chore(release): open next train after v2.12.0 (#167)

## v2.12.0 — 2026-11-18

dispatch：账号槽位支持同一 CLI 多账号（agy 三账号实测），先检测登录再提示，按槽位查看 agy 套餐/额度/模型

## 新增
- feat(dispatch): account slots for multi-account CLIs and per-slot agy quota view (2.7.0) (#164)

## 维护
- chore(release): bump train to 2.12.0-SNAPSHOT (#165)
- chore(release): open next train after v2.11.2 (#163)

## v2.11.2 — 2026-11-18

dispatch：agy 说明更新到 1.5.10，登记 Gemini 4 Argon / Hydrogen 显式派单默认

## 新增
- feat(dispatch): refresh Antigravity CLI to agy 1.5.10 and register Gemini 4 Argon/Hydrogen (2.6.2) (#161)

## 维护
- chore(release): open next train after v2.11.1 (#160)

## v2.11.1 — 2026-11-17

统一 README 中英 9 个技能的门户详情页链接并补充实测常驻 Token 徽章

## 维护
- docs(readme): unify portal skill page links and add measured always-on token badge (#158)
- chore(release): open next train after v2.11.0 (#157)

## v2.11.0 — 2026-11-11

第二批下线技能（15 → 9），只保留日常在用的工程与 UI 方法

## 移除
- 删除 `soia-dev-open-design-ops`、`soia-dev-doc-sync`、`soia-dev-draft-feature-spec`、`soia-dev-officecli-ops`、`soia-dev-terminal-ops`、`soia-dev-project-scaffold`（含此前并入的 AI 项目指令顾问能力）；旧入口不留别名

## 维护
- 保留的 9 个技能功能不变，只收掉对已下线技能的引用
- README 中英、技能目录、三宿主插件说明、WorkBuddy 专家清单与人设同步到 9 个技能

## v2.10.0 — 2026-11-11

下线没人用的技能、合并重叠技能（20 → 15）

## 移除
- 删除 `soia-dev-release-plan-checklist`、`soia-dev-test-draft-doc`、`soia-dev-archify-diagrams`、`soia-dev-drawio-visio-diagrams`

## 合并
- `soia-dev-agent-md-advisor` 并入 `soia-dev-project-scaffold`：诊断、起草、精简 AI 项目指令的能力与触发词都保留，旧入口不留别名

## 维护
- README 中英、技能目录、WorkBuddy 专家清单与人设同步到 15 个技能

## v2.9.1 — 2026-09-30

技能按强模型精简；调度技能登记 gpt-6.1-sol（不进路由）并适配 Codex 0.159.2

## 新增
- feat(dispatch): enable gpt-6.1-sol on Codex CLI 0.159.2 and refresh executor CLI version checks
- feat(dispatch): register gpt-6.1-sol as unrecognized on Codex CLI 0.158.0 + ChatGPT account

## 修复
- fix(dispatch): keep gpt-6.1-sol available but out of auto-routing (Owner: not used for now)

## 维护
- refactor(skills): slim SKILL.md and references for strong models (2026-09-30)
- chore(release): open next train after v2.9.0 (#148)

## v2.9.0 — 2026-09-29

dispatch: Claude Sonnet 5.5 verified and routable

## 新增
- feat(dispatch): Claude Sonnet 5.5 verified and routable (2.6.0)

## 维护
- chore(release): open next train after v2.8.6 (#145)

## v2.8.6 — 2026-09-25

dispatch 2.5.2: verified dsh headless --session-id resume path

## 维护
- docs(dispatch): record verified dsh headless --session-id resume (2.5.2)
- chore(release): open next train after v2.8.5 (#142)

## v2.8.5 — 2026-09-25

dispatch 2.5.1: executor_watch no longer lets echoed transcript text override a clean hand-back

## 修复
- fix(dispatch): executor_watch soft rules no longer override a clean hand-back (2.5.1)

## 维护
- chore(release): open next train after v2.8.4 (#139)

## v2.8.4 — 2026-09-25

dispatch 2.5.0: codex session evidence and resume template, executor liveness and exit classification, Claude Code/agy/qoder re-verification

## 新增
- feat(dispatch): codex session evidence, executor liveness/exit classification, CLI re-verification (2.5.0)

## 维护
- chore(release): open next train after v2.8.3 (#136)

## v2.8.3 — 2026-09-25

dispatch 2.4.0: dsh v4 session evidence, unified usage records and local aggregation for Jev recommendations

## 新增
- feat(dispatch): dsh v4 session evidence, unified usage records, local aggregation (2.4.0)

## 维护
- docs(dispatch): dsh headless NO_ADAPTER for xiaomi and --session-id prefix/cwd rules
- chore(release): open next train after v2.8.2 (#133)

## v2.8.2 — 2026-09-23

review-code 1.3.0：回源「什么算验过」门禁一节（CI 配置为门清单权威、基线对拍、退出码取法、只读）

## 修复
- fix(review-code): upstream the 'what counts as verified' gate section (1.3.0) (#131)

## 维护
- chore(release): open next train after v2.8.1 (#130)

## v2.8.1 — 2026-09-23

dispatch 技能 2.3.0：GPT-6 与 MiMo 模型目录、官网价格核验、GPT-6 自动选模、显式 Jev 调用与 dsh 会话取证脚本

## 新增
- feat(dispatch): GPT-6/MiMo catalog, verified pricing, opt-in Jev check, dsh session evidence (#128)

## 维护
- chore(release): open next train after v2.8.0 (#127)

## v2.8.0 — 2026-09-14

Improve external CLI progress visibility and effective-provider dispatch evidence.

### Changed
- Dispatch skill 2.2.1 adds real-time Claude stream-json forwarding while preserving complete output, failure exit codes and timeout handling; JSON output remains compatible.
- Clarify actual-model evidence and DSH explicit dispatch: effective cloud providers retain verified availability gates; local-only endpoints do not claim verified automatic routing.
- Preserve documented limitations: provider balance observations are caller-supplied; no universal balance probe is introduced.

### Verification
- Tooling tests: 63 passed; streaming wrapper selftest: 13 passed; strict audit, catalog, expert manifest and installation-section checks passed.
- Existing implementation and incremental documentation review completed by Opus; no installation, cache cleanup or branch/worktree deletion.

## v2.7.1 — 2026-09-14

Reduce unnecessary skill loading and repeated confirmations while preserving engineering safety.

### Changed
- Narrow implementation and protocol triggers; ordinary wording fixes do not start engineering governance.
- Make formal acceptance templates and maintenance selftests conditional; retain genuine behavior verification and model/quota evidence.
- Split GitHub command patterns into an on-demand reference; reuse an unchanged approved workflow without automatic branch cleanup.
- Simplify repository instructions; skill versions: dispatch 2.1.1, draft-feature-spec 3.2.1, enforce/implement/review 1.2.2, github-ops 2.3.1.

### Verification
- Tooling tests: 63 passed; quota/model route fixtures: 85/85; strict audit, catalog, expert manifest and host coverage checks passed.
- No installation, cache cleanup, branch/worktree deletion or protection changes.

## v2.7.0 — 2026-09-14

Simplify skill routing and review workflows while preserving authorization, quota and validation gates.

### Added
- Dispatch supports an explicit different-model independence policy; the default remains different-family, and the same actual model cannot review itself.

### Changed
- Scope skill loading, CLI dispatch references, UI threshold maintenance and task views to the actual task.
- Use one authorized review pass; native subagents do not require the external CLI dispatch flow.
- Allow an empty applicable-skills list when no installed skill fits, without inventing an unrelated dependency.
- Skill versions: dispatch 2.1.0; audit-ui, implement-task and review-code 1.2.1; show-task-html 0.5.1.

### Verification
- Route selftests: 85/85; tooling unit tests: 63/63; strict skill audit and generated catalog checks passed.
- Quota evidence binding, no-quota blocking and same-model independence checks remain enforced.

## v2.6.1 — 2026-09-14

Enforce quota evidence binding at the routing boundary.

## 修复
- fix(dispatch): enforce quota evidence binding at route boundary (#116)
- fix(dispatch): bind quota precheck to the selected bucket, block by quota scope

## 维护
- chore(release): open next train after v2.6.0 (#115)

## v2.6.0 — 2026-09-12

额度预检改读实时额度（新增 live_quota_state/quota_reset_at/executor_config_model）+ applicable_skills 升为输入契约必填、触发词降为兜底

## 修复
- fix(dispatch): 额度「唯一可用桶」表述收窄到当次探测范围
- fix(dispatch): 额度预检改读实时额度 + 「适用技能」升为输入契约必填

## 维护
- chore(release): bump train to 2.6.0-SNAPSHOT (behavior change: 额度预检改读实时额度 + applicable_skills 升为必填)
- chore(release): open next train after v2.5.0 (#113)

## v2.5.0 — 2026-09-11

自动独立评审上线 + 技能触达修复（适用技能字段、触发词书面语变体、失效模式回填）

## 新增
- feat(dev): 完成后自动发起独立评审 + 技能触达修复（A/B/C 三组） (#110)

## 维护
- chore(release): bump train to 2.5.0-SNAPSHOT (auto independent review is a behavior change) (#111)
- chore(release): open next train after v2.4.0 (#109)

## v2.4.0 — 2026-09-11

P1 批：8 份结构性 references + UI 阈值一致性校验器 + 指令 227 执行面板收敛纪律

## 新增
- feat(skills): P1 批 8 项 references + 列车小修 2 项 + UI 阈值校验器 + 指令 227 执行纪律 (#106)

## 维护
- chore(release): bump train to 2.4.0-SNAPSHOT (P1 batch adds 8 references + checker) (#107)
- chore(release): open next train after v2.3.0 (#105)

## v2.3.0 — 2026-09-11

P0 六项 references 补强（任务书模板/claim 两档协议/验收线 Closed-Open 契约/失效模式反例/UI 量化判据/正向表述准则）+dsh 证据字段升级

## 新增
- feat(skills): P0 六项 references 补强（任务书/claim/失效模式/UI 判据/验收线/正向约束） (#103)

## 修复
- fix(dispatch): dsh 证据字段升级为 session 取证口径并统一按量计费表述 (#102)

## 维护
- chore: 列车提为 2.3.0-SNAPSHOT（P0 references 批属新能力，按 minor 规则）
- chore(release): open next train after v2.2.1 (#101)

## v2.2.1 — 2026-09-11

dsh session 取证法入技能（model_integrity 可验证）+成本口径纠正为按量计费

## 维护
- docs(dispatch): dsh session 取证法入技能并纠正成本口径 (#99)
- chore(release): open next train after v2.2.0 (#98)

## v2.2.0 — 2026-09-11

dispatch 技能登记 DeepSeek V4.1 Flash（deepseek-flash）并弃用 v4 旧名；路由/证据/文档同步

## 新增
- feat(dispatch): register DeepSeek V4.1 Flash, deprecate v4 names (#96)

## 维护
- chore(release): promote train to 2.2.0-SNAPSHOT (feat aboard)
- chore(release): open next train after v2.1.0 (#95)

## v2.1.0 — 2026-09-08

统一工程与 UI 技能真源；精简方法入口，图表与设计工具按需使用。

## 新增
- feat(dev): consolidate architecture and UI skills with local progressive guidance (#92)

## 维护
- chore(release): prepare v2.1.0 architecture and UI train (#93)
- chore(release): open next train after v2.0.0 (#91)

## v2.0.0 — 2026-09-08

T5 第一批：精简编码协议、合并实现修复、一次只读审查与轻量展示，移除旧入口

## 新增
- feat(dev)!: consolidate engineering skills and simplify show-me (#88)

## 维护
- chore(release): prepare v2 major train for removed skill entries (#89)
- chore(release): open next train after v1.13.1 (#87)

## v1.13.1 — 2026-09-07

Clarify scoped autonomy and Astra guidance; repair dispatch release self-checks

## 修复
- fix(dispatch): validate single-run evidence and pin historical price fixture (#85)

## 维护
- docs(dispatch): astra high unlocked for docs/design/review per owner update
- chore(release): open next train after v1.13.0 (#84)

## v1.13.0 — 2026-09-05

Add verified Astra reviewer profile and clarify task-scoped approvals and visualization

## 新增
- feat(dispatch): add GPT-6 Astra reviewer-role profile with forward-verified evidence

## 维护
- chore(release): prepare minor train and complete install guidance (#82)
- docs: clarify autonomy and preserve explicit approval gates (#81)
- chore(release): open next train after v1.12.3 (#80)

## v1.12.3 — 2026-09-04

show-task-html 0.3.2 实际交付：信息密度与视觉体系重做（v1.12.2 因 dev 未推送而空发，本版补上）

## 修复
- fix(dev): repair mobile clipping and status visibility
- fix(dev): prevent task HTML density clipping

## 维护
- style(dev): densify task HTML view
- chore(release): open next train after v1.12.2 (#78)

## v1.12.2 — 2026-09-04

show-task-html 0.3.2：信息密度与视觉体系重做（KPI 不裁切、任务行三列对齐、字号收敛 5 档、中文排版、移动端收紧）

## 维护
- chore(release): open next train after v1.12.1 (#76)

## v1.12.1 — 2026-09-04

新增紧凑 progress 视图：KPI、任务、阻塞与下一步

## 修复
- fix(dev): add compact progress visualization (#74)

## 维护
- chore(release): open next train after v1.12.0 (#73)

## v1.12.0 — 2026-09-04

新增 soia-dev-show-task-html：用最小视图解释 AI 代码调用链、数据流与架构边界

## 新增
- feat(dev): add task HTML visualization skill (#71)

## 维护
- chore(release): open next train after v1.11.0 (#70)

## v1.11.0 — 2026-09-02

dispatch 技能适配 2026-09-02 Claude 模型体系：Fable 5.1/Opus 5 目录、fallback/辅助模型/unrecognized 解析、Independence Gate、模型探测脚本

## 新增
- feat(dispatch): adapt claude model handling to the 2026-09-02 CLI reality (#67)

## 维护
- chore(release): promote train to 1.11.0-SNAPSHOT (feat in dev) (#68)
- chore(release): open next train after v1.10.0 (#66)

## v1.10.0 — 2026-08-31

dispatch 技能:vision-exp low 档 Pi 实测证据入档、DSH 诊断试点合格记录、codex 沙箱禁监听边界登记;技能 1.4.0

## 新增
- feat(dispatch): record pi vision-exp low smoke and codex sandbox listen limits

## 维护
- chore(dispatch): bump skill to 1.4.0 and open 1.10.0 train
- docs(dispatch): record dsh vision-exp diagnosis trial evidence
- chore(release): open next train after v1.9.3 (#64)

## v1.9.3 — 2026-08-28

Add truthful DeepSeek V4 Flash Vision dispatch metadata and unverified routing gates.

## 新增
- feat(dispatch): register DeepSeek vision model (#62)

## 维护
- chore(release): open next train after v1.9.2 (#61)

## v1.9.2 — 2026-08-21

dispatch 技能 1.3.5：修正 dsh patch/settings 优先级错误断言、pi 中文×工具死循环入册、派发端点验证纪律

## 修复
- fix(agent-cli-dispatch): 修正 dsh patch/settings 优先级错误断言+pi 中文×工具死循环入册（1.3.5）

## 维护
- chore(release): open next train after v1.9.1 (#59)

## v1.9.1 — 2026-08-20

agent-cli-dispatch：dsh 补 settings.yaml 持久化与 NO_ADAPTER 诊断、历史会话触发陷阱、模型身份验证阶梯

## 维护
- docs(agent-cli-dispatch): dsh 补 settings.yaml 持久化/NO_ADAPTER 诊断、会话触发陷阱、身份验证阶梯（1.3.4）
- chore(release): open next train after v1.9.0 (#57)

## v1.9.0 — 2026-08-20

dispatch claude code 调用默认 auto + dsh 执行器支持

## 新增
- feat(agent-cli-dispatch): claude code 调用默认 --permission-mode auto (1.3.3) (#55)
- feat(agent-cli-dispatch): 支持 dsh 执行器并沉淀本地端点派发纪律

## 维护
- chore(train): dev 含 feat（dsh 执行器 + claude permission auto），列车提为 minor
- chore(release): open next train after release

## v1.8.0 — 2026-08-06

agent-cli-dispatch pi 运行时与执行器能力矩阵、渐进式披露重构、私密数据章节收口

## 新增
- feat(dispatch): pi runtime support, progressive disclosure and executor capabilities (#47)
- feat(dispatch): add pi (pi-coding-agent) executor support (#40)

## 修复
- fix(skills): 8 个技能补齐 description 触发词，符合 SKILL_SPEC 路由契约 (#50)
- fix(metadata): real timestamps from git history (was 00:00:00) (#46)

## 维护
- chore(release): feat 在列,版本列车提为 next-minor
- chore(skills): 补上安装章节改动遗漏的版本 bump (#52)
- docs(skills): 安装章节补齐三个一等宿主 (#51)
- docs(agents): branch off main; releases fast-forward dev onto main (#49)
- chore(skills): close private data handling warnings (#48)
- chore(release): switch dev train to patch level (#44)
- chore(release): open next train after v1.7.0 (#43)
- release: finalize v1.7.0 (drop -SNAPSHOT) (#41)
- docs(changelog): seed with current release baseline (#39)
- docs(agents): dev-branch integration workflow (#38)
- chore(release): open dev branch — audit on dev, version train 1.7.0-SNAPSHOT

## v1.7.0 — 2026-08-03

dispatch 新增 pi (pi-coding-agent) 执行器支持

## 新增
- feat(dispatch): add pi (pi-coding-agent) executor support (#40)

## 维护
- docs(changelog): seed with current release baseline (#39)
- docs(agents): dev-branch integration workflow (#38)
- chore(release): open dev branch — audit on dev, version train 1.7.0-SNAPSHOT

## v1.6.0 — 2026-08-01

工程协议、代码审查、缺陷修复、任务执行与终端操作。
