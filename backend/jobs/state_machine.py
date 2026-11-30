"""Job state machine (TRD section 9).

States and allowed transitions:

  queued       -> running, cancelled
  running      -> succeeded, needs_review, failed, cancelled
  needs_review -> running, accepted, failed
  succeeded    -> superseded (by a new version)
  failed       -> queued (after a corrected retry)
  cancelled    -> queued (new run)

Any other transition raises InvalidTransition so partial or impossible
state changes are never recorded.
"""

from __future__ import annotations

STATE_QUEUED = "queued"
STATE_RUNNING = "running"
STATE_NEEDS_REVIEW = "needs_review"
STATE_SUCCEEDED = "succeeded"
STATE_ACCEPTED = "accepted"
STATE_FAILED = "failed"
STATE_CANCELLED = "cancelled"
STATE_SUPERSEDED = "superseded"

ALL_STATES = frozenset(
    {
        STATE_QUEUED,
        STATE_RUNNING,
        STATE_NEEDS_REVIEW,
        STATE_SUCCEEDED,
        STATE_ACCEPTED,
        STATE_FAILED,
        STATE_CANCELLED,
        STATE_SUPERSEDED,
    }
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    STATE_QUEUED: frozenset({STATE_RUNNING, STATE_CANCELLED}),
    STATE_RUNNING: frozenset(
        {STATE_SUCCEEDED, STATE_NEEDS_REVIEW, STATE_FAILED, STATE_CANCELLED}
    ),
    STATE_NEEDS_REVIEW: frozenset({STATE_RUNNING, STATE_ACCEPTED, STATE_FAILED}),
    STATE_SUCCEEDED: frozenset({STATE_SUPERSEDED}),
    STATE_ACCEPTED: frozenset({STATE_SUPERSEDED}),
    STATE_FAILED: frozenset({STATE_QUEUED}),
    STATE_CANCELLED: frozenset({STATE_QUEUED}),
    STATE_SUPERSEDED: frozenset(),
}


class InvalidTransition(Exception):
    """A job attempted a transition outside the allowed state machine."""


def assert_transition(current: str, target: str) -> None:
    """Validate one transition; raises InvalidTransition when disallowed."""
    if current not in ALL_STATES:
        raise InvalidTransition(f"unknown current state {current!r}")
    if target not in ALL_STATES:
        raise InvalidTransition(f"unknown target state {target!r}")
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransition(
            f"transition {current!r} -> {target!r} is not allowed; "
            f"permitted next states: {sorted(ALLOWED_TRANSITIONS[current])}"
        )


def is_terminal(state: str) -> bool:
    return state in (STATE_SUCCEEDED, STATE_ACCEPTED, STATE_FAILED, STATE_CANCELLED, STATE_SUPERSEDED)


def is_cancellable(state: str) -> bool:
    """A queued job can be cancelled outright; a running one only cooperatively."""
    return state in (STATE_QUEUED, STATE_RUNNING)
