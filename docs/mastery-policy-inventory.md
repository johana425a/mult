# Mastery turn policy inventory (P0)

Scope: every place that decides a mastery state, an allowed action, or an
allowed tool. This is a read-only inventory for the execution-chain
consolidation; no behaviour changes yet.

## 1. Current decision points

| Location | What it decides | Problem | Disposition |
| --- | --- | --- | --- |
| `learning/control_plane.py::build_state` | state id, action, blockers | authoritative source | KEEP |
| `learning/control_plane.py::transition` | state transitions | authoritative source | KEEP |
| `learning/control_plane.py::apply_quiz_result` | quiz result transition, review/assess routing | authoritative source | KEEP |
| `capabilities/mastery/loop.py::pre_loop` | calls `MasteryStatusTool`, injects status + lesson brief | builds state indirectly through the tool | REPLACE with policy resolve |
| `capabilities/mastery/loop.py::finish_instruction` | reads `mastery_control_state`, review/card/graded flags | second state consumer | READ policy |
| `agents/loop/pipeline.py::_mastery_state_id` | builds state at turn start to filter tools | independent build | REPLACE with policy |
| `agents/loop/pipeline.py::MASTERY_STATE_TOOLS` | hard-coded state -> tools map | duplicate owner | DELETE |
| `runtime/agentic/tool_dispatch.py::_mastery_tool_allowed` | static mastery tool set at dispatch | ignores state; second owner | REPLACE with policy.allowed_tools |
| `capabilities/mastery/tools.py::MasteryStatusTool` | returns `control` built from `build_state` | status snapshot owner | READ policy / serialize it |
| `capabilities/mastery/tools.py::MasteryQuizTool` | builds control, calls `_review_scope_refusal` | duplicate scope guard | DELETE guard, trust dispatch |
| `capabilities/mastery/tools.py::MasteryExplainTool` | builds control, calls `_review_scope_refusal` | duplicate scope guard | DELETE guard |
| `capabilities/mastery/tools.py::MasteryAssessTool` | builds control, calls `_review_scope_refusal` | duplicate scope guard | DELETE guard |
| `capabilities/mastery/tools.py::MasteryPracticeTool` | builds control, checks `"practice" in allowed_actions` | action check outside dispatch | READ policy |
| `capabilities/mastery/tools.py::MasteryReteachTool` | builds control, checks `pending_action != "reteach"` | state check outside dispatch | READ policy |
| `capabilities/mastery/tools.py::MasteryModeTool` | builds control, `_mode_switch_blocked` | second state map | READ policy |
| `capabilities/mastery/capability.py::run` | sets `mastery_mode=True` | entry flag, not state | KEEP as transport |
| `capabilities/mastery/pipeline.py::run` | inherits chat loop surface | harness path can bypass tool filter | MUST read policy in dispatch |

## 2. Duplicated decisions found

### State resolved in more than one place

```text
MasteryStatusTool
MasteryQuizTool
MasteryExplainTool
MasteryPracticeTool
MasteryReteachTool
MasteryAssessTool
MasteryModeTool
agents/loop/pipeline.py::_mastery_state_id
```

Eight independent `build_state` / `build_control_state` calls in one turn is
the structural cause of "one layer says quiz, another says assess".

### Tool permission decided in more than one place

```text
agents/loop/pipeline.py::MASTERY_STATE_TOOLS
runtime/agentic/tool_dispatch.py::_mastery_tool_allowed
capabilities/mastery/tools.py::_review_scope_refusal
capabilities/mastery/tools.py::_mode_switch_blocked
```

The dispatch layer does not know the state; the pipeline map does not know the
turn's actual context on the harness path; the tool guards contradict both.

### Mode decided in more than one place

```text
MasteryPathCapability.run sets mastery_mode
request_preparer propagates mastery_control_state
MasteryLoopCapability.augment_kwargs propagates _mastery_session_mode
quiz/assess re-check review scope
```

## 3. Target single owner

```text
control_plane resolves state
        ↓
resolve_mastery_policy(progress, mode, brief) once per turn
        ↓
context.metadata["mastery_policy"]
        ↓
capability / pipeline / dispatch / tools read it
```

Policy fields:

```text
state_id
mode
objective_id
objective_name
pending_action
allowed_actions
allowed_tools
coverage
brief_hash
blockers
```

## 4. Keep / delete list

KEEP:

```text
build_state
transition
apply_quiz_result
MasteryStatusTool (serialize policy, do not re-resolve)
capability mastery_mode flag (transport only)
```

DELETE:

```text
MASTERY_STATE_TOOLS
_mastery_tool_allowed static set
_review_scope_refusal
_mode_switch_blocked state map
quiz / assess / explain internal review-scope checks
practice internal allowed_actions check
```

REPLACE:

```text
_mastery_state_id -> read policy
each tool's build_control_state -> read policy.pending_action
dispatch static set -> policy.allowed_tools
```

## 5. Evidence collected

Search counts in the current tree:

```text
build_control_state   9
build_state           8
allowed_actions       4
_review_scope_refusal 4
_mode_switch_blocked  2
MASTERY_STATE_TOOLS   2
_mastery_tool_allowed 3
mastery_mode          22
control_state         44
```

These counts are the baseline for the deletion phase: after P4 the duplicate
guards should be zero, while `build_state` remains only in the control plane
and policy resolver.

## 6. Open risks

- Harness execution may not carry `mastery_mode`; dispatch must read the policy
  from a transport that survives that path.
- Rebind (`mastery_switch`) and mode change must invalidate the policy.
- `module_summary` and `next_module` have no action tool; policy must still be
  explicit.
- The status payload currently builds `control` itself; after P1 it should
  serialize the same policy instead of building a second snapshot.
