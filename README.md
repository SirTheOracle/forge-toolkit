# Forge Toolkit

A multi-agent orchestration system for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and [Codex](https://github.com/openai/codex). Runs adversarial planning, implementation, QA, and automated code review using coordinated AI agents in tmux. Forge supports Claude-only sessions and sessions with Codex workers.

## What It Does

Forge provides structured multi-agent workflows where independent agents investigate problems from different angles, then a synthesizer merges the best of both. This catches blind spots that a single agent would miss.

**Core skills:**

| Skill | Agents | Purpose |
|-------|--------|---------|
| `adversarial-proposal` | 3 Opus | 4-round adversarial planning for complex features |
| `adversarial-lite` | 2 Sonnet + 1 Opus | 2-round lite planning for smaller tasks |
| `adversarial-implementation` | 3 Opus | Produce vetted implementation diffs from a plan |
| `adversarial-qa` | 3 agents | Independent QA testing with cross-verification |
| `adversarial-verify` | 1 agent | Re-run tests + pixel-diff to verify fixes |
| `forge-coder` | 1 agent | Execute implementation.md diffs procedurally |
| `docs-refresh` | 1 agent | Living documentation from code |
| `proposal-reviewer` | 1 agent | Independent proposal review |

**Infrastructure:**

| Component | Purpose |
|-----------|---------|
| `forge-bridge` | Cross-pane messaging between Claude/Codex instances in tmux |
| `forge-start` | Launch a 5-pane tmux session with an orchestrator and two or four workers |
| `forge-dispatch-review` | Auto-dispatch commit reviews to Codex B |
| `forge-orchestrator` | Pipeline orchestration skill for multi-stage workflows |
| Post-commit hook | Queue code reviews for every git commit |

## From zero to first pipeline

Forge supports Apple Silicon macOS with the Xcode Command Line Tools and Homebrew
at `/opt/homebrew`. Intel Macs and custom Homebrew prefixes are unsupported.
You need your own Claude subscription with Opus access (`claude-opus-5-5`), your
own GitHub login and, if you want Codex workers, your own ChatGPT login.

1. Install the Command Line Tools with `xcode-select --install` and wait for
   installation to finish. Install [Homebrew](https://brew.sh/) at its default
   Apple Silicon prefix, then run:

   ```bash
   /opt/homebrew/bin/brew install tmux gh python node terminal-notifier
   /opt/homebrew/bin/brew install --cask swiftbar
   # Optional for Claude + Codex:
   /opt/homebrew/bin/brew install --cask codex
   ```

2. Add this line to `~/.zprofile` and open a new login shell. Keep the Forge venv
   ahead of Homebrew Python in tmux as well.

   ```bash
   export PATH="$HOME/bin:$HOME/.local/share/forge/venv/bin:/opt/homebrew/bin:$PATH"
   ```

3. [Install Claude Code natively](https://code.claude.com/docs/en/overview) with
   `curl -fsSL https://claude.ai/install.sh | bash`. If needed, add
   `export PATH="$HOME/.local/bin:$PATH"` above the Forge PATH line in
   `~/.zprofile` and open a new login shell. Run `claude` and sign in with your
   subscription. Forge launches your account's CLI with its own status line.

4. Run `gh auth login` and confirm with `gh auth status`.

5. If you installed Codex, run `codex login` and confirm with `codex login status`.
   All legacy Forge panes share the usual CLI login for their provider.

6. Clone and install. You can place the checkout in a path with spaces.

   ```bash
   git clone https://github.com/SirTheOracle/forge-toolkit.git
   cd forge-toolkit
   FORGE_TOOLKIT="$(pwd -P)"
   ./install.sh --check --claude-only
   ./install.sh --claude-only
   forge doctor
   ```

   Use `--with-codex` in both installer commands if you want Codex workers.
   The preflight checks Homebrew Python before Forge creates its venv and
   installs PyYAML. The installer then verifies that the Forge interpreter can
   import PyYAML. Expect `COMMAND_CENTER_APP ok`, `INSTALL scope=full`, and
   `required_missing=0` from `forge doctor`. If SwiftBar or terminal-notifier is
   missing, the installer lists the missing component under `scope=partial`.
   Re-run `./install.sh` after correcting a failure. `./install.sh --uninstall`
   removes Forge-owned installation files and leaves your provider logins intact.

7. Run `forge-watch install` and `forge-watch selftest`. Confirm that the watcher
   reports the Forge venv interpreter, imports PyYAML, and sends a notification.

8. Use a Git project where you can create branches and pull requests. Configure
   `git config user.name "Your Name"` and `git config user.email "you@example.com"`.
   If you are starting from a new local repository, commit your starter files and
   run `gh repo create forge-smoke --private --source . --push` to create the
   remote. For a fresh-account smoke run, you can also begin with
   `gh repo create forge-smoke --private --clone`, add a toy module and test, then
   commit and push them. Run the following from the project root with
   `FORGE_TOOLKIT` set to the checkout path from step 6.

   ```bash
   mkdir -p .claude scripts/hooks
   cp "$FORGE_TOOLKIT/hooks/post-commit-review.sh" scripts/hooks/
   "$FORGE_TOOLKIT/hooks/install-hooks.sh"
   printf 'project:\n  name: "Forge Smoke"\n' > .claude/forge-project.yml
   forge register .
   ```

   The hook installer queues commit reviews. `forge register .` installs the
   project's other Forge hooks and the local `.dev/` exclusion. On an existing
   project, retain any existing `.claude/forge-project.yml` and adjust it using
   [the example](config/forge-project.example.yml).

9. Run `forge-start smoke1` at the project root. It prints its physical worktree
   path under `<project>/.forge-worktrees/`; use that path for subsequent project
   edits. Accept each CLI's folder trust prompt. In Codex panes 3 and 4, run
   `/hooks` and trust the Forge hooks if prompted. In Claude-only mode those
   panes show the absent-seat message, and `forge-bridge health` reports
   `state=absent` for each.

10. In pane 0, enter `! forge-bridge reset-prove --worker claude-opus --record`.
    In Claude + Codex mode, also enter
    `! forge-bridge reset-prove --worker codex-a --record`.
    Expect `result=confirmed`. The shipped capability seed starts unproven.
    See [Worker Context Hygiene](docs/forge-operator-guide.md#worker-context-hygiene)
    for recovery if the proof fails.

11. In the session worktree, create `.dev/proposals/smoke/problem-statement.md`
    using ten lines like these:

    ```md
    # Smoke test
    ## Problem
    State a small, measurable defect or improvement in the toy module.
    ## Expected behavior
    Describe one result the user can observe.
    ## Scope
    Name the module and test to change.
    ## Out of scope
    Exclude unrelated cleanup and release actions.
    ## Verification — Name the command and expected output.
    ```

    Add `constraints.yml` beside the problem statement before dispatch. For this
    toy project, if you have no separately recorded operator constraints, use:

    ```yaml
    schema: forge-constraints/1
    constraints: []
    none_recorded_reason: "Toy smoke run with no separate operator constraints."
    ```

    For a real project, run `forge-bridge constraints init --slug <slug>`,
    record the operator's actual constraints, and validate the ledger with
    `forge-bridge constraint-check --slug <slug>`.

12. In pane 0, enter `/forge pipeline smoke`. You can type `forge-pipeline smoke`
    directly in an already-running orchestrator. Attend legitimate project
    test and tool permission prompts as the pipeline proceeds. Expect a bare
    `COMPLETE`, then explicitly ask the orchestrator to push the branch and open
    the smoke pull request on the toy repository. Claude-only sessions assign proposal
    review to Claude Opus and leave queued Codex commit reviews pending.

13. In a separate terminal, run `forge-web --app` and open
    `~/Applications/Forge Gate.app`. The anvil appears in the Dock and Cmd-Tab.
    Choose `smoke1` to see two worker cards in Claude-only mode or four with Codex.

14. Launch SwiftBar, choose a plugin folder, and run the link command printed by
    the installer. If you chose the folder after installing, re-run the installer
    to print the command. Check that Forge's anvil appears in the menu bar.

On a shared Mac, accounts can use the same `/opt/homebrew` executables, including
the Codex cask. Each account has its own HOME, install state, logins and tmux
server.

### Adding Codex later

1. Run `brew install --cask codex`.
2. Run `codex login` with your own ChatGPT account.
3. From the toolkit checkout, run `./install.sh --with-codex`.
4. From the project root, run `forge register .` again.
5. End the previous session when its work is complete and start a new one with
   `forge-start smoke2`. An existing session keeps its original roster.
6. In panes 3 and 4, use `/hooks` to trust the Forge hooks.
7. From pane 0, run `! forge-bridge reset-prove --worker codex-a --record`.

### Fresh-account acceptance

Use a fresh macOS login or a clean Apple Silicon VM and keep a redacted terminal
transcript with `script -q ~/fresh-install.typescript`. Copy no HOME state from
another user. For the Claude-only run, verify `command -v codex` finds nothing
and both `/opt/homebrew/bin/codex` and `~/.codex` are absent. Use a clean VM if
the shared Homebrew prefix has Codex. Record `brew list` and the prefix contents.

Where the test machine has no CLT yet, use a source archive from the repository
if Git is also unavailable. Invoke `./install.sh --check` to check the CLT
diagnostic. After CLT is available, clone and run the check again to inspect the
full prerequisite report. Confirm preflight writes nothing under `~/bin` or
`~/.claude/skills`. Follow the walkthrough above and keep the install mode and
scope lines, the worker assignments, and the bare `COMPLETE` from the build.
Check that no `FORGE_WORKER_HYGIENE_DEGRADED_*` flags are set.

For the fix smoke, seed a fresh problem statement for a multi-file bug, enter
`/forge fix-pipeline <slug>`, and capture the tier decision and fix QA artifact.
The fix workflow stops at the existing operator-controlled verification boundary.
Use the two build runs to prove bare completion.

In Forge Gate, reply to a fixture question from a worker:

```bash
forge ask --slug smoke --stage adhoc --worker claude-sonnet "fixture: reply OK"
```

Check that the reply is delivered, and start another session from the Command
Center with the same two-worker roster. Stop the backend and press Cmd-R to
observe the offline page. Capture screenshots of the app, SwiftBar and trust
prompts. Follow [Adding Codex later](#adding-codex-later) and run another build
with a new slug. Confirm review is on Codex A, commit review runs on Codex, and
the pipeline ends with a bare `COMPLETE`.

Use a disposable second clone to check the optional
[Codex orchestrator rollout](docs/forge-operator-guide.md#local-only-registration).
Record the read-only admission checks and the result of the qualified launch.
In the legacy worker panes, verify neither `CODEX_HOME` nor `CLAUDE_CONFIG_DIR`
is set and no pane prompts for another subscription login.

For the installed audit, put the operator-supplied private-name list outside
every scanned directory, restrict its permissions and remove it after the check.
Run the following from the toolkit checkout, setting `NAMES_FILE` to that
local file:

```bash
./install.sh --print-installed-inventory |
  python3 lib/forge_scrub.py --installed --home "$HOME" --names-file "$NAMES_FILE"
```

Expect no matches or skipped checks and retain the dependency exclusions in the
transcript. If you use `forge-issue-sync` to publish issues, keep the separate
local deny list at `~/.config/forge/private-names.txt`. Enter one private name per
line. Keep the file outside Git. Issue writes require a readable list; dry runs
can report partial coverage.

## Quick Start

### Optional advanced setup: Codex orchestrator

Claude is the default orchestrator in both install modes. The normal
Claude + Codex workflow uses Codex workers. Running the orchestrator itself
in Codex requires a separately qualified and registered physical root. Follow
[local-only registration](docs/forge-operator-guide.md#local-only-registration)
on a disposable clone with Codex installed. Check admission before and after
registration:

```bash
forge orchestrator-rollout --root "$PWD" --provider codex --check
forge-start --here --orchestrator codex --no-attach
```

Run the launch only after the check admits that root. Local qualification
checks packaging, containment, hooks and topology. Native workflow parity
remains unestablished. Follow the guide for the protected orchestrator seat's
separate authentication namespace and the accounts used by legacy workers.

### Launch a Forge Session

```bash
forge-start           # Auto-names: forge-1, forge-2, etc.
forge-start myproject  # Custom session name
forge-start --no-attach  # Build the session but stay detached
```

This creates a tmux session with 5 panes and attaches you to it. Run from
inside tmux, it switches the current client to the new session instead of
nesting an attach. A non-interactive run (output piped or redirected) stays
detached and just prints the attach command, as does `--no-attach` /
`FORGE_START_ATTACH=0`; `FORGE_START_ATTACH=1` forces the attach without a tty. Codex panes are launched through the
explicit contain policy; direct Git/network authority is not part of the worker
contract. Commit and PR publication use the delivery-bound host broker only
after their rollout gates pass, and unsupported stages use the reviewed lane.

```
+---------------------------------------+
| Pane 0        | Claude orchestrator   |
+-------------------+-------------------+
| Pane 1            | Pane 3            |
| Claude Opus       | Codex A or absent |
+-------------------+-------------------+
| Pane 2            | Pane 4            |
| Claude Sonnet     | Codex B or absent |
+-------------------+-------------------+
```

### Use the Skills

In any Claude Code session:

```
# Plan a feature (full adversarial, 4 rounds, Opus)
/adversarial-proposal

# Plan a smaller feature or bug fix (lite, 2 rounds, Sonnet + Opus)
/adversarial-lite

# Create implementation diffs from a plan
/adversarial-implementation .dev/proposals/my-feature/final-plan.md

# Run adversarial QA
/adversarial-qa

# Verify QA findings after fixes
/adversarial-verify .dev/qa/my-feature

# Refresh documentation
/docs-refresh
```

### Forge Bridge Commands

```bash
forge-bridge help           # Show all commands
forge-bridge context        # Show current forge context
forge-bridge review-status  # Show pending/completed code reviews
forge-bridge send codex-b "Do something"  # Send message to a pane
forge-bridge signal review-done "message"  # Signal completion
```

## How the Adversarial Process Works

```
Round 0: Lead sets up the problem, selects strategy pair
Round 1: A and B investigate independently (parallel, isolated)
Round 2: C reads source first (anti-anchoring), then both proposals
Round 3: A and B review C's feedback (still isolated from each other)
Round 4: C reconciles into final deliverable
```

The key principle is **information isolation** -- A and B never see each other's work. This prevents confirmation bias, tunnel vision, and false confidence.

### adversarial-lite vs adversarial-proposal

| | adversarial-lite | adversarial-proposal |
|---|---|---|
| Rounds | 2 | 4 |
| Investigators | Sonnet | Opus |
| Synthesizer | Opus | Opus |
| A/B | Fire-and-forget | Stay alive for feedback |
| Best for | Bug fixes, small features | Complex architecture decisions |
| Cost | ~60-70% less | Full |

## Auto Code Review Pipeline

Every `git commit` triggers this flow:

```
git commit
  -> post-commit hook writes .review file to .dev/reviews/pending/
  -> Claude Code PostToolUse hook fires forge-dispatch-review
  -> forge-dispatch-review routes to Codex B (or Codex A if commit is from Codex B)
  -> Codex B reviews for: bugs, security, error handling, test gaps, breaking changes
  -> Verdict written to .dev/reviews/{hash}.md (PASS / CONCERNS / BLOCKING)
```

Skip review for a specific commit:
```bash
git commit -m "chore: update deps [no-review]"
```

Or skip via environment variable:
```bash
FORGE_SKIP_REVIEW=1 git commit -m "wip: checkpoint"
```

## File Structure

```
forge-toolkit/
├── bin/
│   ├── forge-bridge            # Cross-pane messaging
│   ├── forge-start             # Tmux session launcher
│   └── forge-dispatch-review   # Auto-dispatch commit reviews
├── skills/                     # Claude Code skills (-> ~/.claude/skills/)
│   ├── forge-orchestrator/     # Pipeline orchestration
│   ├── forge-coder/            # Procedural code execution
│   ├── adversarial-proposal/   # Full adversarial planning
│   ├── adversarial-lite/       # Lite adversarial planning
│   ├── adversarial-implementation/ # Implementation from plan
│   ├── adversarial-qa/         # Adversarial QA testing
│   ├── adversarial-verify/     # QA verification
│   ├── docs-refresh/           # Documentation refresh
│   └── proposal-reviewer/      # Independent proposal review (Claude or Codex)
├── codex-skills/               # Codex skills (-> ~/.codex/skills/)
│   ├── adversarial-proposal/   # Same skills, adapted for Codex
│   ├── adversarial-lite/       # (includes openai.yaml agent configs)
│   ├── adversarial-implementation/
│   ├── adversarial-qa/
│   ├── adversarial-verify/
│   ├── docs-refresh/
│   ├── forge-coder/
│   └── proposal-reviewer/
├── desktop/                    # Forge Gate source, icon and app installer
├── web/                        # Command Center backend and frontend
├── swiftbar/                   # Menu-bar plugin
├── hooks/
│   ├── post-commit-review.sh   # Git post-commit hook
│   └── install-hooks.sh        # Hook installer
├── config/
│   ├── claude-hooks.json       # PostToolUse hook config snippet
│   └── forge-project.example.yml  # Per-project config template
├── install.sh                  # Installer (handles both Claude + Codex)
└── README.md
```

## License

MIT
