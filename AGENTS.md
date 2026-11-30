# Repository conventions

- Use the ASCII hyphen (`-`) in UI text, documentation, comments and Git messages instead of the em dash (Unicode U+2014).
- Keep the project generic. Never commit real contact data, phone credentials, personal IP addresses or private deployment settings.
- Keep directory adapters read-only and preserve the existing cache across upgrades.
- Run the unit tests and Docker integration checks before release or deployment.
