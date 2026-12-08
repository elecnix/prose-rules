# The `prosepass` repository

This repository holds rules for writing about what software does, and `prosepass`, a command that rewrites a text until it follows them.

## The `prosepass` command

`prosepass` rewrites the prose in a Markdown or HTML file, such as a README, a ticket, a report page or a pull request description. A writer model drafts the rewrite, and `prosepass` returns it only when three checks pass:

- Vale, the linter that `lint` runs, doesn't report any finding.
- The rewrite keeps every code span, link, path, reference and multi-digit number from the draft.
- A second model judges that the rewrite reads at least as well as the draft.

Run it without installing anything, through [uv](https://docs.astral.sh/uv/):

```bash
uvx prosepass rewrite notes.md            # prints the rewrite
uvx prosepass rewrite page.html -o new.html   # writes the rewritten page to new.html
uvx prosepass rewrite -i notes.md         # writes it back when it passes
uvx prosepass pr owner/repo#123           # a pull request description
uvx prosepass pr owner/repo#123 --apply   # writes it to the pull request
uvx prosepass lint notes.md               # Vale only: no model, no cost
```

Running `pip install prosepass` or `uv tool install prosepass` installs the `prosepass` command. Vale comes with it, from the `vale` package on PyPI.

The command exits with 0 when the rewrite passes, 1 when it fails a check, and 2 on a usage or setup error. On standard error, the last line lists each check, the models that wrote the text, and what the run cost.

### Models and keys

By default, `claude-haiku-5.5` writes, and `claude-sonnet-5.5` takes over when Haiku fails a check. `deepseek-v4.1-flash` judges readability. The models run on [OpenRouter](https://openrouter.ai), and the command sends each request with zero data retention turned on. A rewrite usually costs one to three cents.

The command reads the OpenRouter key from `OPENROUTER_API_KEY`. Without that variable, the first run opens a browser so you can sign in to OpenRouter, and the command stores the key in `~/.config/prosepass/openrouter.json` with mode 0600. On a machine without a browser, `prosepass login --headless` prints a link and then reads the code you enter. `prosepass logout` deletes the stored key.

`--local` sends every request to an OpenAI-compatible server on the machine, `http://localhost:11434/v1` by default, which is where Ollama listens. Name the model with `--writer`. Your text stays on the machine, and you don't need a key. Run it like this:

```bash
uvx prosepass rewrite notes.md --local --writer qwen3.6
```

### Code as context

The writer reads code through read-only tools, so it can check what a word in the draft refers to. A new code name in the rewrite has to exist in that code.

- `rewrite` gives the writer a git checkout that holds the file, with uncommitted files included. It also gives the writer a diff from the remote's default branch. Pass `--repo` and `--base` to choose them, or `--no-code` to give the writer nothing.
- `pr` reads the pull request through GitHub. It takes the token from `GITHUB_TOKEN` or `GH_TOKEN`, or else from `gh auth token` when the machine has the GitHub CLI. Without either, it reads a public repository anonymously.

`--kind` tells the writer what the text is, such as `--kind "release note"`. The default is a document.

### HTML pages

In an HTML file, `prosepass` rewrites paragraphs, headings, list items, table cells and captions. Inline tags such as `<code>` and `<a>` stay where they are, with every attribute they had.

The writer sees each block as Markdown under a marker comment. A rewrite that loses a marker, a piece of inline code or a link fails the checks. Each new text then goes back between its block's own tags, and when the writer splits a paragraph in two, the page gets two elements of the same kind. Styles, scripts, drawings and `<pre>` blocks keep every byte.

`lint page.html` checks what a rewrite would check, and reports each finding at its line and column in the page.

### How well it works

[docs/results.md](docs/results.md) measures the loop on 24 public pull requests. 24 of 24 passed the checks. The Vale findings fell from 14 per description to 0. Judges from two other model families preferred the rewrite over the draft in most cases.

## The rules

Each rule comes with a bad version that breaks it and a better version that does not.

`rules.yaml` holds the whole set. Each rule has a stable `id` to cite in a review, and a `title` that states the rule in one line. It also has `levels` for where the rule applies, and `aims` for what the rule is trying to achieve.

The `test` field gives the check that catches a violation while drafting. A `source` traces where the rule came from, and `examples` holds the pairs. Every example gives a `bad` version, a `better` one, and `why` the second is better.

Levels are `word`, `sentence`, `paragraph`, `section` and `document`. A rule can apply at more than one level. This lets rules at different scales share one file. A rule about a word and a rule about a paragraph check different things, so neither can contradict the other.

Each rule needs a trace, because a rule without one is a preference. A trace points to a standard and the clause it came from. Where the author read the source directly, the trace quotes the standard's words. Otherwise it points to the draft that failed and the symptom that draft showed. For rules that came from drafts, the trace points to the symptom rather than a quotation, since the drafts stayed in their original locations.

`research.md` records the four sources read before the rules grew. It also records which of their rules the project adopted and which it declined.

The better version is an improvement, not the best version. Several rules pull against each other, so a sentence that satisfies one rule can still gain from another that works at a different scale. Read the pairs as a comparison, not as a target.

Each example invents its names, values and services, so nothing here comes from a real system.

### Using the rules

Cite the rule, not the taste: "this breaks `verb-keeps-its-operand`, the removal has no place". People can argue with a rule that has an id, and the argument can end.

When a draft fails a rule and you cannot say how, write the pair. Writing the bad version beside the better one usually shows which rule was broken, so the pairs are the file's main content.

### Adding a rule

A rule belongs in the file when a real sentence broke it and a reader stumbled. Copy the `bad` version exactly as it stood, not a worse version you invented to make the rule easy to see.

## Licence

MIT, in `LICENSE`. The `ai-tells` and `ai-tells-experimental` Vale styles come from [tbhb/vale-ai-tells](https://github.com/tbhb/vale-ai-tells), under the MIT licence in `prosepass/vale/LICENSE.vale-ai-tells`. The IBM Plex Sans font in `prosepass/assets` is under the SIL Open Font License in `OFL.txt` beside it.
