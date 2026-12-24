# Why Brain missed tasks in the last test

All 413 tasks of [the last test](../number1/RESULTS-NUMBER1.md), raw runs read one by one. Brain missed 99. On 43 of them every tool failed. **56 were passed by at least one other tool, 38 of these by plain files.** One cause for each task, the first thing that went wrong:

| Cause | Tasks | Passed by plain files | What the runs show |
| --- | ---: | ---: | --- |
| The answer needs every mention, Brain returned the best 40 | 15 | 12 | 10 sums and weekly totals (coffee, food, steps), 5 lists of open tasks or coming events. Purchases were missing: 40 of 42 coffees found, or 24 of 44. Up to ten searches in a run did not find the rest. For "upcoming events" the agent asked for notes written from today on, and got none. |
| The evidence was there and the agent chose otherwise | 14 | 8 | 10 "which reply suits me" choices with thin evidence, 4 work-note questions where the last state or the right one of several dates was read differently |
| The date asked for was made up by the test | 8 | 8 | Fault of the last test, see there |
| One remark in a long passage was not returned | 6 | 6 | "soft piano music playing", "satay at a hawker stall", stretches in the evening: a half sentence in a 1,600 character draft |
| The newest taste was not returned or not used | 5 | 3 | "Suggest me a movie": later messages had turned a like into a dislike |
| Replaced values were told along with the current ones | 5 | 0 | "Removed on June 10: …" in meeting notes that should hold the final state |
| Days counted without the first day | 3 | 1 | September 11 to 19: 8 instead of 9 |

Tokens, the larger part of the gap to a better score: Brain's seven tools put 3,300 tokens in front of every model turn, against 1,350 without tools, and a task took 2.9 turns.
Beside 629 calls of `recall` the agent made 403 of `search`, `why`, `ask` and `recent`, 7,000 characters each.

What was changed for each cause: complete lists (`every`, then with sums, which were dropped later), one tool instead of seven, whole notes and ranges in `open`, headings once, and six sentences on how to answer. The
remark in a long passage and thin evidence are not solved.
