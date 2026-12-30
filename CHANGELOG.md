# Changelog

## 0.1.1 (2026-12-30)

- A summary counted the copied part of a forked session twice. Each record is now counted once.
- Everything after a here-document in a command was ignored, and so was a `sleep` on a line of its own. A test run or a wait there was shown as "other shell commands" and missing from the findings.
- `cargo test -p NAME` was taken for the full suite, and commands such as `makeinfo` for a build.
- Without a path, no session was found when the folder name had an emoji, letters stored in decomposed form, or was very long.
- Long runs of look-ups took time that grew with the square of their number. 3,000 of them now take about 1 s instead of 9 s.
- `byeongmok ... | head` ended with a traceback. The file of a subagent gave a misleading message.

## 0.1.0 (2026-12-30)

- Divides the wall time of a Claude Code session, with its subagents, into parts that add up to the total.
- Lists look-ups that could have run together, repeated slow commands, full test runs after small edits, fixed sleeps, repeated permission questions and large outputs, with estimated seconds and the reasoning.
- Text, JSON and a self-contained timeline page. Summary over many sessions. Secrets are masked, and `--no-text` leaves all text out.
