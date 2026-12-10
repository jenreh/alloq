# AGENTS.md

## 1) Golden Rules

Never guess, read the documentation if unsure.

1. **Memory → Code → Memory.** Search Memory first; minimal diff; write learnings back.
2. **Tests are truth.** Failures → fix code first. Change tests only if clearly wrong spec.
3. **Minimal diff.** Add tests before code. Keep simple.
4. **Consistency > cleverness.** Follow SOPs and stack idioms.
5. **Memory multiplies.** Persist decisions, patterns, error signatures, proven fixes.
6. **Files ≤ 1000 lines.** Exceed → refactor.
7. No extensive docs/summaries/comments unless requested.
8. No `--autogenerate` for Alembic migrations; write manually.
9. No `cat` to create files; use tools.
10. Log default: `logger.debug`. Important events: `logger.info`. Issues only: `logger.warning/error`. **No `print`.**
11. **Load `alloq-implementation` before any implementation task** (feature, fix, refactor, migration, tests); it maps Alloq's layers, guards and test recipes.

> Prefer *local* changes over cross-module refactors.

---

## 2) Tooling Decision Matrix

| Situation | Primary | Secondary | Store to Memory |
| --- | --- | --- | --- |
| API/pattern uncertainty | **Context7** | — | Canonical snippet + link; edge cases |
| Ecosystem bug/issue | **DuckDuckGo** | Context7 | Minimal repro; versions; workaround |
| Repeated test failure | **Memory (search)** | Context7 | Error signature → fix; root cause |
| New feature scaffold | **Context7** | — | How‑to snippet; checklist |
| House style/tooling | **This file** | Context7 | Checklist results |

Prefer official docs; widen via web search for cross-version issues.

---

## 3) SOP — Development Workflow

**Task Runner:** `task` (via `Taskfile.dist.yml`), not `make`.

### Prepare

1. Memory first — search prior solutions.
2. `task sync` (uv, Python 3.14).
3. `task test` — snapshot current failures.

### Triage Failures

- Read first failing assertion; map to spec.
- Tests match spec → fix code. Diverge → document; adjust spec/tests (after approval).
- Add/adjust unit tests to codify expected behavior.

### Implement (Minimal Diff)

- Tests-first for new behavior. Approved stacks only. Apply design patterns (python-clean-code skill).
- **No `print`.** Use `logging` module.
- **No f-strings in logger calls:**

  ```python
  import logging

  log = logging.getLogger(__name__)
  log.info("Loaded items: %d", count)  # ✅
  # log.info(f"Loaded items: {count}") # ❌
  ```

- After every code change, run `task lint` — not just at PR time.

### Quality Gates

- `task lint`, `task format`, `task typecheck`.
- `task test` — coverage ≥ **80%** non-Reflex classes & Reflex states.

### Learn → write to **Memory**

### Dependencies

- add dependencies always be using `uv add <library name>`

---

## 4) Security & Config

- No credentials in code/history; `.env` local, Key Vault prod.
- Non-secret YAML; env `__` override pattern.
- Parameterized logs; no sensitive values.
- `SecretStr` → `.get_secret_value()`.
- Update vulnerable deps; document CVE-driven updates in commits & Memory.

---

## 5) Task Checklist / Definition of Done

- [ ] Tests added/updated; all green
- [ ] Coverage ≥ 80%
- [ ] `task format && task lint && task typecheck` pass
- [ ] No file > 1000 lines
- [ ] Clean architecture, no code smells, used python-clean-code principles
- [ ] Migrations reviewed & documented
- [ ] Documentation & README.md updated
- [ ] Memory updated (decisions, patterns, error→fix, learnings)
