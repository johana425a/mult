# 精通之路控制面验收矩阵

日期：2026-11-26
工作区：测试用文件（可丢弃）

## 结论

```text
核心控制面：PASS
真实学习闭环：PASS（review → 答错 → reteach → micro → review）
完整章测/模块总结单条旅程：NOT RUN
```

## P0 控制面

| 项目 | 结果 | 证据 |
|---|---|---|
| 状态定义 | PASS | control_plane.py |
| 转移表 | PASS | 23 个控制测试 |
| 属性测试（任意状态×事件） | PASS | test_every_state_event_is_legal_or_returns_next_action |
| GET /state | PASS | 实时 API |

## P1 服务端

| 项目 | 结果 | 证据 |
|---|---|---|
| quiz/micro/explain/practice 拒绝 | PASS | 工具守卫 |
| 答错 → wrong_reteach | PASS | 真实 UI + DB |
| 答错生成 micro 点 | PASS | DB covered=false |
| reteach → micro_drill | PASS | 真实工具 |
| micro → review_due | PASS | 真实工具 |
| quiz 答对 → study_restate | PASS | 真实 UI |
| 复述 → assess → mastered | PASS | 真实 UI |
| 取消 running turn | PASS | cancel API + DB cancelled |

## P2 前端

| 项目 | 结果 | 证据 |
|---|---|---|
| 通关卡读 control | PASS | 代码 + 无模型旅程 |
| 待答题自动显示 | PASS | Playwright 2 次 |
| 同一题唯一渲染 | PASS | Playwright |
| 跳过 pending | PASS | UI + DB |
| 重启保持 | PASS | API 前后一致 |
| intent + 时长 | PASS | body 文本 |

## P3

| 项目 | 结果 | 证据 |
|---|---|---|
| 新路径 3 题诊断 | PASS | topic_diag_probe_2 |
| 诊断结束进入 study | PASS | study_explain |
| 学习意图 | PASS | control.intent |
| 建议时长 | PASS | estimated_minutes |
| 错题只补该点 | PASS | micro 队列 |
| 变式题进状态机 | NOT RUN | practice 仍禁用 |

## P4

| 项目 | 结果 | 证据 |
|---|---|---|
| 控制测试 | 23/23 PASS | test_control_plane.py |
| 契约测试 | 14/14 PASS | test_question_contract.py |
| review→wrong→reteach→micro→review | PASS | 真实回合 |
| pending-card spec | PASS | 3.7s |
| pending-unique spec | PASS | 8.2s |
| 完整章测/模块总结单条 spec | NOT RUN | 未构造 |
| chapter_test 入口 | PASS | topic_diag_probe_2 |
| chapter_test→assess→mastered 单测 | PASS | test_chapter_test_flows_to_summary |
| doctor 真实工作区 | PASS | P1=0，只读 |

## 未完成项

```text
1. 章测 → 模块总结 → 下一模块 的单条 Playwright
2. 变式题作为正式状态/动作
```

两项都不影响“程序决定状态与动作”的核心目标。

## 复现命令

```powershell
$env:PYTHONPATH="E:\TEST\_github_mult\upstream\DeepTutor"
python tests\r11\test_control_plane.py
python tests\r11\test_question_contract.py
```

```powershell
$env:MASTERY_PENDING_URL="http://127.0.0.1:3792/learning/mastery/<path>/sessions/<session>?dt_workspace=<ws>"
node node_modules\@playwright\test\cli.js test --project=ui-audit tests/e2e/mastery-pending-card.audit.ts
```
