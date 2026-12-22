"""Pydantic models for domain records and API payloads."""

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

MAX_MEETING_SECONDS = 12 * 60 * 60
UNSPECIFIED = "UNSPECIFIED"

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{2,99}$")]


class StrictModel(BaseModel):
    """Base for untrusted input: no type coercion and no unknown fields."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)


# One line of visible text: control characters could fake extra lines in a tracker item.
_VISIBLE = r"[^\s\p{Cc}\p{Zl}\p{Zp}]"
_LINE = rf"^{_VISIBLE}([^\p{{Cc}}\p{{Zl}}\p{{Zp}}]*{_VISIBLE})?$"
Line = Annotated[str, Field(pattern=_LINE, max_length=1000)]
Name = Annotated[str, Field(pattern=_LINE, max_length=100)]


def _existing_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (KeyError, ValueError, OSError):
        raise ValueError("must be an IANA timezone name such as Asia/Kolkata") from None
    return value


class Participant(StrictModel):
    # A colon ends the speaker label in a transcript line, so a name cannot contain one.
    name: str = Field(pattern=r"^[^:\s]([^:\r\n]*[^:\s])?$", max_length=100)
    role: str | None = Field(default=None, max_length=100)
    organization: str | None = Field(default=None, max_length=100)


class MeetingMetadata(StrictModel):
    """Everything known about a meeting before its transcript is opened."""

    source_id: Identifier
    source_type: Literal["meeting"]
    title: str = Field(min_length=1, max_length=200)
    started_at: AwareDatetime
    timezone: str
    duration_seconds: int = Field(gt=0, le=MAX_MEETING_SECONDS)
    channel_id: Identifier | None = None
    consent: Literal[True]
    participants: list[Participant] = Field(min_length=1, max_length=100)

    _timezone_must_exist = field_validator("timezone")(_existing_timezone)

    @model_validator(mode="after")
    def _values_must_agree(self) -> Self:
        local: datetime = self.started_at.astimezone(ZoneInfo(self.timezone))
        if local.utcoffset() != self.started_at.utcoffset():
            raise ValueError("the UTC offset of started_at does not match the timezone")
        names = [participant.name for participant in self.participants]
        if len(names) != len(set(names)):
            raise ValueError("participant names must be unique")
        return self


MAX_MESSAGE_CHARACTERS = 4000


class ChatExport(StrictModel):
    """A chat export without its channels and messages, which are checked one by one."""

    source_id: Identifier
    source_type: Literal["chat_export"]
    exported_at: AwareDatetime
    timezone: str
    consent: Literal[True]

    _timezone_must_exist = field_validator("timezone")(_existing_timezone)


class ChatChannel(StrictModel):
    """A project channel with consent. No other channel is ever turned into this model."""

    channel_id: Identifier
    name: Name
    channel_type: Literal["project"]
    consent: Literal[True]
    members: list[Name] = Field(min_length=1, max_length=1000)


class ChatMessage(StrictModel):
    """One message. ``thread_id`` is the ID of the first message of the thread, for replies only."""

    message_id: Identifier
    channel_id: Identifier
    thread_id: Identifier | None
    author: Name
    timestamp: AwareDatetime
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)

    @field_validator("text")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class IngestionOutcome(StrEnum):
    """Result of one ingestion attempt."""

    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REFUSED_WITHOUT_CONSENT = "refused_without_consent"
    REJECTED_INVALID_METADATA = "rejected_invalid_metadata"
    REJECTED_AS_MALFORMED = "rejected_as_malformed"
    REJECTED_TOO_LARGE = "rejected_too_large"
    REJECTED_CONFLICT = "rejected_conflict"


class IngestionResult(BaseModel):
    """What happened to one ingestion attempt. ``reason`` never contains source content."""

    attempt_id: int
    source_id: str | None
    outcome: IngestionOutcome
    reason: str
    segment_count: int | None = None


class IngestionAttempt(BaseModel):
    """One row of the audit trail."""

    attempt_id: int
    attempted_at: str
    source_id: str | None
    outcome: IngestionOutcome
    reason: str


class SourceSummary(BaseModel):
    """A stored source, without its segments."""

    source_id: str
    source_type: str
    title: str
    started_at: str
    timezone: str
    duration_seconds: int
    channel_id: str | None
    segment_count: int
    status: str
    fingerprint: str
    ingested_at: str


class Segment(BaseModel):
    """One spoken turn or one chat message, exactly as it appears in the source."""

    model_config = ConfigDict(frozen=True)

    segment_id: str
    ordinal: int
    timestamp: str
    start_seconds: int
    speaker: str
    text: str
    message_id: str | None = None  # for chat only


class Page[ItemT](BaseModel):
    """One page of a listing. Pass ``next_cursor`` back to get the next one; null means the end."""

    items: list[ItemT]
    next_cursor: str | int | None


# --- What the model returns. Everything here is untrusted until app/grounding.py has checked it.
# --- The model has no field for a speaker, a timestamp or a date: the backend derives all three.

Text = Annotated[str, Field(min_length=1, max_length=1000)]
Level = Literal["low", "medium", "high"]
Standing = Literal["confirmed", "proposed", "deferred", "withdrawn"]


class ModelQuote(StrictModel):
    """A verbatim quote and the number of the segment it was copied from."""

    segment: int
    quote: str = Field(min_length=1, max_length=2000)


class ModelStatement(ModelQuote):
    """A value in the model's words together with the quote that supports it."""

    value: Text


