---
name: start-feature
description: Start a new feature or milestone step. Reads the design doc, presents an architecture-level plan for the developer to approve, creates a branch, and builds the feature step by step.
argument-hint: "<feature or milestone, e.g. 'milestone 1: staff accounts'>"
disable-model-invocation: true
---

# Start a feature

Feature: $ARGUMENTS

## 0. Name the session
Before anything else, rename this session so it's easy to find in the sidebar. Use a short title in the form `M<milestone> · <Feature name>`, for example `M1 · Database foundation` (take the milestone from CLAUDE.md's Project status; for a fix, use `Fix · <what>`).
- In the Claude desktop app, call `mcp__ccd_session_mgmt__set_session_title` with that title. If it's only listed as a deferred tool, load it first with ToolSearch (`select:mcp__ccd_session_mgmt__set_session_title`).
- If the tool isn't available (for example in the terminal CLI), skip this step silently.

## 1. Understand it
Read selectively: this session's context has to last the whole feature, so load only what this feature needs.
- **Design doc** (`Gym Check-In & Subscription System — Design Doc.md`): list its headings first (grep for `^#` with line numbers), then read only the sections this feature needs, using offset and limit. Don't read the whole file.
- **Decisions:** read the index `docs/decisions/README.md`, then open only the records whose "Read when" matches this feature.
- **Follow-ups:** read the current milestone's section and "Any feature" in `docs/follow-ups.md`.
- **Existing code:** look at the code this feature touches. If finding it means a wide search across many files, hand that sweep to an Explore subagent and ask for a short summary (files, functions, patterns to follow), so the raw search results stay out of this session.
- If the feature is unclear, contradicts the design doc, or depends on an open question in the doc, stop and ask before planning.

## 2. Plan it
Present a short plan, written at the architecture level:
- **Goal:** one sentence.
- **What gets built (the scope):** a numbered list, in plain words from the staff's or customer's side, of every screen, button, field, list, filter, message and rule this feature adds or changes, including behaviour changes to existing screens. This list is the contract: anything not on it is not built.
- **Not in this feature:** the nearby things someone might expect but this feature won't do (including follow-ups it leaves for later).
- **Architecture:** the components this feature adds or changes, what each is responsible for, how data flows between them (and between the admin and public apps), and where each sits in the layout (`app/core`, `app/admin`, `app/public`). Outline any new tables or route contracts.
- **Steps:** 3–8 small steps, each a reviewable change (roughly one commit each). For each step, one line on what it delivers and how it will be tested.
- **Protected areas:** flag any step that touches a protected area from CLAUDE.md (auth, cookie/linking, plan/price/report logic, schema).
- **Decisions needed:** any library, schema or route choice that needs the developer's call, with options and a recommendation.
- **Risks and trade-offs:** what could go wrong or be hard to change later, and what this feature deliberately leaves out.

Then ask whether the plan looks right, and get an answer on each decision and an explicit OK on the scope list. Don't write any code until the developer approves.

## 3. Set up
After approval:
- Make sure the working tree is clean. If it isn't, ask what to do.
- Create the branch from `main`: `feature/<short-kebab-name>` (or `fix/...` for a bug fix).
- **In a worktree** (a parallel feature: `git rev-parse --git-dir` differs from `--git-common-dir`), create the branch here with `git switch -c feature/<name>`, never in the main folder (the first path in `git worktree list`). Then set the worktree up once:
  - Copy the git-ignored local files from the main folder: `.env`, `.env.demo` and `branding/`, with `cp`. Never print or read them.
  - `uv sync`, `npm ci --prefix frontend`, `npm run build --prefix frontend`.
  - Make this worktree's own demo database (CLAUDE.md, Commands, "Demo data").
  - Test in the browser only on the slot the brief names (CLAUDE.md, Workflow, "Parallel features"). The pre-commit hooks are shared with the main folder: don't run `pre-commit install`.
- Track the steps in a todo list.

## 4. Work through the steps
- Implement one step at a time, and run the affected tests (CLAUDE.md, "How we work") and ruff. Run tests quietly, `uv run pytest -q --tb=short <files>`, so a pass is one line and a failure only its short traceback. Run them here, not in a subagent: a few files are cheaper than a subagent's cold start.
- After each step, give a short architecture-level summary: what it adds, how it fits with the rest, any deviation from the plan, and anything risky. No line-by-line code walkthrough.
- **Stay inside the approved scope list.** Before each step, say in one line which scope items it builds. If something not on the list seems needed or useful (a new field, filter, button, message, rule or behaviour), stop and ask; build it only after an OK, and add it to the list. Never add it quietly and mention it afterwards.
- After each step's summary, name anything built that isn't on the scope list. There should be none.
- If a step turns up a decision that wasn't in the plan (library, schema, route contract, folder structure, protected area), stop and ask before going on.
- **Commit after each approved step.** Once the developer is happy with a step, suggest a Conventional Commit message for it. Committing stays their call: never commit without being asked.
- If a significant technical decision comes up, suggest recording it with `/decision`.
- When all steps are done and committed, tell the developer to run `/finish-feature`.
