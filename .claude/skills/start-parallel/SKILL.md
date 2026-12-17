---
name: start-parallel
description: Start up to three features at once, each in its own session and git worktree, each opening with /start-feature and its own test slot.
argument-hint: "<feature>; <feature>; <feature>"
disable-model-invocation: true
---

# Start features in parallel

Features: $ARGUMENTS

## 1. Check
- Split the features on `;`. Two or three only: one feature goes through `/start-feature` in a new session as usual, and more than three is refused (CLAUDE.md, Workflow, "Parallel features").
- Find each feature in `docs/follow-ups.md` ("After launch: requested changes") or the design doc. If one isn't there or is unclear, ask.
- The main folder (the first path in `git worktree list`) is on `main`, clean and up to date with `origin/main` (`git fetch origin`, then `git pull --ff-only` if it's behind). If it's on another branch or has changes, stop and say so: new worktrees are cut from `main`, and a stale `main` gives the sessions old docs.
- **Overlap:** from each feature's description and a quick look at the code it will touch, name the core modules, pages, report code and migrations each one changes. If two change the same core module, page or report, or both add a migration, say which and suggest running one of them later. Start them together only with the developer's OK.
- Ask nothing else. Show the plan in one short list (feature, slot, what it touches) and start.

## 2. Start the sessions
For each feature, in order, give it the next free slot (A, B, C; a slot is taken while a linked session that holds it is still running) and call `mcp__ccd_session__start_session` (load it with ToolSearch if it's deferred) with:
- `initiation: "user_asked"`, `context: "fresh"`, `use_worktree: true`
- `title`: the feature's short name; `name`: a short handle from it
- `branch_name`: the feature's short kebab name
- `prompt`: exactly `/start-feature <feature> (test slot <X>)`, the command first, nothing before it
- `background`: that this is one of several features running in parallel, each in its own worktree; the others' names and slots; that it must not edit the main folder or the other features' files, and tests in the browser only on its own slot.

Before each call write a bold title line and one sentence, as the session rules ask; call `mcp__ccd_session__mark_chapter` once first ("Parallel features").

## 3. Report
List each session with its link, slot and branch. Remind the developer:
- Each session stops for their OK on its plan and on every step.
- Merge them one at a time; each one's `/finish-feature` catches up with `main` first.
- If a session didn't run `/start-feature` from its first message, type the command into it.