class ModelAction(StrictModel):
    description: Text
    standing: Standing
    evidence: ModelQuote
    owner: ModelStatement | None
    deadline: ModelQuote | None
    confidence: Level


class ModelDecision(StrictModel):
    description: Text
    standing: Standing
    evidence: ModelQuote
    rationale: ModelStatement | None
    alternatives: list[ModelStatement]
    confidence: Level


class ModelRisk(StrictModel):
    description: Text
    affected_area: Text
    evidence: ModelQuote
    severity: Level
    severity_reason: Text
    severity_evidence: ModelQuote
    owner: ModelStatement | None
    confidence: Level


class ChunkFindings(StrictModel):
    """The model's answer for one chunk. Three empty lists are a valid answer."""

    actions: list[ModelAction]
    decisions: list[ModelDecision]
    risks: list[ModelRisk]


class ChunkReport(StrictModel):
    """What happened to one chunk. A failed chunk is never the same as one without findings."""

    first_segment: int
    last_segment: int
    status: Literal["completed", "failed", "not_attempted"]
    attempts: int
    problem: str | None
    dropped: list[str]  # items that never got valid evidence


class CandidateLink(StrictModel):
    """Says that one listed item repeats an earlier one, or was overturned by a later one."""

    candidate: int
    same_as: int | None
    overturned_by: int | None


class Reconciliation(StrictModel):
    links: list[CandidateLink]


class ModelLabel(StrictModel):
    """The class of one message, which is named by the number it was shown with."""

    message: int
    label: Literal["decision", "blocker", "question", "request", "noise"]
    confidence: Level


class BatchLabels(StrictModel):
    labels: list[ModelLabel]


# --- Verified proposals. A payload holds the values that a person may later edit. The quotes behind
# --- them are stored separately and can never be changed.


class OpenQuestion(StrictModel):
    """Something the source does not say and a person has to settle."""

    field: str
    question: str


class ActionPayload(StrictModel):
    kind: Literal["action"] = "action"
    description: Text
    owner: str
    due_date: str = Field(pattern=rf"^(\d{{4}}-\d{{2}}-\d{{2}}|{UNSPECIFIED})$")
    due_text: str | None
    speaker: str
    confidence: Level
    open_questions: list[OpenQuestion] = []


class DecisionPayload(StrictModel):
    kind: Literal["decision"] = "decision"
    description: Text
    stated_by: str
    rationale: str
    alternatives: list[str]
    confidence: Level
    open_questions: list[OpenQuestion] = []


class RiskPayload(StrictModel):
    kind: Literal["risk"] = "risk"
    description: Text
    affected_area: str
    severity: Literal["low", "medium", "high", "UNSPECIFIED"]
    severity_reason: str
    owner: str
    owner_named: bool
    speaker: str
    confidence: Level
    open_questions: list[OpenQuestion] = []


SignalClass = Literal["decision", "blocker", "question", "request"]


