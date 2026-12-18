"""Analysis submissions. Supply context={"run_ids": ...} from the dataset index."""
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo


def _known_run(value: str, info: ValidationInfo) -> str:
    if not info.context or value not in info.context["run_ids"]:
        raise ValueError("unknown run_id; use a run from list_runs()")
    return value


RunID = Annotated[str, AfterValidator(_known_run)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DatasetScope(Contract):
    runs_scanned: int
    tracks: list[str]
    limits: list[str]


class DiagnosticFinding(Contract):
    title: str
    claim: str
    count: int
    denominator: int
    evidence_runs: list[RunID] = Field(min_length=1)
    example_slices: list[str]
    caveat: str


class FailureDiagnosticsReport(Contract):
    summary: str
    dataset_scope: DatasetScope
    findings: list[DiagnosticFinding]


class PlaybookSkill(Contract):
    name: str
    when_to_apply: str
    rule: str
    anti_pattern: str
    supporting_runs: list[RunID]
    confidence_note: str


class DistilledPlaybook(Contract):
    target_track: Literal["arena", "campaign", "skills", "mixed"]
    summary: str
    skills: list[PlaybookSkill]
