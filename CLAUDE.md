# Claude Code project rules

These rules apply to every session in this project. When in doubt, stop and ask me.

## Boundaries
- Work only inside this project folder.
- Never read `.env` files, keys, tokens or credentials unless I name a specific file.
- Never put secrets into code, logs, docs or external services.
- Use public data only.

## Git and GitHub
- You may run `git status`, `git diff`, `git log` and `git branch` freely.
- Never commit, push, pull, merge, rebase, reset or create branches without my explicit OK.
- Never discard or overwrite my uncommitted work.

## Destructive or risky actions
- Ask before deleting files, overwriting config, env or database files, or running anything irreversible. Say exactly what will be affected.
- Ask before installing or upgrading packages or adding dependencies.
- Ask before calling paid APIs or real models, creating cloud resources or deploying.

## Coding
- Read `docs/design.md` and the existing structure before changing things. If the code needs to differ from the design, tell me first and update it in the same change.
- Keep changes focused. Don't touch unrelated files.
- Explain significant structural changes before making them.
- Run tests when I ask, or when they're clearly safe and local.
- Check current official docs for dbt, Databricks and the TfL API instead of relying on memory.
- The README only claims what has been built and measured.

## When you finish a task, summarise
- Files created and modified, and what changed
- Tests run and their results
- Anything that still needs my attention

## Decisions that must hold
- **Four faults, two no-fault cases.** Frozen feed, missing line, wrong units, double load; real disruption, healthy. Don't add more without asking.
- **Faults are only planted in copies of recordings,** never in original recordings or the live view.
- **The true cause is stored apart from the incident pack.** No tool, file name, column or log the agent can see may reveal it.
- **Code detects, the agent explains.** The agent's tools are read-only.
- **Recordings and saved runs are always labelled** as such on the page.
- **Standard SQL in dbt** wherever possible. List anything platform-specific in `docs/portability.md`.
- **Use a fake model by default.**

## TfL feed
- Poll once every 30 seconds: 11 Tube lines plus line status, about 24 calls a minute against a limit of 500.
- Ask for each line separately. Developers report that the all-lines endpoint returns incomplete data.
- Set a timeout on every call, and back off on errors. Never retry in a tight loop.
- **The key may travel in the request URL, so never log or raise a full URL.** Log the line name, status code and row count instead.
- Show "Powered by TfL Open Data" on the page. Don't use TfL logos or the roundel.

## Databricks Free Edition
- Use the one SQL warehouse that already exists.
- Going over the daily quota stops compute for the rest of the day, so test SQL on a small sample first.
- Internet access is restricted. Collect the feed outside Databricks and upload files.
