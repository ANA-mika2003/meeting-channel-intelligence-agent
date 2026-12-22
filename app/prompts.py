"""Loading a prompt file together with the version that is recorded for everything it produces."""

import hashlib
from typing import NamedTuple

from app.extraction import PROMPTS_FOLDER, VERSION_LINE


class Prompt(NamedTuple):
    """Instructions, their version, and a hash that also changes with an unannounced edit."""

    text: str
    version: str
    sha256: str


def load_prompt(name: str) -> Prompt:
    """Read ``prompts/<name>.md``, which must start with its version."""
    content = (PROMPTS_FOLDER / f"{name}.md").read_text(encoding="utf-8")
    match = VERSION_LINE.match(content)
    if match is None:
        raise ValueError(f"prompts/{name}.md must start with '<!-- version: N -->'")
    digest = hashlib.sha256(content.encode()).hexdigest()
    return Prompt(content[match.end() :].strip(), f"{name}-{match[1]}", digest)
