# pcxa — Claude Code plugin for the PCXA platform

A Claude Code plugin and skill that lets Claude drive the [PCXA](https://www.pcxa.app)
construction-intelligence platform: search and read project files, manage
activities and progress, fill out forms, work with resources and timesheets,
link entities, and chat with the project's AI assistant.

The repo is structured for both Claude Code plugin installation and direct CLI installation:

- `.claude-plugin/plugin.json` — plugin metadata for Claude Code.
- `skills/pcxa/SKILL.md` — skill instructions Claude Code reads.
- `bin/pcxa` — plugin executable wrapper.
- `pcxa.py` — Python CLI that talks to `api.pcxa.app`.

The CLI uses only the Python standard library.

## Install

### 1. Claude Code plugin (recommended for teammates)

Inside Claude Code, add this repo as a marketplace and install the plugin:

```
/plugin marketplace add PCX-Analytics/pcxa-skill
/plugin install pcxa@pcxa-skill
```

That's it — Claude Code clones the repo, registers the skill, and exposes the
`/pcxa` command. To pick up new releases later:

```
/plugin marketplace update pcxa-skill
```

For local development against an unmerged checkout:

```bash
git clone https://github.com/PCX-Analytics/pcxa-skill.git ~/pcxa-skill
claude plugin validate ~/pcxa-skill
claude --plugin-dir ~/pcxa-skill
```

### 2. CLI on PATH

Use [pipx](https://pypa.github.io/pipx/) so the CLI lives in its own venv and
`pcxa` is callable everywhere:

```bash
pipx install git+https://github.com/PCX-Analytics/pcxa-skill.git
pcxa --version
```

After install, `pcxa update` self-upgrades from GitHub. The CLI also prints a
one-line notice to stderr (max once every 24 hours) when a newer release is
out. Disable with `PCXA_NO_UPDATE_CHECK=1` in your environment.

For local development:

```bash
git clone https://github.com/PCX-Analytics/pcxa-skill.git ~/pcxa-skill
pipx install -e ~/pcxa-skill        # edits to ~/pcxa-skill take effect immediately
```

## Updates

The CLI checks `https://api.github.com/repos/PCX-Analytics/pcxa-skill/releases/latest`
once every 24 hours and prints a one-line stderr notice when a newer version
is published. Disable with `PCXA_NO_UPDATE_CHECK=1`. The notice text adapts
to where it's running:

| Install mode | What the notice tells you to do |
|---|---|
| Claude Code plugin | `in Claude Code run /plugin update pcxa@pcxa-skill and restart` |
| pipx | `run pcxa update` (self-upgrades from GitHub) |
| Editable checkout | `run git pull in the pcxa-skill checkout` |

**Plugin auto-update is opt-in per marketplace.** Third-party marketplaces
(this one) ship with auto-update OFF by default — coworkers will keep running
whichever version they first installed until they explicitly update. To pick
up new releases on every session start instead, run `/plugin` in Claude Code
and toggle auto-update ON for the `pcxa-skill` marketplace once. Even with
auto-update on, **Claude Code must be restarted** before the new SKILL.md and
`bin/pcxa` take effect.

Manual one-shot update from inside Claude Code:

```
/plugin marketplace update pcxa-skill
/plugin update pcxa@pcxa-skill
```

Then restart.

## First-run auth

From a terminal (not from Claude), log in once:

```bash
pcxa login
```

This opens `pcxa.app` in your browser. Sign in normally (MFA, SSO supported);
the CLI captures the tokens via a local callback. No password is typed into the
terminal.

Fallback if browser login isn't available:

```bash
pcxa setup -u you@example.com
```

## Per-repo credentials

Credentials resolve **folder-first**. When you run `pcxa` from inside a repo,
the CLI walks up from the current directory looking for a
`.pcxa-credentials.json` file; if it finds one, that file is used for both
reads and writes (including token refresh). Only when no per-repo file is
present does it fall back to the global `~/.pcxa/credentials.json`.

This means a `pcxa login` (or `pcxa setup`) run from a repo writes tokens into
that repo's `.pcxa-credentials.json` by default — so logging in as one account
in one repo can no longer clobber another repo's tokens. The file lives at the
git root (or next to an existing `.pcxa` pin) and is already covered by
`.gitignore`, so secrets never get committed.

```
<repo>/.pcxa-credentials.json   ← per-repo tokens (gitignored), used when present
~/.pcxa/credentials.json        ← global fallback, used when no repo file exists
```

Pass `--global` to `pcxa login` / `pcxa setup` to write to the global file
instead (the old shared behavior). To go back to a shared session for a repo,
delete its `.pcxa-credentials.json` and it will fall through to the global file.

You can still also pin *which account* a repo uses via a committed `.pcxa`
file's `user` field — see [Per-repo project pinning](#per-repo-project-pinning).
The CLI matches `user` against profile usernames in whichever credentials file
is active.

`pcxa whoami` prints the active credentials path (`Creds:`) and the repo pin
(`Repo pin:`) so you can see which session and file are in use.

Pre-0.3 installs that have global credentials at `~/.file_explorer/config.json`
are migrated to `~/.pcxa/credentials.json` automatically on first run; the
legacy file is left in place and can be deleted afterwards.

## Running as an agent identity

An automated runner should not act as a person. PCXA lets the account owner
create an **agent credential**: a key that acts on the owner's behalf, within
the company, projects and permissions chosen for it, and that PCXA records as
the agent rather than the person on every write.

1. **The owner creates the key in the PCXA web app**: Company settings →
   Agents (`https://www.pcxa.app/company/<companyId>/settings/agents`) → New
   agent credential. Choose a name, the permissions, the projects and the
   expiry (the web app offers 90 days by default). The key
   (`pcxa_sk_…`) is shown **once**. Staff and superuser accounts cannot hold
   agent credentials.
2. **Save it in a file only you can read**, without putting it on a command
   line (it would land in shell history):

   ```bash
   install -m 600 /dev/null ~/.pcxa/agent.key
   $EDITOR ~/.pcxa/agent.key      # paste the key, save
   ```

3. **Point the CLI at the file** and check who it acts as:

   ```bash
   export PCXA_AGENT_KEY_FILE=~/.pcxa/agent.key
   pcxa whoami      # "Acting as an agent credential", with its name and id
   ```

   Or give a profile `"auth": "agent"` and `"agent_key_file": "<path>"` in
   the credentials file. The environment variable wins over any profile, and
   either way the profile's own user tokens are dropped, so a failed exchange
   can never fall back to acting as the person. The `url` and the `.pcxa`
   company/project pin still apply; with no company set, the credential's own
   company is used.

The CLI trades the key at `POST /api/accounts/agent-token/` for a 15-minute
access token, caches it in `~/.cache/pcxa/agent-tokens/` (directory 0700,
file 0600, keyed by API URL and key-file path), and trades again when it is
about to expire or a request answers 401. The key is read from its file only
for that exchange and is never printed, logged, cached or passed in argv; the
CLI refuses a key file that group or others can access (`chmod 600` it).

An agent credential reaches only the routes PCXA allows agents. Notably it may
**ask** a question on an activity but never answer one, so `needs-you answer`
and reading a question by id are refused. Revoke a key from the same settings
page; its tokens stop working on their next request.

## Per-repo project pinning

Different repos can target different PCXA projects without colliding. Drop a
`.pcxa` file at the repo root:

```json
{ "company": 4, "project": 10 }
```

Or set it from the CLI:

```bash
pcxa set-project 10 --company 4 --local
```

Confirm with `pcxa whoami` — it shows `(from .pcxa)` when a repo-level config
is active.

## Using it directly

The CLI is useful on its own too. All commands print JSON by default; pass
`-f table` for a human-readable view, and `--dry-run` on writes.

```bash
pcxa whoami
pcxa files search "structural defects" --ext PDF
pcxa activities list --status in_progress -f table
pcxa progress add 123 --percent 50 --notes "Reviewed shop drawings"
pcxa activities update 123 --field "Size=M"            # custom field by label
pcxa api GET baselines/                                # any route, with the CLI's auth
```

Run `pcxa <command> --help` for the full option list.

The CLI covers the web UI almost one to one. Beyond files, activities, forms,
custom objects, resources, timesheets, links, chat and the audit log, it has
`baselines`, `calendars`, `work-log`, `activity-types` / `type-steps` /
`type-fields` (custom-field definitions), `photos`, `drawings`, `threads`
(comments on files, photos, submissions and drawings), `contracts`, `sov`,
`pay-apps`, `change-orders`, `members`, `groups`, `team`,
`permission-templates`, `company`, `programs`, `notifications`, `needs-you`,
`workflows`, `submission-statuses`, `revisions`, `automations`, `exports`,
`file-exports`, `folder-downloads`, `extraction` and `views`. Whatever is left,
`pcxa api METHOD PATH` reaches directly.

`files query` and `files list --content` were retired with pcxa v1.1.24
(PCX-Analytics/pcxa#3850, boolean and exhaustive body search removed); they
exit 2 and point at `files search`.

### Timeouts on slow projects

Every API call uses a 30-second read timeout by default. On large projects
some endpoints legitimately run longer than that — folder creation and bulk
mutations are the usual suspects — and the CLI can't tell "slow" from "dead".
Raise the ceiling with `--timeout` (accepted before or after the subcommand)
or with `PCXA_HTTP_TIMEOUT` for the whole shell:

```bash
pcxa --timeout 300 files sync /path/to/tree --folder 5
pcxa files purge --ids-file ids.txt --timeout 300 --yes
export PCXA_HTTP_TIMEOUT=300
```

`files sync` additionally retries folder create/lookup with backoff, and
adopts an existing folder when a timed-out create turns out to have landed
server-side — so one slow call no longer aborts a multi-hour run.

### Can a script trust `files sync`?

Yes — from 0.8.0 the exit status says whether every file landed:

| Exit | Meaning |
|---|---|
| 0 | every file queued for upload is registered (created or duplicate) |
| 1 | bad input or startup failure (path, target folder, folder resolution) |
| 2 | fatal: authentication expired |
| 3 | partial: some files errored, were unrecognized by the server, or were not attempted |
| 4 | aborted: `--max-failures` budget exhausted |
| 130 | interrupted (Ctrl-C): progress saved; re-run to resume (0.9.0+; was 3) |

**Before 0.8.0 a sync with failed files exited 0.** A script that only checks
for non-zero now sees partial runs as failures, which is the point.

The summary (`--format json`) adds up:
`created + duplicate + error + unrecognized + not_attempted == to_upload`.
`not_attempted` is what an abort or Ctrl-C never reached; re-running the same
command with the same `--manifest` picks those files up. `--max-failures`
counts files the server rejects as well as failed uploads, and once it trips no
further batch is registered.

**What `--trust-manifest` gives up.** Only rows the server confirmed
(`created` / `duplicate`) are written to the manifest, so a file that failed
is retried on the next run with or without the flag. What the flag skips is the
server-side name check: a file recorded in the manifest and later deleted on
the server is never uploaded again, and nothing in the run will tell you.
Drop the flag (or the manifest) when the target folder may have changed.

### Loading a corpus with your own chunks and embeddings

> **If what you have is OCR page text rather than finished chunks, use
> `pcxa files upload-ocr` instead** — see the next section. Sending OCR through
> `upload-chunks` succeeds, and silently discards your bounding boxes.

If you run your own extraction/chunking/embedding pipeline, PCXA can serve your
index instead of deriving its own. Files go up first, then chunks attach to them:

```bash
pcxa files sync ./corpus --folder 42 --manifest .pcxa-sync.json   # 1. the files
pcxa files set-index-mode 101 102 103 --mode none                 # 2. don't re-chunk them
pcxa files upload-chunks ./chunks/ --manifest .pcxa-sync.json \
                                   --state .pcxa-chunks.json      # 3. your chunks + vectors
```

Input is JSON-Lines, one record per file, streamed — corpus-sized inputs are
fine:

```json
{"file_id": 123, "chunks": [{"chunk_index": 0, "content": "...", "embedding": [768 floats]}]}
```

`--manifest` lets records use `"path"` or `"name"` instead of `"file_id"`,
resolved against what `files sync` recorded. `--state` makes re-runs resume.
**`--dry-run` validates the whole corpus without sending anything** — run it
first; it catches wrong embedding dimensions and partially-embedded files, both
of which are expensive to discover later.

Three things worth knowing before a large load:

- **Embeddings must be 768-dim and all-or-nothing per file.** A file with vectors
  on only some chunks is rejected, because the server would silently re-embed the
  whole file at your cost.
- **`--chunks-per-hour` defaults to 60,000, well under the endpoint's limit of 30
  requests/minute.** It is client-side pacing, not a durability constraint: raise
  it, or pass `0` to disable it and upload as fast as the rate limit allows. 429s
  are retried honouring `Retry-After` either way.
- **Requests stay under pcxa's 128 MiB body cap.** Batches are packed by
  serialized bytes as well as count (`--max-bytes`, default 100 MiB); a single
  file over the budget is reported by name and skipped, and a 413 splits the
  batch in half and retries.
- **You need project-admin or company-admin** on the target project. Chunk upload
  replaces a file's entire indexed content, so it takes the same gate as other
  bulk file operations.

Full details, including what the server guarantees afterwards, are in
`skills/pcxa/SKILL.md` under "Bring your own chunks".

### Loading a corpus with your own OCR

If you scanned the documents yourself, send PCXA the **page text** and let it do
the chunking — it preserves your bounding boxes at full precision and the result
stays re-derivable by future chunker improvements:

```bash
pcxa files sync ./corpus --folder 42 --manifest .pcxa-sync.json          # 1. the files
pcxa files upload-ocr ./ocr/ --manifest .pcxa-sync.json --validate-only  # 2. dry run FIRST
pcxa files upload-ocr ./ocr/ --manifest .pcxa-sync.json \
                             --state .pcxa-ocr.json                      # 3. the load
```

Input is JSON-Lines, one record per file, streamed. The `envelope` is one of
exactly two shapes — `pcxa.ocr_layout.v1` (text with 0–1 normalized geometry) or
`pcxa.text.v1` (text alone, fully supported and better than fabricated boxes):

```json
{"file_id": 123, "envelope": {"schema": "pcxa.text.v1",
                              "provenance": {"producer": "mxi-scanner/1.4"},
                              "pages": [{"n": 1, "text": "..."}]}}
```

Four things worth knowing before a large load:

- **`--validate-only` is the first step, not a nicety.** The dry run is
  server-side, so it reports envelope shape errors *and* state refusals a client
  cannot see — parked, already indexed, batch in flight — grouped by
  `error_code`. On a six-figure corpus that is the difference between finding
  8,000 unusable targets before scanning and after. It exits 0 when the run
  completed, because refusals are its output rather than its failure.
- **`202` does not mean searchable.** It means the text is durably stored;
  chunking and embedding run afterwards on a background queue. Read
  `pcxa files info <id>` for the index status — this command's exit is not it.
- **Most refusals are not retryable** (`index_parked`, `already_indexed`,
  `not_found`, …) and are reported and skipped. `index_parked` is a deliberate
  exclusion someone chose, not an error. The two transient ones
  (`ocr_batch_in_flight`, `chunking_in_progress`) are left out of `--state` so a
  re-run retries exactly those.
- **Batching packs by bytes as well as file count.** The 10 MB body cap is a
  `413` raised before the body is parsed, so nothing in the response would name
  the file at fault; `--max-bytes` defaults to 9 MB. Retries need no idempotency
  key — dedup is content-addressed server-side.

Full details are in `skills/pcxa/SKILL.md` under "Bring your own OCR".

## License

MIT — see [LICENSE](./LICENSE).
