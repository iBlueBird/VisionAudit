"""Validated duplicate evidence, dataset split policies and opt-in reports."""

from collections import Counter
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    computed_field,
    field_validator,
    model_validator,
)

from visionaudit.models import FileStatus, ScanResult
from visionaudit.quality_models import QualityScanResult

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
PerceptualHash = Annotated[str, Field(pattern=r"^[0-7][0-9a-f]{15}$", min_length=16, max_length=16)]
Distance = Annotated[int, Field(ge=0, le=63, strict=True)]
PositiveLimit = Annotated[int, Field(gt=0, strict=True)]
HashError = Literal["hash_failed", "resource_limit", "nonfinite_pixels"]


class DatasetSplit(StrEnum):
    TRAIN = "train"
    VALIDATION = "validation"
    TEST = "test"
    UNKNOWN = "unknown"


KNOWN_SPLITS = (DatasetSplit.TRAIN, DatasetSplit.VALIDATION, DatasetSplit.TEST)
_SPLIT_ALIASES = {
    "train": DatasetSplit.TRAIN,
    "training": DatasetSplit.TRAIN,
    "val": DatasetSplit.VALIDATION,
    "valid": DatasetSplit.VALIDATION,
    "validation": DatasetSplit.VALIDATION,
    "test": DatasetSplit.TEST,
    "testing": DatasetSplit.TEST,
}


class SplitConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    train: tuple[str, ...] = ()
    validation: tuple[str, ...] = ()
    test: tuple[str, ...] = ()
    auto_detect: bool = True

    @field_validator("train", "validation", "test")
    @classmethod
    def normalize_prefixes(cls, prefixes: tuple[str, ...]) -> tuple[str, ...]:
        normalized = set()
        for prefix in prefixes:
            try:
                prefix.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError("split prefixes must be UTF-8 encodable") from exc
            path = PurePosixPath(prefix)
            if (
                not path.parts
                or path.is_absolute()
                or ".." in path.parts
                or chr(92) in prefix
                or chr(0) in prefix
                or PureWindowsPath(prefix).drive
            ):
                raise ValueError("split prefixes must be nonempty dataset-relative directories")
            normalized.add(path.as_posix())
        return tuple(sorted(normalized))

    @model_validator(mode="after")
    def validate_conflicts(self) -> "SplitConfig":
        paths = [
            (split, PurePosixPath(prefix))
            for split in KNOWN_SPLITS
            for prefix in getattr(self, split.value)
        ]
        for i, (first_split, first_path) in enumerate(paths):
            for second_split, second_path in paths[i + 1 :]:
                if first_split != second_split and (
                    first_path.is_relative_to(second_path) or second_path.is_relative_to(first_path)
                ):
                    raise ValueError("split prefixes for different splits must not overlap")
        return self


class DuplicateConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    hamming_threshold: Distance = 8
    max_comparisons: PositiveLimit = 2_000_000
    max_matches: PositiveLimit = 100_000
    splits: SplitConfig = Field(default_factory=SplitConfig)
    leakage: bool = False


class HashMember(BaseModel):
    model_config = ConfigDict(frozen=True)

    relative_path: str
    split: DatasetSplit = DatasetSplit.UNKNOWN
    assignment: Literal["explicit", "auto", "unassigned", "ambiguous"] = "unassigned"

    @model_validator(mode="after")
    def validate_member(self) -> "HashMember":
        try:
            self.relative_path.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("relative_path must be UTF-8 encodable") from exc
        path = PurePosixPath(self.relative_path)
        if not path.parts or path.is_absolute() or ".." in path.parts:
            raise ValueError("relative_path must identify a dataset-relative file")
        if (self.split == DatasetSplit.UNKNOWN) != (self.assignment in {"unassigned", "ambiguous"}):
            raise ValueError("split and assignment must be consistent")
        return self


def assign_split(relative_path: str, config: SplitConfig) -> HashMember:
    """Explicit directory prefixes take precedence; never inspect the filename."""
    directory = PurePosixPath(relative_path).parent
    for split in KNOWN_SPLITS:
        if any(directory.is_relative_to(prefix) for prefix in getattr(config, split.value)):
            return HashMember(relative_path=relative_path, split=split, assignment="explicit")
    if config.auto_detect:
        found = {_SPLIT_ALIASES[p.lower()] for p in directory.parts if p.lower() in _SPLIT_ALIASES}
        if len(found) == 1:
            return HashMember(relative_path=relative_path, split=found.pop(), assignment="auto")
        if len(found) > 1:
            return HashMember(relative_path=relative_path, assignment="ambiguous")
    return HashMember(relative_path=relative_path)


