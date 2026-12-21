"""People for access tests that the shipped dev personas do not cover."""

from dataclasses import replace

from lighthouse_poc.access.model import Scope
from lighthouse_poc.access.providers import DevDirectory


def with_two_orgs(directory: DevDirectory, key: str = "gb-developer") -> DevDirectory:
    """The same personas, one of them also in the Platform Team viewers' group. Since UM2 (UM-D10) that group gives
    nothing to a person whose home is another organization: it is recorded as ``other_org``."""
    return replace(
        directory,
        personas=tuple(
            replace(p, groups=(*p.groups, "lh-ap-viewers")) if p.key == key else p for p in directory.personas
        ),
    )


def in_second_org(store, principal_id: str, org_id: str = "agenticplatform", role: str = "viewer"):
    """A role in a second organization, as people had before UM2 (they keep it; new roles follow UM-D1)."""
    return store.add_binding(principal_id, role, Scope.org(org_id), "before-um2")
