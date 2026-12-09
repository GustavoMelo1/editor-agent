---
name: hook
description: How to build the first 30 seconds of a video — choosing the teaser stretch (hook in plan.json), opening with a question, mystery or promise, and cutting the filler before the content. Use when reviewing or choosing a video's hook, when the creator says the opening is weak, when the checklist scores items 1-2 low, or when writing opening techniques into style/identity.md.
---

# Hook

The hook is a stretch of the creator's own speech, repeated at the start as a teaser (it also stays
in its original place). In the plan: `"hook": {"first": 812, "last": 840, "reason": "..."}`.

## What makes a hook work

A sentence that opens a question the viewer **needs** answered. Patterns from the references
(the measured versions are in `style/techniques.md`):

| Pattern | From | Shape | Example of the shape (not the content) |
|---|---|---|---|
| Must-know question | Veritasium | question + wrong intuition | "todo mundo acha que X, e tá errado" |
| Growing mystery | Wirtual, Karl Jobst | strange fact, answer bit by bit | "esse número não devia ser possível" |
| Dry promise | Fireship | what you will know in N seconds | "em 2 minutos tu entende X" |
| Climax first | SmallAnt, Ryan Trahan | show the peak, go back to the start | the tensest moment, then "3 dias antes..." |
| Why it matters | Yes Theory | the stakes before the content | "se der errado, perco Y" |

## Choosing the stretch

1. Look in the transcript for: a surprising conclusion, a strange number, a strong reaction, the "heaviest" sentence.
2. **Do not give away the answer.** Cut before the explanation. If the whole stretch answers the question, take only the first half.
3. 3 to 12 seconds. Longer than that is already the video.
4. After the hook, the content starts within 5 seconds. The AI must cut "fala galera, antes de começar..." — if the Brand's fixed opening (`style/identity.md`) is short, it stays.
5. Gameplay: a reaction peak. Tech: the problem or the final result. Vlog: the stakes or the most beautiful moment.

The validator checks the technical part (speech within the first 1.0 s); checklist items 1 and 2 check the rest.

## When not to use a hook

A short video (< 2 min) or a Short: start straight with the content. `"hook": null`.

## Checking

Read only the hook sentence out loud. If someone who does not know the topic would not ask "and then?", swap it.