class SignalPayload(StrictModel):
    """A chat message worth attention. The description is the message itself, on one line.

    A signal is a kind of its own, whatever its class: only an ``action`` can reach the tracker.
    """

    kind: Literal["signal"] = "signal"
    signal: SignalClass
    description: Text
    author: str
    confidence: Level
    open_questions: list[OpenQuestion] = []


Payload = Annotated[
    ActionPayload | DecisionPayload | RiskPayload | SignalPayload, Field(discriminator="kind")
]


class RunStatus(StrEnum):
    """How an extraction ended. Only ``empty`` means that the source contains nothing to propose."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"  # every chunk was processed and nothing was dropped
    EMPTY = "empty"  # as above, but nothing was found
    PARTIAL = "partial"  # some chunks, items or comparisons failed; valid proposals are stored
    FAILED = "failed"  # no chunk could be processed


class EvidenceRecord(BaseModel):
    """A verified quote. Speaker and time come from the stored segment.

    ``timestamp`` is the offset from the start of a meeting, or the time a message was sent.
    """

    field: str
    segment_id: str
    timestamp: str
    speaker: str
    quote: str
    channel_id: str | None = None  # this and the next are for chat only
    message_id: str | None = None


class SetAsideFinding(BaseModel):
    """A verified finding that is not proposed, such as a decision that was put off."""

    reason: str
    payload: Payload
    evidence: list[EvidenceRecord]


class ExtractionRun(BaseModel):
    """The outcome of processing one source."""

    run_id: int
    source_id: str
    status: RunStatus
    started_at: str
    finished_at: str | None
    duration_ms: int | None
    model: str
    prompt_version: str
    prompt_sha256: str
    model_calls: int
    proposals: int
    chunks: list[ChunkReport]
    problems: list[str]
    set_aside: list[SetAsideFinding]


class MeetingUploadResult(IngestionResult):
    """Ingestion outcome plus, for a new source, what extraction did with it."""

    extraction: ExtractionRun | None = None
    extraction_problem: str | None = None


class ChatUploadResult(IngestionResult):
    """Ingestion outcome plus what classification did with the messages that were still open."""

    classification: ExtractionRun | None = None
    discarded_as_noise: int | None = None  # by this upload; null if nothing was classified
    classification_problem: str | None = None


class ProposalStatus(StrEnum):
    """The human decision about the current revision. Execution has its own status."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Proposal(BaseModel):
    """A proposal with its current values and the evidence for the original ones."""

    proposal_id: int
    source_id: str
    run_id: int
    kind: str
    status: ProposalStatus
    created_at: str
    revision: int
    payload_sha256: str
    payload: Payload
    human_corrected_fields: list[str]  # values that differ from what the source supports
    execution_status: Literal["queued", "failed", "succeeded"] | None
    evidence: list[EvidenceRecord]


class Correction(BaseModel):
    """One value changed by a person."""

    field: str
    before: Any
    after: Any


class Revision(BaseModel):
    """One version of the payload. ``author`` is null for the model's own revision 1."""

    revision: int
    author: str | None
    reason: str | None
    corrections: list[Correction]
    payload: Payload
    payload_sha256: str
    created_at: str


class Review(BaseModel):
    """One human decision about one exact revision."""

    revision: int
    payload_sha256: str
    decision: Literal["approved", "rejected"]
    reviewer: str
    reason: str | None
    decided_at: str


class ProposalDetail(Proposal):
    """A proposal together with where it came from and everything people did to it."""

    model: str
    prompt_version: str
    original_output: list[dict[str, Any]]
    revisions: list[Revision]
    reviews: list[Review]


# --- Human review. Reviewers may change these fields only. Everything derived from the source, such
# --- as the speaker, the quoted deadline and the evidence, has no field here and stays as it is.

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ActionChanges(StrictModel):
    description: Line = ""
    owner: Name = ""
    due_date: str = ""

    @field_validator("due_date")
    @classmethod
    def _must_be_a_real_date(cls, value: str) -> str:
        try:
            valid = value == UNSPECIFIED or date.fromisoformat(value).isoformat() == value
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("must be a date such as 2026-01-31, or UNSPECIFIED")
        return value


class DecisionChanges(StrictModel):
    description: Line = ""
    rationale: Line = ""
    alternatives: list[Line] = Field(default=[], max_length=20)


