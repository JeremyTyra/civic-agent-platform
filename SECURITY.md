# Security

This is a **demonstration project** with fictional data. It is not a government system, has no certification or accreditation of any kind, and must not be used to process real personal information.

## Reporting an issue

Open a GitHub issue (no secrets or real personal data, please) or contact the maintainer through the profile at https://github.com/JeremyTyra.

## Secrets

- No credentials are stored in this repository. `.env` is git-ignored; `.env.example` lists the optional variables.
- The ElevenLabs API key is used server-side only. The browser receives a short-lived signed URL.
- The live tool webhook is disabled unless `LIVE_TOOL_SECRET` is set and compares the header with a constant-time check.

See the "Security model" and "What a real government deployment would need" sections of the README for the threat model and known gaps.
