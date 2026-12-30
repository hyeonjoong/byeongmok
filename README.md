# byeongmok

A profiler for Claude Code sessions: where did the time go, and what could have been faster?

A session that felt slow may have been waiting for tests, for a subagent, or for you. In a 2026 study of 12,000 agent sessions, active time was dominated by running tools, and tools were rarely run in parallel ([arXiv 2612.11778](https://arxiv.org/abs/2612.11778)). byeongmok (Korean for a bottleneck) reads the transcript that Claude Code already keeps, gives every millisecond to exactly one cause, and lists what to change with an estimate in seconds.

[한국어 안내](https://github.com/hyeonjoong/byeongmok/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/byeongmok/blob/main/docs/planning.ko.md)

```
$ byeongmok examples/example.jsonl
Where the time went
                                                        of all  without idle
  idle                                     20 min 00 s   77.0%
  tool: tests                               2 min 40 s   10.3%         44.7%
  tool: sleep                               1 min 04 s    4.1%         17.9%
  model: writing text and calls                   40 s    2.6%         11.2%
  waiting for subagents                           30 s    1.9%          8.4%
  person: reply or answer                         30 s    1.9%          8.4%
  person: permission                              20 s    1.3%          5.6%
  model: thinking                                  7 s    0.4%          2.0%
  tool: other shell commands                       3 s    0.2%          0.8%
  API errors and retry waits                       3 s    0.2%          0.8%
  tool: reading and searching files                1 s    0.1%          0.3%
  tool: editing files                              0 s    0.0%          0.0%
  total                                    25 min 58 s  100.0%        100.0%

Subagents (they run beside the main agent, so this is not added to the total)
  subagent 1: Check the invoices: 32.0 s (tests 20.0 s, writing text and calls 11.0 s, reading and searching files 1.0 s)

What to fix
  1. a slow command repeated 1 time with the same result (about 40.0 s)
     Why: 1 time the command gave the same output as the run before it, with no file edit between the two. Only these repeats are counted. A change made by another shell command would not be noticed here.
     Fix: Keep the output, in a file if it is long, and read it again from there.
     e.g. pytest
  ...
Main agent, all estimates together: about 1 min 19 s of 25 min 58 s.
```

This is the invented session in `examples/`, cut in the middle.

## Start

```bash
pip install git+https://github.com/hyeonjoong/byeongmok
```

In a project folder, the newest session of that project:

```bash
byeongmok
```

| command | gives |
|---|---|
| `byeongmok SESSION.jsonl` | one session |
| `byeongmok SESSION.jsonl --html page.html` | also a timeline page |
| `byeongmok ~/.claude/projects/YOUR-PROJECT` | a summary of the 20 newest sessions there (`--last N`, 0 for all) |
| `--json` | all numbers, every call and every slice of time |
| `--no-text` | no commands, paths, names or session ids in the output |
| `--idle-after MIN` | a pause before your next message longer than this is idle, not waiting (default 5) |

The page is one file that loads nothing from the network. It has a lane for the main agent, its tools, the person and each subagent. Point at a block, tap it, or use the arrow keys. Long idle stretches are drawn shorter and hatched.

## How time is divided

Work overlaps. Two commands run side by side, or a tool starts while the model still writes the next call. Adding up durations then gives more than the session took. byeongmok charges each moment once:

1. to the model, a compaction or a failed API request, if one is going on
2. otherwise to the running tool or the question to you. Of several, the one that ends last, because the agent waited for that one
3. otherwise to a call that was written but had not started
4. otherwise to what the pause between two turns was for: a subagent, a background command, you, or nothing

What no record explains is shown as "unclear" and not spread over the other parts. The parts add up to the total, and the rounded numbers on the screen do too.

## What it looks for

| finding | counted as saved |
|---|---|
| look-ups one after another, where each target was already named before the first one | all but the longest look-up, and a fast model turn for each message not needed |
| the same slow command with the same output and no file edit between | the repeats |
| the full test suite after edits to one or two files, three times or more | half of the runs between the first and the last. The half is an assumption |
| waiting with a fixed `sleep` | half of the last sleep of each wait. The half is an assumption |
| repeated permission questions for the same kind of command | the waits after the first, at most 5 minutes each |
| outputs of 40,000 characters or more | no time, because the transcript does not show it |

Estimates use only time that was charged to those calls, so a command that ran beside a longer one saves nothing. No moment is counted for two findings. Findings in subagents are listed but not added to the sum.

## What a transcript cannot tell

- A record has one time, when it was written. A tool call is stamped when the model finished writing it and a result when it came back. Waiting for permission is inside that stretch. Some versions of Claude Code also record when the call started, and some tools report their own duration. Without either, an approved command is shown as "permission and run, cannot be separated".
- An edit that took 3 seconds or more with no record of the reason is counted as waiting for permission. That is a guess, a hook could be the reason too, and the output says so.
- Model time runs from the last input to the finished block. Waiting for the first token and hidden thinking cannot be told apart from writing.
- A computer that slept looks like a long step. Model steps, and tool runs without a measured start or duration, count as unclear after 15 minutes. Waiting for a subagent or a background command has no such limit.
- A call without a result, as after a crash, ends when the model goes on or your next message arrives. If more than 15 minutes passed without any record, it ends at the last record, and the silence is a pause.
- A clock that was set back during a session. The records are sorted by time, a note says that this happened, and the parts around it may be wrong.
- Whether you were reading the answer or away. That is what the 5 minute limit is for, and it is a guess.
- The file format is not documented and changes. These rules come from looking at files of late 2026.

## Tested

- 406 tests. One session was worked out by hand and all of its parts and estimates are compared. The dividing rule is compared with a plain version that goes millisecond by millisecond, on 150 random cases, and 150 random sessions with nonsense in them must still add up.
- Seven short real sessions with Claude Haiku: the total was within 0.1 s of the duration that Claude Code itself reported, and model time within 0.15 s of its API time.
- A small check of the estimates: three sessions with a repeated command and three reads in a row, and three without them. The estimate for the two was 9.5 s on average, the real difference 10.1 s. The task was made for this, so it says little about ordinary work. The estimates for tests, sleep and permission were not checked this way.
- The page was looked at in Chrome, light, dark and 390 pixels wide, and its keyboard control was run there.

## Limits

- Claude Code only. Subagents are read from their own files. Older versions wrote them into the main file, and those are left out with a note.
- "Independent" is judged by whether a path or address had been mentioned before. The model may still have had a reason to wait.
- Changes made by shell commands, by subagents or outside the session are not seen when a command is called a repeat.
- When a session was copied into a new file, for example by a fork, a summary counts the copied part once, in the file that was changed least recently. The pause between the copy and the first new message is not counted there. A single session is always shown whole.
- `--html` replaces an older page of byeongmok, but no other file.
- Known kinds of secrets are masked by pattern, which can miss some. Use `--no-text` before you share anything.

Similar tools: [claudon](https://github.com/infenia/claudon) (a dashboard of time, cost and findings over all sessions) and [quickai](https://github.com/AlexGladkov/quickai) (tokens, money and time per task) are broader. [cctrace](https://github.com/androidZzT/cctrace) and [tarsa](https://github.com/elcronos/tarsa) show sessions while they run.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n 3
```

`python tests/make.py` writes the example again. No dependencies. MIT license.
