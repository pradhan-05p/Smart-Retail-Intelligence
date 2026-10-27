"""Typed OLAP errors, serialised as ``{detail, code, hint?, details?}`` like every API error."""

from __future__ import annotations

from src.ingestion.errors import IngestionError


class OlapError(IngestionError):
    status_code = 422
    code = "olap_error"


class InvalidOperation(OlapError):
    """The operation is not applicable to the current state (e.g. drilling below Day)."""

    code = "invalid_operation"


class MemberNotVisible(OlapError):
    """An operation names a member or cell that is not part of the current view."""

    code = "member_not_visible"


class UnknownMember(OlapError):
    """The state references a member that does not exist in the selected dataset."""

    code = "unknown_member"


class SelectionConflict(OlapError):
    """Changing the hierarchy of an axis that carries a slice or dice."""

    code = "selection_conflict"


class CapabilityUnavailable(OlapError):
    """The dataset lacks the dimension needed by the request (e.g. no country column)."""

    code = "capability_unavailable"


class CubeTooLarge(OlapError):
    code = "cube_too_large"
