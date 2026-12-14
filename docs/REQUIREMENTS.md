# Requirements (summary)

**Decisions confirmed by the owner:**
- Users: own consultancy, a team, and a product sold to businesses.
- Stack: chosen by the assistant (see README).
- AI: no API keys. Offline provider by default; optional local model via Ollama.
- Scope: a complete solution, including the client share view.
- Goal: a production-grade system and a portfolio project.
- Run mode: a desktop app on the owner's computer, not a browser tab.
- No sign-in in this version (single user, local).

**Pipeline:** intake → ingestion (with OCR) → analysis → research → problem detection → gap analysis → solution
design → scope and estimation → proposal → human review and approval → share or export.

**Before any multi-user or networked deployment:** add authentication, TLS, secret management, a data-retention
policy, a legal review of proposal disclaimers, and calibration of the rate card and complexity bands from real
projects.
