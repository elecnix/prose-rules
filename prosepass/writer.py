"""The writer: rewrites a description, reading the code through tools, and revises from findings."""

import json

from . import llm, rules
from .tools import Repo

SYSTEM = """You rewrite a {kind} so a reader who is new to the work understands it.
- Keep every fact, identifier, path, number, link and code block. Change how things are said, not what is said.
- Add no claim the draft or the code does not support. A name you put in a code span must exist in the code.
- Stay under {max_chars} characters. A precise sentence beats two fragments.
- No em dashes and no stock AI vocabulary such as robust, seamless or delve: a linter rejects them.
- When you fix a finding, keep every sentence natural. Never repeat a claim or bend the grammar to pass a check.
{code_line}{format_lines}
{precedence}

Rules, each with its check:
{rules}"""

SUBMIT = {
    "type": "function",
    "function": {
        "name": "submit",
        "description": "Submit the whole rewritten description.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    },
}

PREFILL_DIFF_CHARS = 30_000


class WriterError(RuntimeError):
    pass


MARKDOWN_LINE = "- Finish by calling submit with the whole text in Markdown, without the title."
CODE_LINE = "- Read the code with the tools when the draft leaves unclear who acts, what a word points at, or where a change happens.\n"


def user_prompt(title: str, draft: str, repo, prefill: bool) -> str:
    parts = ([f"Title: {title}"] if title else []) + [f"The draft:\n<draft>\n{draft}\n</draft>"]
    changed = repo.changed_files() if repo is not None else ""
    if changed.strip():
        parts.append(f"Files the change touches:\n{changed}")
    if prefill and repo is not None:
        diff = repo.diff()
        if len(diff) > PREFILL_DIFF_CHARS:
            diff = diff[:PREFILL_DIFF_CHARS] + "\n[diff cut here; call diff with a path for the rest]"
        parts.append(f"The diff:\n<diff>\n{diff}\n</diff>")
    return "\n\n".join(parts)


class Writer:
    def __init__(
        self,
        ledger: llm.Ledger,
        model: str,
        repo,
        title: str,
        draft: str,
        max_chars: int,
        prefill: bool = False,
        reasoning: str | None = "medium",
        tools: bool = True,
        kind: str = "document",
        format_note: str = "",
    ):
        self.ledger, self.model, self.repo, self.reasoning = ledger, model, repo, reasoning
        code = tools and repo is not None
        self.tools = (Repo.SCHEMAS if code else []) + [SUBMIT]
        system = SYSTEM.format(kind=kind, code_line=CODE_LINE if code else "", format_lines=format_note or MARKDOWN_LINE, max_chars=max_chars, precedence=rules.precedence(), rules=rules.brief(rules.load()))
        self.messages = [llm.cached_system(model, system), {"role": "user", "content": user_prompt(title, draft, repo, prefill)}]
        self.tool_calls = 0
        # A long draft needs room for the whole rewrite in one reply.
        self.max_tokens = max(16000, min(64000, len(draft) // 2))

    def run(self, max_steps: int = 16) -> str:
        for step in range(max_steps):
            force = step >= max_steps - 2
            msg = llm.chat(
                self.ledger,
                "writer",
                self.model,
                self.messages,
                tools=self.tools,
                tool_choice={"type": "function", "function": {"name": "submit"}} if force else None,
                max_tokens=self.max_tokens,
                reasoning=self.reasoning,
            )
            turn = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                turn["tool_calls"] = [
                    {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ]
            details = (msg.model_extra or {}).get("reasoning_details")
            if details:
                turn["reasoning_details"] = details
            self.messages.append(turn)
            if not msg.tool_calls:
                self.messages.append({"role": "user", "content": "Call submit with the whole text."})
                continue
            submitted = None
            for tc in msg.tool_calls:
                if tc.function.name == "submit":
                    try:
                        submitted = str(json.loads(tc.function.arguments or "{}").get("text", "")).strip()
                        reply = "received"
                    except json.JSONDecodeError as e:
                        reply = f"error: the arguments were not valid JSON ({e}); call submit again"
                else:
                    self.tool_calls += 1
                    reply = self.repo.call(tc.function.name, tc.function.arguments)
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": reply})
            if submitted:
                return submitted
        raise WriterError(f"no submission after {max_steps} steps")

    def revise(self, feedback: str) -> str:
        self.messages.append({"role": "user", "content": feedback})
        return self.run()
