"""People for access tests that the shipped dev personas do not cover."""
from dataclasses import replace

from lighthouse_poc.access.providers import DevDirectory


def with_two_orgs(directory: DevDirectory, key: str = "gb-developer") -> DevDirectory:
    """The same personas, one of them also a viewer in AgenticPlatform: a person in several organizations."""
    return replace(directory, personas=tuple(
        replace(p, groups=(*p.groups, "lh-ap-viewers")) if p.key == key else p for p in directory.personas))
