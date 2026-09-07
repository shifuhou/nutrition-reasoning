"""Self-contained tool registration for the chat agent loop (``ChatEngine``,
see ``web/chat.py``'s ``_agent_loop()``).

This is the concrete answer to the tool-ecosystem-scalability ask from Deng
Pan / Shifu (see the ``tool-disentanglement-design`` memory note): today's
loop hand-rolled a bare ``Tool(fn, describe: str)`` pair per tool. As the
number of tools grows, that bare-string ``describe`` stops scaling -- nothing
enforces that it actually says when to call the tool, what each argument
means, or what comes back, and there is no machine-checkable argument schema
at all.

Every ``Tool`` here instead carries two pieces, mirroring how Claude's own
tool-use API registers a tool (name + JSON input schema + description) plus
the actual implementation behind it:

  ``metadata`` (``ToolMetadata``)
      Everything the MODEL needs, and nothing more: a name, a fully
      self-contained natural-language ``description`` (what the tool does,
      WHEN to call it, what each argument means, what it returns -- an agent
      reading only this one block should never need out-of-band instructions
      to use the tool correctly), and a JSON ``input_schema`` in the same
      shape Claude's Messages API tool-use expects
      (https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools).
  ``execute`` (``Callable[[dict, dict], dict]``)
      Everything the IMPLEMENTATION needs: the model's own validated ``args``
      plus this turn's ambient ``context`` (profile, the LLM-judge flag,
      prior tool results -- things the model shouldn't have to pass itself
      because the harness already knows them). Always returns a plain
      JSON-able dict; nothing downstream should need to know which tool
      produced it.

Adding a new tool is registering one more ``Tool`` in ``ChatEngine.tools`` --
an "expansion slot," not a change to ``_agent_loop`` itself, which only ever
loops over ``self.tools`` generically.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

# JSON-schema "type" -> the Python type(s) it corresponds to, for the
# lightweight argument check below. Deliberately small: this project has no
# jsonschema dependency, and full schema validation is more than a handful of
# flat tool-arg shapes need.
_JSON_TYPE_TO_PY: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "array": list,
    "object": dict,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
}


@dataclass
class ToolMetadata:
    """Everything the model needs to decide whether, when, and how to call
    this tool -- see the module docstring. Self-contained by design: every
    field here is shown to the model in the agent-loop prompt (``render()``),
    so nothing about this tool's contract lives only in code comments."""

    name: str
    description: str
    input_schema: dict  # {"type": "object", "properties": {...}, "required": [...]}
    # Optional concrete example args -- the same `input_examples` field Claude's
    # own tool-use API supports (see "Providing tool use examples" at
    # https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools):
    # schema-shaped examples complement the prose description, showing concrete
    # well-formed calls rather than only describing them.
    input_examples: list[dict] | None = None

    def render(self) -> str:
        """This tool's full contract as one block for the agent-loop prompt:
        name, JSON parameter schema, natural-language description, and (if
        given) concrete example calls."""
        schema = json.dumps(self.input_schema, ensure_ascii=False)
        out = f"- {self.name}{schema}\n  {self.description}"
        if self.input_examples:
            examples = ", ".join(json.dumps(e, ensure_ascii=False) for e in self.input_examples)
            out += f"\n  Example args: {examples}"
        return out

    def to_neutral_dict(self) -> dict:
        """This tool's contract as a plain, provider-neutral dict — the shape
        ``LLMProvider.complete_with_tools()`` (see ``reasoning/llm.py``)
        expects. Each provider reshapes it into its own native tool-calling
        wire format (Anthropic ``tools`` entry, OpenAI-style ``function``
        entry, ...); nothing outside this module or ``reasoning/llm.py``
        needs to know either of those shapes exists."""
        out = {"name": self.name, "description": self.description,
               "input_schema": self.input_schema}
        if self.input_examples:
            out["input_examples"] = self.input_examples
        return out


@dataclass
class Tool:
    """One entry in an agent loop's tool registry (``ChatEngine.tools``)."""

    metadata: ToolMetadata
    execute: Callable[[dict, dict], Any]

    @property
    def name(self) -> str:
        return self.metadata.name

    def validate_args(self, args: dict) -> str | None:
        """Lightweight required-field + type check against ``input_schema``.

        Returns ``None`` when ``args`` pass, else a human-readable error --
        the same shape of message ``validate_agent_action`` raises, so a
        caller can feed it back to the model or record it as a failed tool
        call exactly like any other tool error. Unknown extra args are
        tolerated (a model padding its call with a harmless extra key
        shouldn't hard-fail); only declared properties are type-checked.
        """
        props = self.metadata.input_schema.get("properties", {}) or {}
        required = self.metadata.input_schema.get("required", []) or []
        for key in required:
            if key not in (args or {}):
                return f'"{self.name}" is missing required arg "{key}"'
        for key, val in (args or {}).items():
            spec = props.get(key)
            if not spec:
                continue
            expected = _JSON_TYPE_TO_PY.get(spec.get("type"))
            if expected and not isinstance(val, expected):
                return (f'"{self.name}" arg "{key}" must be of JSON type '
                        f'"{spec.get("type")}", got {type(val).__name__}')
        return None


def render_tools(tools: dict[str, Tool]) -> str:
    """Render every registered tool's self-contained contract, for the
    agent-loop prompt's ``{tools}`` slot. See ``ToolMetadata.render()``."""
    return "\n".join(t.metadata.render() for t in tools.values()) or "(none)"
