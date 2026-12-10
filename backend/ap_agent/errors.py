"""Domain errors mapped to one consistent HTTP error envelope in main.py."""

from __future__ import annotations


class DomainError(Exception):
    status_code = 409
    code = "conflict"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class InvalidInput(DomainError):
    status_code = 422
    code = "invalid_input"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class PolicyViolation(DomainError):
    """A financial control (separation of duties, approval policy, workflow rule) refused the action."""

    status_code = 409
    code = "policy_violation"


class InvalidTransition(DomainError):
    status_code = 409
    code = "invalid_transition"
