<!-- SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com> -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Agent Instructions

Supreme rule: Keep all descriptions/comments/statements/requirements/commitmessage/.. compact unless explicitly requested.

## Scope
- This is a solo learning OS for QEMU AArch64, not a production system.
- Use English for repository code, comments, requirements, docs, tests, diagnostics, and commit messages. 
- Baseline: C23, freestanding, minimal AArch64 assembly. 

## Change Workflow
1. Read relevant entries in [docs/requirsements.toml](docs/requirements.toml) and nearby code/tests. 
2. Before implementation, add or update measurable requirements and acceptance criteria.
3. Make a small coherent change, add linked regression tests, and update affected documentation in the same task. 
4. Run the focused test first, then `.venv/bin/python tools/check.py` before declaring completion. Missing tools, skips, and unexecuted checks are blockers. Review assertions against acceptance criteria.
5. Report requirement IDs and a short explanation of the relevant OS concept or design tradeoff. 

See [docs/development.md](docs/development.md) for schema and test conventions. Reuse an existing requirement for a bug fix to unchanged behavior. Keep IDs stable; retain retired entries and never reuse their IDs. Do not maintain a second matrix.

## Linux Reference
- The Linux at `~/linux` and its Git history are the primary design reference. Consult them before any design. Prefer a smaller and clearer revision that already contains the algorithm.
- Port rather than reinvent.
- Simplify to learning scale: single CPU,  no NUMA, zones.
- Match Linux symbol names when responsibilities match; see [Naming](docs/development.md#naming).
- Check the upstream `SPDX-License-Identifier` before copying. `GPL-2.0-or-later` may be relicensed to `GPL-3.0-or-later`; `GPL-2.0-only` keeps its original notices. Record the upstream path and exact commit or tag in [docs/third-party.md](docs/third-party.md).

## Environment
- Python: use `.venv` for environments and dependencies; prefer the standard library.
- Do not install system tools or other language environments. Identify missing prerequisites and give the user installation instructions appropriate to their OS.

## Git
- Commit, branch, and push only when explicitly requested. 
- Use linux-style commit message with `git commit -s`.
- No `co-authored-by` or `assisted-by`. 
