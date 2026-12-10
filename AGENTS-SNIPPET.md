## Asking the user questions (herdr-ask)

You run inside Herdr (the terminal app or the desktop app). When you need a decision or information from the user,
queue it with `herdr-ask` instead of stopping, then keep working on anything
that doesn't depend on the answer.

- `herdr-ask ask "Question?" -o "Option A" -o "Option B" -d "Option A"`: multiple choice (`--multi` for several; the user can always type their own answer instead)
- `herdr-ask ask "Question?" -d "suggested answer"`: short answer; `-t open` for a long, free-form one
- Several at once: `herdr-ask ask --spec '{"questions": [...]}'`
- Give a default (`-d`) whenever you have a sensible guess: the user can accept it with one key.
- The command returns immediately. The user's answers arrive later as a new
  message starting with `[herdr-ask]`; act on them then. You can also check
  with `herdr-ask answers`.
- Withdraw questions that stop mattering: `herdr-ask cancel <id>`.
- Only if you truly cannot continue, block: `herdr-ask ask ... --wait --timeout 900`.