class RiskChanges(StrictModel):
    description: Line = ""
    affected_area: Line = ""
    severity: Literal["low", "medium", "high", "UNSPECIFIED"] = UNSPECIFIED
    severity_reason: Line = ""
    owner: Name = ""


class SignalChanges(StrictModel):
    signal: SignalClass = "question"
    description: Line = ""


class ReviewRequest(StrictModel):
    """What every review operation needs. ``reviewer`` is self-declared, not authenticated."""

    expected_revision: int = Field(ge=1)
    reviewer: Name


class EditRequest(ReviewRequest):
    """``changes`` holds only the new values. Which fields are allowed depends on the kind."""

    reason: Line
    changes: dict[str, Any] = Field(
        min_length=1,
        description="Action: description, owner, due_date. Decision: description, rationale, "
        "alternatives. Risk: description, affected_area, severity, severity_reason, owner. "
        "Signal: signal, description.",
    )


class ApprovalRequest(ReviewRequest):
    """Names the exact payload that the reviewer saw."""

    payload_sha256: Sha256
    reason: Line | None = None


class RejectionRequest(ReviewRequest):
    payload_sha256: Sha256
    reason: Line


# --- Tracker -------------------------------------------------------------------------------------


class NewTrackerItem(StrictModel):
    """What this application writes to a tracker. No assignee or date means that none is known."""

    title: str
    description: str
    assignee: str | None
    due_date: str | None


class TrackerItem(BaseModel):
    """An item as the tracker returns it. Only the ID, title and status can be relied on."""

    item_id: str
    title: str
    status: str
    description: str | None = None
    assignee: str | None = None
    due_date: str | None = None
    created_at: str | None = None


class WriteOutcome(StrEnum):
    """Result of one attempt to write to the tracker."""

    CREATED = "created"
    DEDUPLICATED = "deduplicated"  # the item already existed; nothing was written
    BLOCKED = "blocked"  # a safety check refused; the tracker was not called
    FAILED = "failed"  # not accepted by the tracker, or interrupted; safe to repeat


class WriteAttempt(BaseModel):
    """One row of the write log."""

    attempt_id: int
    attempted_at: str
    proposal_id: int
    job_id: int | None
    outcome: WriteOutcome
    reason: str
    tracker_item_id: str | None


class ApprovalResult(BaseModel):
    """An approval is valid whatever ``execution`` says. Only actions are executed."""

    proposal: ProposalDetail
    execution: WriteAttempt | None


# --- Search and questions ---------------------------------------------------------------------


class ApprovedRecord(BaseModel):
    """The approved proposal behind a passage. The reviewer's name is self-declared."""

    proposal_id: int
    revision: int
    kind: str
    values: dict[str, str]
    human_corrected_fields: list[str]  # set by a reviewer, not taken from the source
    reviewer: str
    approved_at: str


class Passage(BaseModel):
    """One search result, with everything about its origin read from storage.

    ``text`` is literal source text. For an approved record, it is the main quote behind it. For a
    chat message, ``source_title`` is its channel and ``timestamp`` the time it was sent.
    """

    rank: int
    score: float  # BM25: lower is better, and only comparable within one search
    record_type: Literal["segment", "proposal"]
    source_id: str
    source_title: str
    segment_id: str
    timestamp: str
    spoken_at: str
    speaker: str
    text: str
    channel_id: str | None = None  # this and the next are for chat only
    message_id: str | None = None
    approved_record: ApprovedRecord | None = None


class RankedSource(BaseModel):
    """A distinct source, which is a meeting or a chat export, ranked by its best passage.

    This rank is not that of a passage: the third source can come from the sixth passage.
    """

    rank: int
    source_id: str
    title: str


class SearchResult(BaseModel):
    sources: list[RankedSource]
    passages: list[Passage]


class QuestionRequest(StrictModel):
    question: Annotated[str, Field(pattern=_LINE, min_length=3, max_length=500)]


# What the model returns. It can only point to passages that it was shown, by their number.


class ModelCitation(StrictModel):
    passage: int
    quote: str = Field(min_length=1, max_length=2000)


class ModelClaim(StrictModel):
    text: Text
    citations: list[ModelCitation]


class ModelAnswer(StrictModel):
    """An empty list means that the passages do not answer the question."""

    claims: list[ModelClaim]