class ImageHash(HashMember):
    sha256: Digest | None = None
    phash: PerceptualHash | None = None
    sha256_error: HashError | None = None
    phash_error: HashError | None = None

    @model_validator(mode="after")
    def validate_hashes(self) -> "ImageHash":
        for value, error in ((self.sha256, self.sha256_error), (self.phash, self.phash_error)):
            if (value is None) == (error is None):
                raise ValueError("each hash requires either a digest or an explicit failure")
        return self

    def member(self) -> HashMember:
        return HashMember(
            relative_path=self.relative_path, split=self.split, assignment=self.assignment
        )


class ExactDuplicateGroup(BaseModel):
    model_config = ConfigDict(frozen=True)

    sha256: Digest
    members: tuple[HashMember, ...]

    @model_validator(mode="after")
    def validate_members(self) -> "ExactDuplicateGroup":
        paths = [member.relative_path for member in self.members]
        if len(paths) < 2 or paths != sorted(set(paths)):
            raise ValueError("exact groups require at least two unique, sorted members")
        return self

    @computed_field
    @property
    def duplicate_count(self) -> int:
        return len(self.members) - 1

    @computed_field
    @property
    def split_counts(self) -> dict[DatasetSplit, int]:
        return dict(sorted(Counter(m.split for m in self.members).items()))

    @computed_field
    @property
    def cross_split(self) -> bool:
        return sum(split in KNOWN_SPLITS for split in self.split_counts) > 1


class NearDuplicateMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    left: HashMember
    right: HashMember
    left_phash: PerceptualHash
    right_phash: PerceptualHash
    hamming_distance: Distance

    @model_validator(mode="after")
    def validate_evidence(self) -> "NearDuplicateMatch":
        if self.left.relative_path >= self.right.relative_path:
            raise ValueError("near matches require two unique, sorted paths")
        if (
            int(self.left_phash, 16) ^ int(self.right_phash, 16)
        ).bit_count() != self.hamming_distance:
            raise ValueError("Hamming distance does not match the hashes")
        return self

    @computed_field
    @property
    def relation(self) -> Literal["within_split", "cross_split", "unknown"]:
        if DatasetSplit.UNKNOWN in (self.left.split, self.right.split):
            return "unknown"
        return "within_split" if self.left.split == self.right.split else "cross_split"


class LeakageFinding(BaseModel):
    """Direct exact-group evidence or a single heuristic near-match."""

    model_config = ConfigDict(frozen=True)

    duplicate_type: Literal["exact", "near"]
    left_split: DatasetSplit
    right_split: DatasetSplit
    left_paths: tuple[str, ...]
    right_paths: tuple[str, ...]
    sha256: Digest | None = None
    left_phash: PerceptualHash | None = None
    right_phash: PerceptualHash | None = None
    hamming_distance: Distance | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> "LeakageFinding":
        if (
            self.left_split not in KNOWN_SPLITS
            or self.right_split not in KNOWN_SPLITS
            or KNOWN_SPLITS.index(self.left_split) >= KNOWN_SPLITS.index(self.right_split)
            or not self.left_paths
            or not self.right_paths
            or tuple(sorted(set(self.left_paths))) != self.left_paths
            or tuple(sorted(set(self.right_paths))) != self.right_paths
            or set(self.left_paths) & set(self.right_paths)
        ):
            raise ValueError(
                "leakage requires two distinct known, ordered splits with unique paths"
            )
        near = (self.left_phash, self.right_phash, self.hamming_distance)
        if self.duplicate_type == "exact":
            if self.sha256 is None or any(v is not None for v in near):
                raise ValueError("exact leakage requires SHA-256 evidence")
        elif (
            self.sha256 is not None
            or None in near
            or len(self.left_paths) != 1
            or len(self.right_paths) != 1
            or (int(self.left_phash, 16) ^ int(self.right_phash, 16)).bit_count()
            != self.hamming_distance
        ):
            raise ValueError("near leakage requires a direct pair with matching Hamming evidence")
        return self

    @computed_field
    @property
    def split_pair(self) -> str:
        return f"{self.left_split.value}-{self.right_split.value}"


class SearchStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    complete: bool
    comparisons: NonNegativeInt
    limit_reason: Literal["max_comparisons", "max_matches"] | None = None

    @model_validator(mode="after")
    def validate_status(self) -> "SearchStatus":
        if self.complete != (self.limit_reason is None):
            raise ValueError("incomplete search requires a reason")
        return self


class DuplicateSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    readable_images: NonNegativeInt
    excluded_candidates: NonNegativeInt
    discovery_issue_count: NonNegativeInt
    sha256_hashed: NonNegativeInt
    phash_hashed: NonNegativeInt
    sha256_failed: NonNegativeInt
    phash_failed: NonNegativeInt
    exact_groups: NonNegativeInt
    exact_duplicate_files: NonNegativeInt
    redundant_files: NonNegativeInt
    near_matches: NonNegativeInt
    leakage_findings: NonNegativeInt
    unassigned_images: NonNegativeInt
    ambiguous_assignments: NonNegativeInt
    search_complete: bool
    analysis_complete: bool
    leakage_complete: bool | None


class DuplicateAnalysis(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: DuplicateConfig
    hashes: tuple[ImageHash, ...]
    exact_groups: tuple[ExactDuplicateGroup, ...]
    near_matches: tuple[NearDuplicateMatch, ...]
    leakage_findings: tuple[LeakageFinding, ...]
    search: SearchStatus
    excluded_candidates: NonNegativeInt
    discovery_issue_count: NonNegativeInt = 0

    @model_validator(mode="after")
    def validate_report(self) -> "DuplicateAnalysis":
        index = {h.relative_path: h for h in self.hashes}
        if len(index) != len(self.hashes):
            raise ValueError("image hashes must have unique paths")
        expected_groups: dict[str, set[str]] = {}
        for item in self.hashes:
            if item.member() != assign_split(item.relative_path, self.config.splits):
                raise ValueError("hash split assignment does not match the configured policy")
            if item.sha256 is not None:
                expected_groups.setdefault(item.sha256, set()).add(item.relative_path)
        expected_groups = {k: v for k, v in expected_groups.items() if len(v) > 1}
        seen_digests = set()
        for group in self.exact_groups:
            if group.sha256 in seen_digests:
                raise ValueError("duplicate exact hash group")
            seen_digests.add(group.sha256)
            if {member.relative_path for member in group.members} != expected_groups.get(
                group.sha256
            ):
                raise ValueError("exact group must contain every matching hash")
            for member in group.members:
                item = index.get(member.relative_path)
                if item is None or item.sha256 != group.sha256 or item.member() != member:
                    raise ValueError("exact group does not match hash evidence")
        if seen_digests != set(expected_groups):
            raise ValueError("exact hash groups are incomplete")
        seen_pairs = set()
        for match in self.near_matches:
            pair = (match.left.relative_path, match.right.relative_path)
            left, right = (index.get(p) for p in pair)
            if (
                pair in seen_pairs
                or left is None
                or right is None
                or left.member() != match.left
                or right.member() != match.right
                or left.phash != match.left_phash
                or right.phash != match.right_phash
                or (left.sha256 is not None and left.sha256 == right.sha256)
                or match.hamming_distance > self.config.hamming_threshold
            ):
                raise ValueError("near match does not match hash evidence or policy")
            seen_pairs.add(pair)
        if (
            self.search.comparisons > self.config.max_comparisons
            or len(self.near_matches) > self.config.max_matches
        ):
            raise ValueError("search exceeds configured limits")
        if (
            self.search.limit_reason == "max_comparisons"
            and self.search.comparisons != self.config.max_comparisons
        ) or (
            self.search.limit_reason == "max_matches"
            and len(self.near_matches) != self.config.max_matches
        ):
            raise ValueError("reported search limit was not reached")
        if self.leakage_findings and not self.config.leakage:
            raise ValueError("leakage findings require leakage analysis")
        groups_by_digest = {group.sha256: group for group in self.exact_groups}
        seen_findings = set()
        for finding in self.leakage_findings:
            if finding.duplicate_type == "exact":
                key = ("exact", finding.sha256, finding.left_split, finding.right_split)
                group = groups_by_digest.get(finding.sha256)
                if (
                    group is None
                    or tuple(
                        m.relative_path for m in group.members if m.split == finding.left_split
                    )
                    != finding.left_paths
                    or tuple(
                        m.relative_path for m in group.members if m.split == finding.right_split
                    )
                    != finding.right_paths
                ):
                    raise ValueError("exact leakage must identify all group members in each split")
            else:
                key = ("near", *sorted((finding.left_paths[0], finding.right_paths[0])))
            if key in seen_findings:
                raise ValueError("duplicate leakage finding")
            seen_findings.add(key)
            for split, paths, phash in (
                (finding.left_split, finding.left_paths, finding.left_phash),
                (finding.right_split, finding.right_paths, finding.right_phash),
            ):
                for path in paths:
                    item = index.get(path)
                    if item is None or item.split != split:
                        raise ValueError("leakage split evidence does not match the image")
                    if finding.duplicate_type == "exact" and item.sha256 != finding.sha256:
                        raise ValueError("leakage SHA-256 evidence is inconsistent")
                    if finding.duplicate_type == "near" and item.phash != phash:
                        raise ValueError("leakage pHash evidence is inconsistent")
            if (
                finding.duplicate_type == "near"
                and tuple(sorted((finding.left_paths[0], finding.right_paths[0]))) not in seen_pairs
            ):
                raise ValueError("near leakage must reference a reported direct match")
        if self.config.leakage:
            expected = sum(
                n * (n - 1) // 2
                for n in (
                    sum(split in KNOWN_SPLITS for split in group.split_counts)
                    for group in self.exact_groups
                )
            ) + sum(match.relation == "cross_split" for match in self.near_matches)
            if expected != len(self.leakage_findings):
                raise ValueError("leakage findings are incomplete for the reported evidence")
        return self

    @computed_field
    @property
    def summary(self) -> DuplicateSummary:
        sha_failed = sum(item.sha256 is None for item in self.hashes)
        phash_failed = sum(item.phash is None for item in self.hashes)
        complete = (
            self.search.complete
            and sha_failed == 0
            and phash_failed == 0
            and self.excluded_candidates == 0
            and self.discovery_issue_count == 0
        )
        unassigned = sum(h.split == DatasetSplit.UNKNOWN for h in self.hashes)
        return DuplicateSummary(
            readable_images=len(self.hashes),
            excluded_candidates=self.excluded_candidates,
            discovery_issue_count=self.discovery_issue_count,
            sha256_hashed=len(self.hashes) - sha_failed,
            phash_hashed=len(self.hashes) - phash_failed,
            sha256_failed=sha_failed,
            phash_failed=phash_failed,
            exact_groups=len(self.exact_groups),
            exact_duplicate_files=sum(len(g.members) for g in self.exact_groups),
            redundant_files=sum(g.duplicate_count for g in self.exact_groups),
            near_matches=len(self.near_matches),
            leakage_findings=len(self.leakage_findings),
            unassigned_images=unassigned,
            ambiguous_assignments=sum(h.assignment == "ambiguous" for h in self.hashes),
            search_complete=self.search.complete,
            analysis_complete=complete,
            leakage_complete=(complete and unassigned == 0) if self.config.leakage else None,
        )


class DuplicateScanResult(ScanResult):
    duplicates: DuplicateAnalysis

    @model_validator(mode="after")
    def validate_hash_coverage(self) -> "DuplicateScanResult":
        paths = {r.relative_path for r in self.records if r.status == FileStatus.READABLE}
        if {h.relative_path for h in self.duplicates.hashes} != paths:
            raise ValueError("hash records must correspond to readable images")
        if self.duplicates.excluded_candidates != self.summary.image_candidates - len(paths):
            raise ValueError("excluded candidate count is inconsistent")
        if self.duplicates.discovery_issue_count != len(self.discovery_issues):
            raise ValueError("duplicate discovery issue count is inconsistent")
        return self


class QualityDuplicateScanResult(QualityScanResult, DuplicateScanResult):
    """Contains both opt-in reports while preserving the base JSON fields."""
