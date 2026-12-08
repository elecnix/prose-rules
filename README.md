# prose-rules

Rules for writing about what software does, each with the bad version that breaks it and a better version that does not.

`rules.yaml` is the whole of it. Each rule carries a stable `id` to cite in a review, a `title` for the rule in one line, `levels` for where it applies, `aims` for what the rule is trying to achieve, `test` for the check that catches a violation while drafting, a `source` that traces where the rule came from, and a list of `examples`. Every example gives a `bad` version, a `better` one, and `why` the second is better.

Levels are `word`, `sentence`, `paragraph`, `section` and `document`, and a rule can sit at more than one. That is what lets rules at different scales live in one file: a rule about a word and a rule about a paragraph are tested against different things, so neither can contradict the other.

Every rule carries a trace, because a rule with no trace is a preference. A trace names either a standard with the clause it came from, and its words where the text was read directly, or the draft that failed and the symptom it showed. The rules that came from drafts are traced to the symptom rather than to a quotation, since the drafts themselves stayed where they were written.

`research.md` records the four sources read before the rules grew, and which of their rules entered and which were declined.

The better version is an improvement, not the best version. Several rules pull against each other, so a sentence that satisfies one can still be improved by another at a different scale. Read the pairs as a comparison rather than as a target.

Every example is invented. The names, the values and the services are made up, so nothing here carries anything from a real system.

## Using it

Cite the rule, not the taste: "this breaks `verb-keeps-its-operand`, the removal has no place". A rule with an id can be argued with, and the argument can end.

When a draft fails a rule and you cannot say how, write the pair. The exercise of writing the bad version beside the better one usually shows which rule was broken, which is why the pairs are the file's main content.

## Adding a rule

A rule earns its place when a real sentence broke it and a reader stumbled. Add the `bad` version exactly as it was written, not a worse version invented to make the rule easy to see.

## Layout

    ~/Source/git-root/prose-rules.git   the bare repository
    ~/Source/prose-rules/main           the main worktree
