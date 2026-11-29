"""Translate authenticated Team membership to QuoteMem exact project grants."""

from dataclasses import dataclass
from typing import Literal

from quotemem.core.identity import canonical_json, scope_id
from quotemem.core.query import ScopeV1
from quotemem.providers.auth import AuthRequest, AuthResolutionRefusal, PrincipalGrant, RawScopeGrant

from .rooms import require_member, room_id
from .store import Problem

Audience = Literal["room", "maintainers", "private"]


@dataclass(frozen=True, slots=True)
class RoomScope:
    """A storage partition for one Room audience."""

    workspace: str
    room: str
    audience: Audience
    owner: str | None = None

    def __post_init__(self):
        room_id(self.room)
        if (not self.workspace or self.audience not in ("room", "maintainers", "private")
                or (self.audience == "private") != bool(self.owner)):
            raise ValueError("Invalid Room scope")

    @property
    def storage_label(self):
        if self.audience == "private":
            return "private"
        return f"room:{self.room}" + (":maintainers" if self.audience == "maintainers" else "")

    @property
    def identity(self):
        return canonical_json(["quotemem-team.room.v1", self.workspace, self.room, self.audience, self.owner])

    @property
    def scope(self):
        return ScopeV1(scope_kind="project", scope_id=scope_id("project", self.identity))

    def authorize(self, db, actor):
        if self.workspace != actor["workspace"]:
            raise Problem(404, "not_found")
        role = require_member(db, actor, self.room)
        if ((self.audience == "maintainers" and role != "maintainer")
                or (self.audience == "private" and self.owner != actor["principal"])):
            raise Problem(404, "not_found")


class RoomGrantProvider:
    """Resolve exact grants inside an authenticated Team transaction.

    The binding is selected by the server. Request fields cannot choose the
    principal or widen this grant. A caller crossing a transaction boundary
    must authenticate and resolve again against fresh membership.
    """

    def __init__(self, db, actor, binding, keyring):
        self._db = db
        self._actor = actor
        self._binding = binding
        self._keyring = keyring

    def resolve(self, request: AuthRequest) -> PrincipalGrant:
        scope = self._binding.scope
        if request.requested_scope != scope:
            raise AuthResolutionRefusal("scope_denied", request)
        try:
            self._binding.authorize(self._db, self._actor)
        except Problem as error:
            if error.code != "not_found":
                raise
            raise AuthResolutionRefusal("scope_denied", request) from None
        principal = self._keyring.principal_id(
            "quotemem-team.member.v1", canonical_json([self._actor["workspace"], self._actor["principal"]]),
        )
        return PrincipalGrant(
            principal_id=principal, requested_scope=scope,
            scope_grants=[RawScopeGrant(**scope.model_dump(), relation="exact")],
            issued_at=request.now_ms, expires_at=request.now_ms + 30_000,
        )
