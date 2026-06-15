# Codex Execution Plans

An ExecPlan is a self-contained implementation plan that a coding agent or a human contributor can follow to deliver working, observable behavior. Treat the reader as new to this repository: they have the current working tree and the ExecPlan, but no memory of prior discussion.

## How To Use ExecPlans

When authoring an ExecPlan, read the relevant source material first, then make the plan specific to this repository. The plan must explain why the work matters, what files will change, what commands to run, what success looks like, and how to recover from partial progress.

When implementing an ExecPlan, do not stop at vague next steps. Move through the next milestone, keep the plan updated, and record discoveries and decisions as they happen.

## Requirements

Every ExecPlan must be self-contained, beginner-readable, and outcome-focused. It must produce demonstrably working behavior, not only code that appears to satisfy a checklist. Define repository-specific terms the first time they appear.

Every ExecPlan must include and maintain these sections:

- `Purpose / Big Picture`
- `Progress`
- `Surprises & Discoveries`
- `Decision Log`
- `Outcomes & Retrospective`
- `Context and Orientation`
- `Plan of Work`
- `Concrete Steps`
- `Validation and Acceptance`
- `Idempotence and Recovery`
- `Artifacts and Notes`
- `Interfaces and Dependencies`

## Style

Prefer prose over tables and long lists. The `Progress` section is the exception: it must use checkboxes and timestamps. Keep milestones independently verifiable. Write exact commands with the working directory. State expected output or observations clearly enough that a novice can tell success from failure.

## Safety

Prefer additive, testable changes. Make steps idempotent where possible. If a command can fail halfway, describe how to retry. If a destructive operation is ever required, describe backups and ask for confirmation before running it.

## Source

This local planning convention is adapted for this repository from OpenAI's public guidance on using `PLANS.md` for multi-hour Codex work.

