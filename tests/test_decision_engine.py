from datetime import UTC, datetime, timedelta, timezone

import pytest

from mossmail.decision_engine import decide
from mossmail.models import Override, State
from mossmail.policy import Policy


def test_stale_override_ignored_without_followup(message):
    now = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
    updated = message.model_copy(update={"revision": 2})
    stale_override = Override(state=State.RESOLVED, revision=1)

    result = decide(updated, override=stale_override, now=now)
    assert result.state == State.DEFER
    assert result.overridden is False
    assert result.review_at == now + timedelta(hours=24)


def test_current_defer_override_on_safe_message_sets_review_deadline(message):
    now = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
    policy = Policy(defer_hours=12)
    override = Override(state=State.DEFER, revision=message.revision)

    result = decide(
        message.model_copy(update={"trusted_bulk": False}),
        policy=policy,
        override=override,
        now=now,
    )
    assert result.state == State.DEFER
    assert result.overridden is True
    assert result.review_at == now + timedelta(hours=12)


@pytest.mark.parametrize(
    "update,policy",
    [
        ({"has_attachments": True}, None),
        ({"parse_uncertain": True}, None),
        ({}, Policy(protected_senders=frozenset({"digest@example.test"}))),
    ],
)
def test_defer_override_blocked_by_unsafe_or_protected_guards(message, update, policy):
    override = Override(state=State.DEFER, revision=message.revision)
    result = decide(message.model_copy(update=update), policy=policy, override=override)

    assert result.state == State.REVIEW
    assert result.overridden is False
    assert result.review_at is None
    assert "Parking blocked by a protection rule" in result.reasons[0]


def test_current_review_override_keeps_deferrable_message_in_review(message):
    override = Override(state=State.REVIEW, revision=message.revision)
    result = decide(message, override=override)

    assert result.state == State.REVIEW
    assert result.overridden is True
    assert result.review_at is None


def test_followup_reactivation_without_override_escalates(message):
    reactivated = message.model_copy(update={"follow_up": True, "revision": 1})
    result = decide(reactivated)

    assert result.state == State.ESCALATED
    assert result.overridden is False
    assert result.review_at is None
    assert "reactivated this thread" in result.reasons[0]


@pytest.mark.parametrize("prior_state", [State.DEFER, State.RESOLVED])
def test_followup_reactivation_clears_stale_override(message, prior_state):
    reactivated = message.model_copy(update={"follow_up": True, "revision": 1})
    stale_override = Override(state=prior_state, revision=0)
    result = decide(reactivated, override=stale_override)

    assert result.state == State.ESCALATED
    assert result.overridden is False
    assert result.review_at is None


def test_followup_reactivation_allows_current_revision_resolution(message):
    reactivated = message.model_copy(update={"follow_up": True, "revision": 1})
    current_override = Override(state=State.RESOLVED, revision=1)
    result = decide(reactivated, override=current_override)

    assert result.state == State.RESOLVED
    assert result.overridden is True
    assert result.review_at is None


def test_naive_timestamp_rejected(message):
    naive_now = datetime(2026, 10, 25, 12, 0)
    with pytest.raises(ValueError, match="timezone-aware timestamps"):
        decide(message, now=naive_now)


def test_non_utc_timezone_aware_timestamp_preserves_offset(message):
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime(2026, 10, 25, 12, 0, tzinfo=ist)
    result = decide(message, policy=Policy(defer_hours=6), now=now)

    assert result.state == State.DEFER
    assert result.review_at == datetime(2026, 10, 25, 18, 0, tzinfo=ist)
    assert result.review_at.utcoffset() == timedelta(hours=5, minutes=30)
