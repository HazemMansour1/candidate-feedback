"""Offline examples of the tracker, extraction, writing and draft boundaries."""

import pytest
from pydantic import ValidationError

from candidate_feedback.schemas import (
    Application,
    DecisionChange,
    DraftReceipt,
    EmailDraft,
    EmailEvaluation,
    SanitizedFeedback,
)


def test_evaluation_accepts_approval_and_actionable_revision():
    assert EmailEvaluation(approved=True, revision_instructions=[]).approved
    assert not EmailEvaluation(
        approved=False, revision_instructions=["Remove the unsupported claim."]
    ).approved


@pytest.mark.parametrize(
    ("approved", "instructions"),
    [(True, ["Revise the draft."]), (False, []), (False, ["  "]), ("true", [])],
)
def test_evaluation_rejects_inconsistent_or_invalid_verdicts(approved, instructions):
    with pytest.raises(ValidationError):
        EmailEvaluation(approved=approved, revision_instructions=instructions)


ROW = {
    "source": "sheets",
    "tracker_id": "demo",
    "application_id": "A01",
    "first_name": "Sam",
    "position": "Data Engineer",
    "email": "sam@example.com",
    "decision": "Rejected",
    "feedback_status": "Not started",
    "interview_notes": (
        "Too old for our team. Wrote correct SQL joins and built a Tableau dashboard. "
        "Didn't check for duplicate records before aggregating."
    ),
}
EMPTY = {
    "safe_strengths": [],
    "safe_growth_areas": [],
    "flagged_notes_removed": [],
}
MIXED = {
    "safe_strengths": ["Correct SQL joins"],
    "safe_growth_areas": ["Check duplicates before aggregating"],
    "flagged_notes_removed": ["Too old for our team."],
}
NEUTRAL = {
    "email_subject": "Your Data Engineer application",
    "email_body": "Hi Sam,\nThank you for interviewing. We won't be moving forward.",
}


def test_tracker_to_event_excludes_private_fields():
    row = Application.model_validate(ROW | {"existing_draft_ref": "private-link"})
    event = row.to_decision_change("Interviewing")
    assert event == DecisionChange(
        application_id="A01",
        previous_decision="Interviewing",
        decision="Rejected",
        feedback_status="Not started",
        has_draft=True,
    )
    for private in ("Sam", "sam@example.com", "Too old", "private-link"):
        assert private not in row.model_dump_json() + repr(row) + event.model_dump_json()
    assert not Application.model_validate(ROW).to_decision_change(None).has_draft


@pytest.mark.parametrize(
    "bad",
    [
        {"email": "bad-address"},
        {"email": "Sam <other@example.com>"},
        {"email": "sam@example.com\nBcc: other@example.com"},
        {"first_name": "\nSam"},
        {"position": "  "},
        {"interview_notes": None},
    ],
)
def test_bad_tracker_values_are_rejected_without_echoing_notes(bad):
    with pytest.raises(ValidationError) as exc:
        Application.model_validate(ROW | bad)
    assert "Too old" not in str(exc.value)


def test_flagged_text_stays_local():
    feedback = SanitizedFeedback.model_validate(MIXED)
    assert feedback.flagged_notes_removed == ["Too old for our team."]
    assert feedback.email_input() == {
        "strengths": MIXED["safe_strengths"],
        "growth_areas": MIXED["safe_growth_areas"],
    }
    assert set(feedback.model_dump()) == {"safe_strengths", "safe_growth_areas"}
    assert "Too old" not in repr(feedback) + str(feedback) + feedback.model_dump_json()


@pytest.mark.parametrize(
    "data",
    [
        EMPTY,
        EMPTY | {"safe_strengths": ["Accurate SQL joins"]},
        EMPTY | {"safe_growth_areas": ["Check duplicates"]},
    ],
)
def test_removing_remarks_leaves_the_same_writer_input(data):
    flagged = data | {"flagged_notes_removed": ["Too old"]}
    assert SanitizedFeedback.model_validate(flagged).email_input() == (
        SanitizedFeedback.model_validate(data).email_input()
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"safe_strengths": [{"text": "SQL"}]},
        {"safe_strengths": ["  "]},
        {"safe_growth_areas": [42]},
        {"flagged_notes_removed": "Too old"},
        {"flagged_notes_removed": [""]},
        {"flagged_notes_removed": [{"source_id": 1, "reason_code": "bias"}]},
        {"human_review_recommended": False},
        {"suggested_other_role": "Analyst"},
    ],
)
def test_invalid_extraction(bad):
    with pytest.raises(ValidationError):
        SanitizedFeedback.model_validate(MIXED | bad)


@pytest.mark.parametrize("field", ["safe_strengths", "safe_growth_areas"])
def test_flagged_text_repeated_in_feedback_is_rejected(field):
    with pytest.raises(ValidationError) as exc:
        SanitizedFeedback.model_validate(MIXED | {field: ["Comment: TOO  OLD FOR OUR TEAM"]})
    assert "too old" not in str(exc.value).casefold()


def test_draft_content():
    draft = EmailDraft.model_validate(NEUTRAL)
    assert draft.email_content() == {
        "subject": NEUTRAL["email_subject"],
        "body": NEUTRAL["email_body"],
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"email_subject": "Update\r\nBcc: other@example.com"},
        {"email_subject": "Update\n"},
        {"email_subject": "See www.example.com"},
        {"email_body": "See https://example.com"},
        {"email_body": "Contact mailto:other@example.com"},
        {"email_body": "  "},
        {"recipient": "other@example.com"},
        {"evidence_refs": []},
        {"flagged_notes_removed": ["Too old"]},
    ],
)
def test_invalid_writer_output(bad):
    with pytest.raises(ValidationError):
        EmailDraft.model_validate(NEUTRAL | bad)


def test_gmail_receipt():
    receipt = DraftReceipt(draft_id="demo-1", view_url="https://mail.google.com/mail/u/0/#drafts")
    assert receipt.view_url.host == "mail.google.com"
    with pytest.raises(ValidationError):
        DraftReceipt(draft_id="  ")


@pytest.mark.parametrize(
    "url",
    [
        "https://mail.google.com.example.org/",
        "http://mail.google.com/",
        "https://other@mail.google.com/",
    ],
)
def test_untrusted_draft_links(url):
    with pytest.raises(ValidationError):
        DraftReceipt(draft_id="demo-1", view_url=url)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (SanitizedFeedback, {"safe_strengths", "safe_growth_areas", "flagged_notes_removed"}),
        (EmailDraft, {"email_subject", "email_body"}),
    ],
)
def test_model_output_schema_is_strict_and_complete(model, expected):
    schema = model.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"]) == expected
