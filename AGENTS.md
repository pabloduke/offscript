# Off Script

Keep public code and synthetic tests here. Keep production media, scripts, prompts,
voice material, databases, credentials, deployment settings and reports outside the
checkout. Do not put private examples, screenshots, logs or identifiers in commits,
issues, PRs or CI. Review staged text manually and run python3 tools/check_content.py.
Use generated fixtures and isolated Compose projects in tests. Never connect tests
to a live library. Legacy imports are read-only at the source. Imported observations
are historical data and must never enqueue work. Change schemas with a new Flyway
migration. Preserve integer cut IDs and source-scoped queue semantics.
