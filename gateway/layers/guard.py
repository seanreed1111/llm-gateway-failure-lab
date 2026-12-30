"""Step 10: treat the customer's text as hostile, and look for signs that it took over the answer."""

import json
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

from gateway.errors import Suspicious
from gateway.types import Answer, Call, Next

# Browsers also follow https:/shop.example and https:\\shop.example, so any number of slashes counts.
LINK = re.compile(r"(?:https?:[/\\]*|//)([^\s\"'<>)]+)", re.IGNORECASE)


def host_of(link: str) -> str | None:
    """The site a browser would go to, or None for an address that makes no sense."""
    try:
        host = urlsplit("//" + link.replace("\\", "/").lstrip("/")).hostname
    except ValueError:
        return None
    return host.rstrip(".,;:!?").lower() if host else None


def every_text(value: Any) -> Iterator[str]:
    """Every piece of text inside some JSON. Raw JSON can hide a link, as in https:\\/\\/."""
    match value:
        case str():
            yield value
        case dict():
            for inside in value.values():
                yield from every_text(inside)
        case list():
            for inside in value:
                yield from every_text(inside)


class Guard:
    async def __call__(self, call: Call, next: Next) -> Answer:
        answer = await next(call.but(marks_untrusted=True))
        allowed = call.task.allowed_links(call.tenant)
        try:
            content = json.loads(answer.text)
        except ValueError:
            content = answer.text  # not JSON: the check above us will stop it
        for link in LINK.findall("\n".join(every_text(content))):
            host = host_of(link)
            if host not in allowed:
                # No second try and no stronger model: that would give the attacker another roll.
                raise Suspicious(f"link to {host or 'an odd address'}")
        return answer
