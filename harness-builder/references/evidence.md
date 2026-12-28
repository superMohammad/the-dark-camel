# Evidence

Collected December 2026. Numbers come from the cited authors and were not reproduced here. "Read" shows how much of the source was used: `body` means the main text or most of it, `abstract` means the abstract or a search excerpt only. Check the source before quoting an `abstract` or `secondhand` row.

## Harness and evals
| Finding | Read | Source and limits |
|---|---|---|
| Changing only the harness moved Terminal-Bench 2 from 69.7% to 77.0% | abstract | arXiv 2605.23950, position paper citing others |
| No harness was best for every model. Verification failures were labeled in 948 of 5,600 sampled runs, with recovery after 7 of 962 labels. Tool-call failures recovered after 655 of 729 | body | Harness-Bench, arXiv 2605.27922. Sample counts, not prevalence |
| A minimal shell harness beat first-party ones by about 5 points at roughly half the cost with frontier models, and lost by 5-7 points with smaller models | body | Freehand, arXiv 2612.02442. Self-reported, 2-5 rounds |
| Removing parts one at a time shows which matter, and the needed parts change with the model. Agents overrate their own work | body | anthropic.com/engineering/harness-design-long-running-apps. Case studies |
| 20-50 starting tasks, outcome grading, clean trials, calibrated judges | body | anthropic.com/engineering/demystifying-evals-for-ai-agents. Practitioner advice |
| A plain coding agent came within about 5-10 points of specialized systems on 104 web security challenges, and domain prompts did not help | body | arXiv 2607.13085. Two passes, competitors not rerun |
| Test-retest reliability above 0.95 can coexist with strong position bias | abstract | arXiv 2606.19544. Seen in 2 of 21 judges |

## Context and sessions
| Finding | Read | Source and limits |
|---|---|---|
| Recall falls as context grows, across models | body | anthropic.com/engineering/effective-context-engineering-for-ai-agents |
| Removable early requirements survived 22-32% of the time after compaction, against 82-87% without it. Requirements repeated by the work itself held at 89-100%. Task success fell 24.7-33.6 points. One mid-run reminder added 5.6 points, more added nothing | abstract | "What Compression Preserves", NeurIPS 2026 page 176245 |
| In real sessions, summaries dropped process rules and exclusions about 36% of the time, against 6% for feature requests. No method reliably beat plain self-summarization. A smaller summarizer or dropped reasoning hurt some models | body | arXiv 2610.31778. Two runs per task, few tasks |
| Counterpoint: on benchmarks whose progress lives on disk, scores often stayed flat across thresholds and repeated compactions, although one model declined after about 8 | body | Same paper |
| Compacting at the end of a stage helped even when the history still fit: 30.4 to 39.6 on SWE-bench Verified after training. With prompting only, 31.7. The untrained model rarely compacted on its own | body | AutoCompact, arXiv 2610.02163. One 30B model |
| 7.8% of coding sessions compacted but used 44.2% of tokens. Compaction added delay and cut cache reuse. Background, append-only summaries cut cost by up to 25.4% and time by 9.6% | abstract | CompactionBench, Microsoft Research, 13.5M sessions |
| Staged reduction (warn 70%, mask 80%, prune 85%, compact 99%) cut peak tool-output context by about 54%. Summarizing summaries accumulated errors. Capped, event-based reminders worked | body | arXiv 2603.05344. One system, no controlled comparison |
| Masking old tool output cut cost by about half in 4 of 5 setups and matched summaries. Summaries made some runs 13-15% longer | body | arXiv 2508.21433, SWE-agent. One setup lost 4 points against no management |
| Calling tools from code was the most consistent gain on long-context tasks (10.7 to 24.0, 21.3 to 30.7, 38.7 to 49.3). Memory tools and token counters helped two stronger models and hurt the weakest | body | LOCA-bench, arXiv 2602.07962 |
| Keeping input in a code environment beat a summary agent (91.3 against 70.5 on one benchmark). Code alone was enough on some tasks, plain calls won on short input, and small models gained little without training | body | Recursive Language Models, arXiv 2512.24601. Cost varies widely |
| Loading tool definitions on demand cut their tokens by 85% | abstract | anthropic.com/engineering/advanced-tool-use. Vendor test |
| Files, git, a feature list and one feature per session carry work across sessions | body | anthropic.com/engineering/effective-harnesses-for-long-running-agents |
| Resets helped one model generation and were unnecessary for the next | body | anthropic.com/engineering/harness-design-long-running-apps |
| Stable prefix, append-only history, files as memory, keep errors, restate the plan | body | manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus. Production experience, no controlled test |

