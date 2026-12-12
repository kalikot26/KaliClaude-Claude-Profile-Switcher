# KaliClaude — Isolated Claude Desktop Profiles

KaliClaude is a Windows desktop tool for selecting between multiple Claude
Desktop logins. Each saved profile owns a complete Electron user-data root;
switching selects that root and launches the verified Claude Desktop executable
directly with `--user-data-dir` / `CLAUDE_USER_DATA_DIR`. The original
`%APPDATA%\Claude` window is never stopped; saved profiles open as extra
windows. Steady-state switching does not copy, restore, or replay profile
credentials.

## Features

- Profile states: **Active**, **Ready**, **Needs validation**, **Needs re-login**,
  and **Corrupt**.
- **Prepare New Login** creates a unique pending isolated root and opens Claude
  Desktop against that exact root as a second window. The original Claude
  window stays running. Existing profiles are not cleared or rewritten.
- **Save Current Login** names the pending isolated root after sign-in without
  closing Claude.
- **Verify Login** checks the persistent profile identity without making a snapshot.
- Managed launch/stop targets only a verified Claude Desktop installation and
  fails closed on unknown or unclassifiable `claude.exe` processes.
- Manual usage refresh reads only the selected active root's cookie database.
- **Pair CLI** attaches a Claude Code CLI login to a profile, and the **CLI pool**
  keeps several CLI accounts signed in at once with usage-limit failover.
- **Sync History** shares local Claude Code `local_*.json` cards across saved
  accounts, only into each profile's own verified account/org directories.
  A login that belongs to several orgs (for example a Team org and a personal
  org) syncs every org folder, so cards also flow between that profile's orgs.
  Missing cards are added from the winning copy. Embedded `lastActivityAt`
  determines newer copies. An archived copy wins at equal activity, so a card
  only becomes unarchived if the conversation was resumed later. Sync preserves
  conflicting copies for review when any activity is unknown or the top-ranked
  copies still differ; when only the top-ranked copies differ, profiles holding a
  missing, older or unarchived copy still receive one of them. Existing cards in running profiles are skipped.
  Verified card-only backups precede writes; missing files never cause deletion.
  Logins, the default root, cloud chats, groups and agent-mode state stay separate.
  Conversation JSONL files are never read or changed. No sessions are stopped;
  restart affected Claude windows yourself to load added cards, or close a profile
  and sync again to apply its skipped updates. Missing or mismatched account/org
  folders are reported for verification rather than created from log text, and
  any profile left out of a sync is named at the top of the result
  ("1 profile NOT synced: name (reason)").

## Requirements and setup

- Windows 10 or 11
- Claude Desktop installed through a supported Squirrel or Microsoft Store package
- Python 3 when running from source

Install the source/build dependencies in a clean Python environment:

```powershell
python -m pip install cryptography pyinstaller
```

Run from source:

```powershell
python gui\app.py
```

Build the standalone executable:

```powershell
.\build.bat
```

The build produces `dist\KaliClaude.exe`. Do not run an unreviewed build against
important profile data.

## Usage

1. Start KaliClaude and allow its offline profile audit to finish. If the audit
   fails, profile/process actions stay disabled.
2. Choose **Prepare New Login**. Claude opens with a fresh isolated root.
3. Sign in in the new window, then choose **Save Current Login** and name it.
4. Select another healthy profile and choose **Switch to this Profile**. That
   opens or focuses its isolated window; the default root is never used.
5. Use **Verify Login** when a profile shows **Needs validation**.
6. A **Needs re-login** profile has preserved recovery material but no exact
   verified login that can be selected safely; prepare and save a fresh login.

## Claude Code CLI

The Claude Code CLI is a separate auth plane from Claude Desktop: it keeps a
plaintext `%USERPROFILE%\.claude\.credentials.json`. KaliClaude manages it two
ways, and a CLI failure never rolls back a Desktop switch.

### Pair a CLI login to a profile

**Pair CLI** attaches the current Claude Code login to the selected profile, so
switching that profile also installs its stored CLI credentials. If no login is
present, a terminal opens for you to sign in — KaliClaude never automates login.
**Unpair CLI** detaches it again. Nothing is deleted: an outgoing login is parked
under `cli-data\_unclaimed-*` and stays recoverable.

### CLI pool — several accounts signed in at once

**CLI Pool…** keeps multiple CLI accounts logged in side by side, each in its own
`CLAUDE_CONFIG_DIR` under `cli-data\pool\<name>`, and runs them in a chosen order
with automatic failover when one hits a usage limit.

1. **Add Account** — name it, then complete the login in the terminal that opens.
   If no login prompt appears, type `/login`. Closing the terminal cancels.
   Names allow letters, numbers, `-` and `_`, and may not start with `_`.
