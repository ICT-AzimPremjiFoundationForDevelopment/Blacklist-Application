"""Identity and the role guard.

The provider protocol is the seam the undecided hosting choice sits behind:
`dev` trusts headers for local work, `entra` runs a real OIDC code flow. Both
produce a Principal, and nothing downstream can tell which it came from.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


class Role(str, enum.Enum):
    """The two application roles, named as the directory groups are named."""

    BLACKLIST_OWNER = "Blacklist Owner"
    ADMISSION_TEAM = "Admission Team"

    @classmethod
    def parse(cls, raw: str) -> "Role | None":
        for role in cls:
            if role.value.casefold() == raw.strip().casefold():
                return role
        return None


@dataclass(frozen=True)
class Principal:
    """An authenticated person, and the one role they are acting under.

    `roles` is what this session may actually do -- at most one entry, because
    Blacklist Owner and Admission Team are kept separate: the Admission Team
    adjudicates matches, so a person holding both could add a blacklist entry
    and then adjudicate a match against it with no second pair of eyes.

    `available_roles` is what the directory says they are entitled to. For
    someone in both groups it has two entries while `roles` has one, and
    `roles` is empty until they choose.
    """

    subject: str
    email: str
    display_name: str | None = None
    roles: frozenset[Role] = field(default_factory=frozenset)
    available_roles: frozenset[Role] = field(default_factory=frozenset)

    def has(self, *roles: Role) -> bool:
        return bool(self.roles.intersection(roles))

    @property
    def role_names(self) -> str:
        return ",".join(sorted(r.value for r in self.roles))

    @property
    def available_role_names(self) -> str:
        return ",".join(sorted(r.value for r in self.available_roles))

    @property
    def must_choose_role(self) -> bool:
        """Entitled to more than one role and not yet acting as any of them."""
        return not self.roles and len(self.available_roles) > 1


@runtime_checkable
class AuthProvider(Protocol):
    """How a request becomes a Principal.

    `begin_login` returns a URL to send the browser to, or None when the
    provider needs no redirect (the dev provider does not). `complete_login`
    turns the provider's callback into a Principal.
    """

    name: str

    async def begin_login(self, request, redirect_uri: str) -> str | None: ...

    async def complete_login(self, request) -> Principal: ...