class Basis(StrEnum):
    """How well established the supporting evidence is."""

    DISCUSSION = "discussion"  # said in a source, not confirmed by a review
    APPROVED_RECORD = "approved_record"  # approved by a reviewer and backed by the source
    HUMAN_CORRECTION = "human_correction"  # set by a reviewer; the source does not say it


class Citation(BaseModel):
    """Verified support for a claim. Only the choice of passage and words comes from the model.

    ``quote`` is always literal source text. ``record_excerpt`` is what an approved record says.
    """

    basis: Basis
    source_id: str
    source_title: str
    segment_id: str
    timestamp: str
    spoken_at: str
    speaker: str
    quote: str
    channel_id: str | None = None  # this and the next are for chat only
    message_id: str | None = None
    approved_record: ApprovedRecord | None
    record_excerpt: str | None


class Claim(BaseModel):
    text: str
    citations: list[Citation]


class AnswerStatus(StrEnum):
    ANSWERED = "answered"  # every claim has verified citations
    NOT_FOUND = "not_found"  # the available sources do not answer the question
    FAILED = "failed"  # no usable answer was obtained; says nothing about the sources


class QuestionResponse(BaseModel):
    """An answer with its evidence. ``sources`` and ``passages`` show what the search found."""

    status: AnswerStatus
    answer: str | None
    claims: list[Claim]
    sources: list[RankedSource]
    passages: list[Passage]
    problem: str | None = None
    model: str | None = None  # null if the model was not asked
    prompt_version: str | None = None
    model_calls: int = 0


# --- Digest ---------------------------------------------------------------------------------------


class DigestItem(BaseModel):
    """One line of a digest: an approved record and all its evidence, which is never empty."""

    proposal_id: int
    revision: int
    kind: str
    text: str
    human_corrected_fields: list[str]  # set by a reviewer, not taken from the source
    reviewer: str
    approved_at: str
    source_id: str
    source_title: str
    evidence: list[EvidenceRecord] = Field(min_length=1)


class DigestContent(BaseModel):
    """At most three, two and one items. ``left_out`` counts approved items that did not fit or
    that repeat a quote which is already shown."""

    moved: list[DigestItem]
    needs_attention: list[DigestItem]
    to_decide: list[DigestItem]
    left_out: dict[str, int]


def _parse_iso_time(value: object) -> object:
    """Accept only ISO 8601 text. FastAPI has already parsed the JSON, so strict mode would refuse
    text, and Pydantic's normal mode would also accept a number of seconds."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("must be an ISO 8601 time with an offset") from None
    return value


class DigestRequest(StrictModel):
    """``run_at`` replaces the clock, for example to repeat a past day. It must have an offset."""

    channel_id: Identifier
    run_at: Annotated[AwareDatetime | None, BeforeValidator(_parse_iso_time)] = Field(
        default=None, ge=datetime(2000, 1, 1, tzinfo=UTC)
    )


class DigestSummary(BaseModel):
    """A stored digest without its items. It covers the time from ``starts_at`` to ``cutoff``."""

    digest_id: int
    channel_id: str
    channel_name: str
    local_date: str
    slot: str
    timezone: str
    starts_at: str
    cutoff: str
    started_by: Literal["schedule", "manual"]
    created_at: str


class Digest(DigestSummary):
    """A digest as it was when it was made. ``notes`` say where it has fewer items than usual."""

    content: DigestContent
    notes: list[str]


class DigestOutcome(StrEnum):
    CREATED = "created"
    DUPLICATE = "duplicate"  # this channel, day and slot already had a digest
    FAILED = "failed"


class DigestRun(BaseModel):
    """One row of the log of digest runs."""

    run_id: int
    ran_at: str
    started_by: Literal["schedule", "manual"]
    channel_id: str
    local_date: str
    slot: str
    outcome: DigestOutcome
    reason: str
    digest_id: int | None


# --- Overview -------------------------------------------------------------------------------------


class SystemStatus(BaseModel):
    """What works in this installation and how much is stored. It never contains a secret."""

    version: str
    model: str
    model_configured: bool  # a key is set; whether the provider accepts it shows only when used
    timezone: str
    digest_time: str
    next_digest_at: str | None  # null if the scheduler does not run
    channels: list[str]
    sources: int
    proposals: dict[ProposalStatus, int]
    unfinished_writes: int
    tracker_writes: int
    digests: int
