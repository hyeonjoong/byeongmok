# Changelog

## 0.1.0 (2026-12-30)

- Divides the wall time of a Claude Code session, with its subagents, into parts that add up to the total.
- Lists look-ups that could have run together, repeated slow commands, full test runs after small edits, fixed sleeps, repeated permission questions and large outputs, with estimated seconds and the reasoning.
- Text, JSON and a self-contained timeline page. Summary over many sessions. Secrets are masked, and `--no-text` leaves all text out.