2. **Move Up** / **Move Down** — set failover priority; position 1 is tried first.
3. **Remove** — parks the account under `pool\_retired-*`, never deletes it.
4. **Install Launcher** — writes `claude-pool.ps1` and `claude-pool.cmd` into
   `%USERPROFILE%\.local\bin`.

Add that folder to `PATH` yourself — KaliClaude never modifies `PATH` — then run
the CLI through the pool:

```powershell
claude-pool.cmd -p "summarize this repo" 2> pool.err
```

All arguments pass straight through to `claude`. The launcher tries each account
in order and reports on **stderr** which one served the request. Routing is never
visible in the exit code, which is the child CLI's own. It is self-contained
PowerShell and needs neither Python nor a running KaliClaude.

Failover is deliberately conservative: it triggers only when a run did **not**
complete and the tail of its output matches the usage-limit pattern. A long,
successful answer that merely discusses rate limiting or HTTP 429 is returned as
the answer rather than burning the rest of the pool on the same prompt.

Use the pool for non-interactive runs such as `-p`; the launcher closes stdin and
buffers output so it can inspect it, so an interactive session cannot work through
it. To work interactively in one pool account, set `CLAUDE_CONFIG_DIR` to that
account's directory in a child process and run `claude` directly.

Give every slot a **different** Anthropic account. Two slots on one account are
not redundancy — failover from a limited slot lands on the same exhausted quota —
so the dialog flags a duplicated slot, and flags one holding your live default
login.

Agents driving the pool should read [AGENT-SETUP.md](AGENT-SETUP.md), which covers
the orchestration pattern, what not to delegate, and how to pin one account.

`ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, and `CLAUDE_CODE_OAUTH_TOKEN` are
read by the CLI ahead of the credentials file. KaliClaude warns when one is set,
because a switch may then not change the billed account.

## Migration and recovery

On first schema-3 launch, KaliClaude creates one bounded operational backup of
schema-2 metadata/profile storage. Exact, offline-verified recovery matches are
promoted to isolated roots and marked **Needs validation** until a managed launch
is verified. Incomplete or ambiguous recoveries become **Needs re-login** rather
than being guessed. Existing legacy session backups are preserved. Interrupted
promotions are restart-safe: a valid already-promoted root is reused instead of
quarantined or replaced.

Data lives under `%USERPROFILE%\.kalikot-claude-switcher\`:

- `desktop-data\<profile>` — isolated Claude Desktop roots
- `backups\` — bounded operational backups and retained `cc-sync-*` card backups
- `profiles\` — retained legacy schema-2 material used only for migration
- `meta.json` — schema-3 profile selection and validation metadata

`meta.json` is the single source for the last selected profile (`desktop_active`)
and is written only after a managed isolated launch is verified. A separate
SQLite database is intentionally not used for this one-row state; it would
duplicate the catalog and introduce another recovery/concurrency boundary.

## Privacy and safety boundary

KaliClaude stores profile data locally and does not log credentials. Its usage
refresh sends only the currently selected active root's live Claude session cookie
to `claude.ai`; it never enumerates or falls back to inactive profile cookies.
Claude Desktop itself may use the selected root's session when KaliClaude launches
it. The local single-instance socket binds only to `127.0.0.1`.

## Tests

```powershell
python -m unittest discover -s tests -v
python -m compileall -q gui tests
```

The suite covers isolated roots and direct launch verification, fail-closed process
handling, lossless migration (including real SQLite WAL/SHM fixtures), AST-enforced
offline cookie recovery, active-root-only usage, Tk worker marshalling, and safe
cross-root history sync.

Packaged-launcher note: Squirrel discovery checks `%LOCALAPPDATA%`, the derived
`%USERPROFILE%\AppData\Local` path, and `Path.home()`; it is case-insensitive and
requires only an existing `app-*\claude.exe`. Squirrel is preferred before the
Store executable, so a locked Store install cannot mask the usable Squirrel
install. The launch boundary re-probes Squirrel before accepting any Store
specification, blocking stale Store-first callers as well. Rebuild only after
closing KaliClaude itself; the running GUI locks `dist\KaliClaude.exe` on
Windows.

Store-launch compatibility proof (2026-09-01): the fresh Microsoft Store build
accepted `--user-data-dir=<isolated-root>` but split `--user-data-dir <root>`
left its child processes on `%APPDATA%\Claude`. Launch now uses the equals form.
The live source launch created the pending isolated root, produced its own
`logs\main.log`, and all nine verified Claude processes reported that isolated
root; the login page opened without credentials. The packaged GUI was rebuilt
after this fix.

Claude Code CLI support ships as a partner to the Desktop switch: per-profile
pairing and the CLI pool, both described above. History sync shares only local
Claude Code cards; it does not copy agent-mode state or CLI credentials.