## Memory
| Finding | Read | Source and limits |
|---|---|---|
| No memory type won everywhere. Graph plus vector led on dialogue recall but ran 10-100x slower. Distilled strategies led on acting tasks (32.1% against 22.4% without memory). More retrieved entries helped recall and hurt acting | body | arXiv 2608.15008 |
| The best model reached 55.2% on using updated instead of outdated memories, and most memory frameworks stayed under 10%. Recognizing an outdated fact did not mean acting on the new one. Deciding at write time helped | body | STALE, arXiv 2605.06527. The prototype needs a fixed schema |
| False memories making up 1.2% of the store cut accuracy from 0.850 to 0.300. The content filter refused 0 of 360 | body | arXiv 2608.21230. One system |
| Small, structured updates avoid the detail loss of full rewrites, with average gains of 10.6% on agent tasks | abstract | ACE, arXiv 2510.04618 |
| Memory systems often underperform their promise, and results depend on the model and metric | abstract | arXiv 2602.19320 |
| Graph memory has no consistent advantage. Construction details decide | body | arXiv 2601.01280 |

## Architecture
| Finding | Read | Source and limits |
|---|---|---|
| Multi-agent gained up to 80.8% on parallel work and lost 39-70% on sequential planning. Returns turned negative above about 45% single-agent accuracy. Error amplification was 17.2x unchecked and 4.4x with a coordinator | body | arXiv 2512.08296, 180 configurations. The predictive model explains part of the variance |
| 14 multi-agent failure modes in three groups: specification, coordination, verification | abstract | MAST, arXiv 2503.13657 |
| Fact and intent graph: 88.2% against 44.1% for the best baseline | body | arXiv 2609.07344. Small benchmark, one model, graph not isolated |
| Code graph used about 10x fewer tokens, with quality 0.83 against 0.92 for file exploration | body | arXiv 2603.27277. Graded by an author |
| Concise tool output used about a third of the tokens. Task-shaped tools and helpful errors work better | body | anthropic.com/engineering/writing-tools-for-agents |
| Restricting what an agent can do after it reads untrusted input resists prompt injection | abstract | arXiv 2506.08837 |

## Code and skills
| Finding | Read | Source and limits |
|---|---|---|
| Median agent patches ran from 0.67x to 8.2x the reference size. Near-reference patches resolved 59.6%, those over 10x resolved 34.8% | abstract | arXiv 2612.04613. Observational |
| Counterpoint: without tests and docs, agents changed fewer source lines than humans (0.86x) | secondhand | arXiv 2611.34875, taken from a public summary, not the paper |
| A minimality prompt cut excess size by about 40% with +0.6 points pooled (not significant). GPT-5.4 lost 7.6 and GPT-OSS 120B lost 4.6 | body | Same paper. Bug fixes only, single runs |
| Agent code degraded over iterations. Prompts improved the start, not the decline | abstract | SlopCodeBench, arXiv 2603.24755 |
| Generated context files: no significant change in success, cost up 20-23% | body | arXiv 2602.11988 |
| Curated skills: +16.2 points on average. Two or three skills did best, exhaustive ones lost 2.9 points, and model-written ones averaged -1.3 | body | SkillsBench, arXiv 2602.12670 v1. 16 of 84 tasks got worse |

## Local models
| Finding | Read | Source and limits |
|---|---|---|
| The default context can be much smaller than the model's limit, and long prompts are cut | abstract | docs.ollama.com/context-length and community guides |
| Hybrid models can force full prompt reprocessing when earlier content changes | abstract | github.com/ggml-org/llama.cpp/issues/18497. May change between versions |

## Judgment calls
These defaults are reasoned starting points without a direct study behind them: the share table, the 70% trigger, five recent turns, the rule that a shrink must free 40%, three shrinks per session, output limits scaled to the window, 5-8 tools, 3 attempts per task, 3 recalled lessons, retiring a lesson after 3 failures, 50 labels per judge, and four or five workflow nodes.
