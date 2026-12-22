"""Local exact SHA-256 and DCT pHash duplicate analysis."""

import hashlib
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from itertools import combinations, product
from typing import BinaryIO, Literal

import cv2
import numpy as np
from PIL import Image

from visionaudit.duplicate_models import (
    KNOWN_SPLITS,
    DatasetSplit,
    DuplicateAnalysis,
    DuplicateConfig,
    ExactDuplicateGroup,
    HashError,
    HashMember,
    ImageHash,
    LeakageFinding,
    NearDuplicateMatch,
    SearchStatus,
    assign_split,
)
from visionaudit.quality import _display_geometry, _grayscale, _NonFinitePixels

HASH_CHUNK_BYTES = 1024 * 1024
_ORIENTATION = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


class _EncodedLimit(ValueError):
    pass


def sha256_stream(source: BinaryIO, max_bytes: int) -> str:
    """Read at most 1 MiB at a time, enforcing the encoded file cap again."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    source.seek(0)
    digest = hashlib.sha256()
    read = 0
    while chunk := source.read(min(HASH_CHUNK_BYTES, max_bytes - read + 1)):
        read += len(chunk)
        if read > max_bytes:
            raise _EncodedLimit("file grew beyond the configured limit")
        digest.update(chunk)
    return digest.hexdigest()


def perceptual_hash(image: Image.Image) -> str:
    """63-bit pHash: oriented grayscale thumbnail, 32x32 DCT, median of 63 AC terms."""
    with _grayscale(image) as gray:
        # A caller may supply a lazy Pillow image; the scanner already decodes it.
        if gray is image:
            gray.load()
        _, _, orientation = _display_geometry(image)
        # Orient the one-byte grayscale plane before resizing. Resampling and
        # reflection/rotation can differ by rounding if their order is reversed.
        if orientation in _ORIENTATION:
            with closing(gray.transpose(_ORIENTATION[orientation])) as oriented:
                with closing(oriented.resize((32, 32), Image.Resampling.LANCZOS)) as thumb:
                    pixels = np.asarray(thumb, dtype=np.float32)
        else:
            with closing(gray.resize((32, 32), Image.Resampling.LANCZOS)) as thumb:
                pixels = np.asarray(thumb, dtype=np.float32)
    coefficients = cv2.dct(pixels)[:8, :8].flatten()[1:]
    if not np.isfinite(coefficients).all():
        raise ValueError("non-finite DCT coefficients")
    # Round tiny floating-point residuals before thresholding DC-free coefficients.
    coefficients = np.round(coefficients, decimals=4)
    median = np.median(coefficients)
    bits = 0
    for flag in coefficients > median:
        bits = (bits << 1) | int(flag)
    return f"{bits:016x}"


def hash_decoded_image(
    image: Image.Image,
    source: BinaryIO,
    relative_path: str,
    config: DuplicateConfig,
    max_file_bytes: int,
) -> ImageHash:
    member = assign_split(relative_path, config.splits)
    phash = sha256 = None
    phash_error: HashError | None = None
    sha256_error: HashError | None = None
    try:
        phash = perceptual_hash(image)
    except _NonFinitePixels:
        phash_error = "nonfinite_pixels"
    except MemoryError:
        phash_error = "resource_limit"
    except Exception:
        # Hash failures are independent of successful integrity decoding.
        phash_error = "hash_failed"
    try:
        sha256 = sha256_stream(source, max_file_bytes)
    except (_EncodedLimit, MemoryError):
        sha256_error = "resource_limit"
    except Exception:
        # As for pHash, a failed hash does not undo an independent image decode.
        sha256_error = "hash_failed"
    return ImageHash(
        **member.model_dump(),
        sha256=sha256,
        phash=phash,
        sha256_error=sha256_error,
        phash_error=phash_error,
    )


LimitReason = Literal["max_comparisons", "max_matches"]


class _SearchLimit(Exception):
    def __init__(self, reason: LimitReason):
        self.reason = reason
        super().__init__(reason)


@dataclass
class _Node:
    key: int
    children: dict[int, "_Node"] = field(default_factory=dict)


@dataclass
class _Budget:
    max_comparisons: int
    comparisons: int = 0

    def distance(self, left: int, right: int) -> int:
        if self.comparisons >= self.max_comparisons:
            raise _SearchLimit("max_comparisons")
        self.comparisons += 1
        return (left ^ right).bit_count()


def _query(root: _Node, key: int, radius: int, budget: _Budget) -> Iterator[tuple[int, int]]:
    pending = [root]
    while pending:
        node = pending.pop()
        distance = budget.distance(node.key, key)
        if distance <= radius:
            yield node.key, distance
        # Triangle inequality: only these child edges can contain a match.
        pending.extend(
            node.children[edge]
            for edge in sorted(node.children, reverse=True)
            if distance - radius <= edge <= distance + radius
        )


def _insert(root: _Node, key: int, budget: _Budget) -> None:
    node = root
    while True:
        distance = budget.distance(node.key, key)
        if distance not in node.children:
            node.children[distance] = _Node(key)
            return
        node = node.children[distance]


def _sha_buckets(items: list[ImageHash]) -> dict[tuple[bool, str], list[ImageHash]]:
    groups: dict[tuple[bool, str], list[ImageHash]] = defaultdict(list)
    for item in items:
        key = (item.sha256 is None, item.sha256 or item.relative_path)
        groups[key].append(item)
    return groups


def _near_search(
    hashes: tuple[ImageHash, ...], config: DuplicateConfig
) -> tuple[tuple[NearDuplicateMatch, ...], SearchStatus]:
    raw_buckets: dict[int, list[ImageHash]] = defaultdict(list)
    for image in hashes:
        if image.phash is not None:
            raw_buckets[int(image.phash, 16)].append(image)
    buckets = {key: _sha_buckets(items) for key, items in raw_buckets.items()}
    matches: list[NearDuplicateMatch] = []
    budget = _Budget(config.max_comparisons)

    def emit(left: ImageHash, right: ImageHash, distance: int) -> None:
        if len(matches) >= config.max_matches:
            raise _SearchLimit("max_matches")
        if left.relative_path > right.relative_path:
            left, right = right, left
        matches.append(
            NearDuplicateMatch(
                left=left.member(),
                right=right.member(),
                left_phash=left.phash,
                right_phash=right.phash,
                hamming_distance=distance,
            )
        )

    root: _Node | None = None
    reason = None
    keys = sorted(buckets)
    try:
        for i, key in enumerate(keys):
            # Identical perceptual hashes need no distance computation. Skip the
            # entire Cartesian product inside each byte-identical digest group.
            for first, second in combinations(buckets[key].values(), 2):
                for left, right in product(first, second):
                    emit(left, right, 0)
            if config.hamming_threshold == 0:
                continue
            if root is not None:
                for other, distance in _query(root, key, config.hamming_threshold, budget):
                    for k1, first in buckets[key].items():
                        for k2, second in buckets[other].items():
                            if k1 == k2 and not k1[0]:
                                continue
                            for left, right in product(first, second):
                                emit(left, right, distance)
                if i < len(keys) - 1:
                    _insert(root, key, budget)
            else:
                root = _Node(key)
    except _SearchLimit as exc:
        reason = exc.reason
    matches.sort(key=lambda m: (m.left.relative_path, m.right.relative_path))
    return tuple(matches), SearchStatus(
        complete=reason is None, comparisons=budget.comparisons, limit_reason=reason
    )


def _exact_groups(hashes: tuple[ImageHash, ...]) -> tuple[ExactDuplicateGroup, ...]:
    grouped: dict[str, list[HashMember]] = defaultdict(list)
    for item in hashes:
        if item.sha256 is not None:
            grouped[item.sha256].append(item.member())
    return tuple(
        ExactDuplicateGroup(sha256=digest, members=tuple(members))
        for digest, members in sorted(grouped.items())
        if len(members) > 1
    )


def _leakage(
    exact_groups: tuple[ExactDuplicateGroup, ...],
    near_matches: tuple[NearDuplicateMatch, ...],
) -> tuple[LeakageFinding, ...]:
    findings: list[LeakageFinding] = []
    for group in exact_groups:
        per_split: dict[DatasetSplit, list[str]] = defaultdict(list)
        for member in group.members:
            if member.split != DatasetSplit.UNKNOWN:
                per_split[member.split].append(member.relative_path)
        # Group-based evidence represents all byte-identical cross-split pairs
        # without materializing their potentially quadratic Cartesian product.
        for first, second in combinations(KNOWN_SPLITS, 2):
            if first in per_split and second in per_split:
                findings.append(
                    LeakageFinding(
                        duplicate_type="exact",
                        left_split=first,
                        right_split=second,
                        left_paths=tuple(per_split[first]),
                        right_paths=tuple(per_split[second]),
                        sha256=group.sha256,
                    )
                )
    for match in near_matches:
        if match.relation != "cross_split":
            continue
        left, right = match.left, match.right
        a, b = match.left_phash, match.right_phash
        if KNOWN_SPLITS.index(left.split) > KNOWN_SPLITS.index(right.split):
            left, right = right, left
            a, b = b, a
        findings.append(
            LeakageFinding(
                duplicate_type="near",
                left_split=left.split,
                right_split=right.split,
                left_paths=(left.relative_path,),
                right_paths=(right.relative_path,),
                left_phash=a,
                right_phash=b,
                hamming_distance=match.hamming_distance,
            )
        )
    return tuple(findings)


def analyze_duplicates(
    hashes: tuple[ImageHash, ...],
    config: DuplicateConfig,
    *,
    excluded_candidates: int = 0,
    discovery_issue_count: int = 0,
) -> DuplicateAnalysis:
    ordered = tuple(sorted(hashes, key=lambda item: item.relative_path))
    exact = _exact_groups(ordered)
    near, search = _near_search(ordered, config)
    return DuplicateAnalysis(
        config=config,
        hashes=ordered,
        exact_groups=exact,
        near_matches=near,
        leakage_findings=_leakage(exact, near) if config.leakage else (),
        search=search,
        excluded_candidates=excluded_candidates,
        discovery_issue_count=discovery_issue_count,
    )
