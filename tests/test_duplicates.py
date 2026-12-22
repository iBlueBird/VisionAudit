"""Synthetic evidence for exact/near hashes, indexing, splits and scanner safety."""

import hashlib
import io
import json
import random
import shutil
from itertools import combinations

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from visionaudit import (
    DuplicateConfig,
    DuplicateScanResult,
    QualityConfig,
    SplitConfig,
    scan_dataset,
)
from visionaudit.duplicate_models import (
    DatasetSplit,
    HashMember,
    ImageHash,
    NearDuplicateMatch,
    QualityDuplicateScanResult,
)
from visionaudit.duplicates import (
    HASH_CHUNK_BYTES,
    analyze_duplicates,
    assign_split,
    perceptual_hash,
    sha256_stream,
)


def pattern():
    image = Image.new("RGB", (128, 96), "#e7d5b0")
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 10, 60, 54), fill="#132733")
    draw.ellipse((70, 15, 115, 70), fill="#e04436")
    draw.line((0, 95, 90, 65), fill="black", width=5)
    return image


def save_pattern(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pattern() as image:
        image.save(path)


def synthetic_hash(path, bits, sha=None, *, config=None):
    member = assign_split(path, config or SplitConfig())
    return ImageHash(
        **member.model_dump(),
        sha256=sha or hashlib.sha256(path.encode()).hexdigest(),
        phash=f"{bits:016x}",
    )


def test_streaming_sha256_reads_bounded_chunks_and_enforces_limit():
    data = bytes(range(256)) * 9000

    class Spy(io.BytesIO):
        def __init__(self, value):
            super().__init__(value)
            self.sizes = []

        def read(self, size=-1):
            self.sizes.append(size)
            return super().read(size)

    source = Spy(data)
    assert sha256_stream(source, len(data)) == hashlib.sha256(data).hexdigest()
    assert len(source.sizes) >= 3
    assert all(0 < n <= HASH_CHUNK_BYTES for n in source.sizes)
    with pytest.raises(ValueError, match="limit"):
        sha256_stream(Spy(data), 100)
    with pytest.raises(ValueError):
        sha256_stream(Spy(data), -1)


def test_actual_exact_recompressed_resized_and_unrelated(tmp_path):
    for split in ("train", "val", "test"):
        (tmp_path / split).mkdir()
    original = tmp_path / "train" / "original.png"
    save_pattern(original)
    shutil.copyfile(original, tmp_path / "val" / "copy.png")
    with pattern() as im:
        with im.resize((256, 192), Image.Resampling.LANCZOS) as larger:
            larger.save(tmp_path / "test" / "resized.png")
        im.save(tmp_path / "test" / "jpeg.jpg", quality=60)
    rng = np.random.default_rng(55)
    with Image.fromarray(rng.integers(0, 256, (96, 128, 3), dtype=np.uint8)) as other:
        other.save(tmp_path / "train" / "unrelated.png")
    result = scan_dataset(tmp_path, duplicates=DuplicateConfig(leakage=True))
    assert isinstance(result, DuplicateScanResult)
    report = result.duplicates
    (group,) = report.exact_groups
    assert group.sha256 == hashlib.sha256(original.read_bytes()).hexdigest()
    assert [m.relative_path for m in group.members] == ["train/original.png", "val/copy.png"]
    assert group.duplicate_count == 1 and group.cross_split
    assert group.split_counts == {DatasetSplit.TRAIN: 1, DatasetSplit.VALIDATION: 1}
    pairs = {
        (m.left.relative_path, m.right.relative_path): m.hamming_distance
        for m in report.near_matches
    }
    assert pairs[("test/resized.png", "train/original.png")] <= 8
    assert pairs[("test/jpeg.jpg", "train/original.png")] <= 8
    assert ("train/original.png", "val/copy.png") not in pairs
    assert not any("unrelated" in p for pair in pairs for p in pair)
    assert {f.split_pair for f in report.leakage_findings} == {
        "train-validation",
        "train-test",
        "validation-test",
    }
    assert any(f.duplicate_type == "exact" for f in report.leakage_findings)
    assert any(f.duplicate_type == "near" for f in report.leakage_findings)
    assert report.summary.leakage_complete
    assert type(result).model_validate_json(result.model_dump_json()) == result


def test_phash_orientation_and_transparency():
    with pattern() as original:
        original.getexif()[274] = 6
        with original.transpose(Image.Transpose.ROTATE_270) as physical:
            physical.getexif().clear()
            first = int(perceptual_hash(original), 16)
            second = int(perceptual_hash(physical), 16)
            assert (first ^ second).bit_count() <= 2
    with (
        Image.new("RGBA", (64, 64), (255, 0, 0, 0)) as red,
        Image.new("RGBA", (64, 64), (0, 0, 255, 0)) as blue,
    ):
        assert perceptual_hash(red) == perceptual_hash(blue)


def test_direct_pairs_are_not_transitive():
    hashes = (
        synthetic_hash("train/a.png", 0),
        synthetic_hash("val/b.png", 1),
        synthetic_hash("test/c.png", 3),
    )
    config = DuplicateConfig(hamming_threshold=1, leakage=True)
    result = analyze_duplicates(hashes, config)
    assert {(m.left.relative_path, m.right.relative_path) for m in result.near_matches} == {
        ("train/a.png", "val/b.png"),
        ("test/c.png", "val/b.png"),
    }
    assert {f.split_pair for f in result.leakage_findings} == {
        "train-validation",
        "validation-test",
    }
    assert (
        analyze_duplicates(tuple(reversed(hashes)), config).model_dump_json()
        == result.model_dump_json()
    )


@pytest.mark.parametrize("radius", [0, 1, 4, 8, 63])
def test_index_matches_brute_force_oracle(radius):
    rng = random.Random(1234)
    bits = [rng.getrandbits(63) for _ in range(50)]
    bits += [bits[i] ^ (1 << i) for i in range(10)] + bits[:5]
    hashes = tuple(synthetic_hash(f"img-{i:03}.png", h) for i, h in enumerate(bits))
    expected = {
        (a.relative_path, b.relative_path, (int(a.phash, 16) ^ int(b.phash, 16)).bit_count())
        for a, b in combinations(hashes, 2)
        if (int(a.phash, 16) ^ int(b.phash, 16)).bit_count() <= radius
    }
    report = analyze_duplicates(hashes, DuplicateConfig(hamming_threshold=radius))
    actual = {
        (m.left.relative_path, m.right.relative_path, m.hamming_distance)
        for m in report.near_matches
    }
    assert report.search.complete
    assert actual == expected


def test_exact_groups_all_known_split_pairs_and_same_split():
    fixed = "a" * 64
    paths = ["test/a.png", "train/a.png", "train/b.png", "val/a.png", "misc/a.png"]
    hashes = tuple(synthetic_hash(p, 42, fixed) for p in paths)
    report = analyze_duplicates(hashes, DuplicateConfig(leakage=True))
    (group,) = report.exact_groups
    assert group.duplicate_count == 4
    assert report.near_matches == ()
    assert report.summary.unassigned_images == 1
    assert report.summary.leakage_complete is False
    assert {f.split_pair for f in report.leakage_findings} == {
        "train-validation",
        "train-test",
        "validation-test",
    }
    train_test = next(f for f in report.leakage_findings if f.split_pair == "train-test")
    assert train_test.left_paths == ("train/a.png", "train/b.png")
    assert train_test.right_paths == ("test/a.png",)
    assert train_test.sha256 == fixed
    only_train = analyze_duplicates(
        tuple(h for h in hashes if h.split == DatasetSplit.TRAIN), DuplicateConfig(leakage=True)
    )
    assert len(only_train.exact_groups) == 1 and not only_train.leakage_findings


def test_split_prefixes_nested_auto_ambiguity_and_filename():
    policy = SplitConfig(train=("custom/deep/train-set/",), validation=("holdout",))
    assert assign_split("custom/deep/train-set/images/x.png", policy).split == DatasetSplit.TRAIN
    assert assign_split("holdout/test/x.png", policy).split == DatasetSplit.VALIDATION
    assert assign_split("custom/deep/train-set-suffix/a.png", policy).split == DatasetSplit.UNKNOWN
    assert assign_split("nest/valid/images/x.png", policy).split == DatasetSplit.VALIDATION
    assert assign_split("nest/TRAIN/images/x.png", policy).split == DatasetSplit.TRAIN
    assert assign_split("train/test/x.png", policy).assignment == "ambiguous"
    assert assign_split("images/train.png", policy).assignment == "unassigned"
    assert assign_split("train/a.png", SplitConfig(auto_detect=False)).split == DatasetSplit.UNKNOWN


@pytest.mark.parametrize(
    "kwargs",
    [
        {"train": ("../outside",)},
        {"train": ("/absolute",)},
        {"train": ("C:/outside",)},
        {"train": (".",)},
        {"train": ("a",), "test": ("a/b",)},
        {"train": ("a",), "validation": ("a",)},
        {"train": ("a/b",), "validation": ("a",)},
    ],
)
def test_split_conflicts_and_invalid_prefixes(kwargs):
    with pytest.raises(ValidationError):
        SplitConfig(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"hamming_threshold": -1},
        {"hamming_threshold": 64},
        {"hamming_threshold": True},
        {"hamming_threshold": 1.5},
        {"max_matches": 0},
        {"max_comparisons": 0},
        {"max_matches": True},
        {"max_comparisons": float("inf")},
    ],
)
def test_invalid_duplicate_limits(kwargs):
    with pytest.raises(ValidationError):
        DuplicateConfig(**kwargs)


def test_search_limit_incomplete_not_silent_and_exact_unchanged():
    fixed = "b" * 64
    hashes = (
        synthetic_hash("train/a.png", 0, fixed),
        synthetic_hash("val/b.png", 0, fixed),
        synthetic_hash("test/c.png", 0),
        synthetic_hash("test/d.png", 0),
    )
    report = analyze_duplicates(hashes, DuplicateConfig(max_matches=1, leakage=True))
    assert report.search.limit_reason == "max_matches"
    assert not report.summary.search_complete
    assert not report.summary.analysis_complete
    assert len(report.near_matches) == 1
    assert len(report.exact_groups) == 1
    assert any(f.duplicate_type == "exact" for f in report.leakage_findings)
    unique = tuple(synthetic_hash(f"{i}.png", i) for i in range(10))
    limited = analyze_duplicates(unique, DuplicateConfig(max_comparisons=1))
    assert limited.search.limit_reason == "max_comparisons"
    assert limited.search.comparisons == 1


def test_exact_group_does_not_generate_quadratic_near_matches():
    digest = "c" * 64
    hashes = tuple(synthetic_hash(f"{i:05}.png", 5, digest) for i in range(1000))
    report = analyze_duplicates(hashes, DuplicateConfig(max_matches=1, max_comparisons=1))
    assert report.search.complete and report.search.comparisons == 0
    assert report.summary.redundant_files == 999
    assert not report.near_matches


def test_scalability_smoke_compares_fewer_hashes_than_all_pairs():
    rng = random.Random(101)
    hashes = tuple(synthetic_hash(f"{i:04}.png", rng.getrandbits(63)) for i in range(1000))
    report = analyze_duplicates(hashes, DuplicateConfig(hamming_threshold=2))
    assert report.search.complete
    assert report.search.comparisons < len(hashes) * (len(hashes) - 1) // 2


def test_corrupt_and_resource_limited_candidates_are_not_hashed(tmp_path):
    save_pattern(tmp_path / "valid.png")
    with Image.new("RGB", (200, 200)) as large:
        large.save(tmp_path / "large.png")
    (tmp_path / "corrupted.png").write_bytes(b"invalid")
    (tmp_path / "labels.txt").write_text("class")
    report = scan_dataset(tmp_path, max_pixels=128 * 96, duplicates=DuplicateConfig())
    assert [h.relative_path for h in report.duplicates.hashes] == ["valid.png"]
    assert report.duplicates.summary.excluded_candidates == 2
    assert not report.duplicates.summary.analysis_complete


def test_empty_and_single_image(tmp_path):
    empty = scan_dataset(tmp_path, duplicates=DuplicateConfig())
    assert not empty.duplicates.hashes and empty.duplicates.summary.search_complete
    save_pattern(tmp_path / "a.png")
    single = scan_dataset(tmp_path, duplicates=DuplicateConfig())
    assert len(single.duplicates.hashes) == 1
    assert not single.duplicates.exact_groups and not single.duplicates.near_matches


def test_both_optional_modes_preserve_prior_json_and_use_same_handle(tmp_path, monkeypatch):
    save_pattern(tmp_path / "a.png")
    base = json.loads(scan_dataset(tmp_path).model_dump_json())
    quality = json.loads(scan_dataset(tmp_path, quality=QualityConfig()).model_dump_json())
    original = Image.open
    opened = []

    def track(source, *args, **kwargs):
        opened.append(source)
        return original(source, *args, **kwargs)

    monkeypatch.setattr(Image, "open", track)
    result = scan_dataset(tmp_path, quality=QualityConfig(), duplicates=DuplicateConfig())
    assert isinstance(result, QualityDuplicateScanResult)
    data = json.loads(result.model_dump_json())
    assert {key: data[key] for key in base} == base
    assert {key: data[key] for key in quality} == quality
    assert len(opened) == 2 and opened[0] is opened[1] and opened[0].closed
    assert QualityDuplicateScanResult.model_validate_json(result.model_dump_json()) == result


def test_partial_hash_failure_keeps_exact_and_readability(tmp_path):
    pixels = np.full((80, 80), 100, np.float32)
    pixels[0, 0] = np.nan
    with Image.fromarray(pixels) as image:
        image.save(tmp_path / "invalid.tiff")
    report = scan_dataset(tmp_path, duplicates=DuplicateConfig())
    assert report.records[0].readable is True
    item = report.duplicates.hashes[0]
    assert item.sha256 == hashlib.sha256((tmp_path / "invalid.tiff").read_bytes()).hexdigest()
    assert item.phash is None and item.phash_error == "nonfinite_pixels"
    assert report.duplicates.summary.phash_failed == 1
    assert report.duplicates.summary.analysis_complete is False


def test_invalid_hash_and_distance_evidence_rejected():
    member = HashMember(relative_path="a.png")
    with pytest.raises(ValidationError):
        ImageHash(**member.model_dump(), sha256="invalid", phash="0" * 16)
    with pytest.raises(ValidationError):
        ImageHash(**member.model_dump(), sha256="a" * 64, phash="f" * 16)
    with pytest.raises(ValidationError):
        NearDuplicateMatch(
            left=member,
            right=HashMember(relative_path="b.png"),
            left_phash="0" * 16,
            right_phash="0" * 15 + "1",
            hamming_distance=0,
        )


def test_changed_file_discards_hash_evidence(tmp_path, monkeypatch):
    from visionaudit import duplicates

    candidate = tmp_path / "candidate.png"
    save_pattern(candidate)
    original = duplicates.hash_decoded_image

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        with Image.new("RGB", (32, 32), "blue") as replacement:
            replacement.save(candidate)
        return result

    monkeypatch.setattr(duplicates, "hash_decoded_image", changed)
    result = scan_dataset(tmp_path, duplicates=DuplicateConfig())
    assert result.records[0].status.value == "skipped"
    assert result.records[0].reason.value == "file_changed"
    assert not result.duplicates.hashes


def test_max_matches_exact_boundary_does_not_mark_complete_work_incomplete():
    hashes = (synthetic_hash("a.png", 0), synthetic_hash("b.png", 0))
    report = analyze_duplicates(hashes, DuplicateConfig(max_matches=1))
    assert len(report.near_matches) == 1
    assert report.search.complete


def test_report_validation_rejects_missing_group_or_leakage():
    from visionaudit.duplicate_models import DuplicateAnalysis

    hashes = (
        synthetic_hash("train/a.png", 0, "d" * 64),
        synthetic_hash("val/b.png", 0, "d" * 64),
    )
    report = analyze_duplicates(hashes, DuplicateConfig(leakage=True))
    data = report.model_dump()
    with pytest.raises(ValidationError):
        DuplicateAnalysis.model_validate(data | {"exact_groups": []})
    with pytest.raises(ValidationError):
        DuplicateAnalysis.model_validate(data | {"leakage_findings": []})


@pytest.mark.parametrize("seed", [1, 7, 19, 53, 101])
@pytest.mark.parametrize("radius", [0, 1, 2, 4, 8, 16, 32, 63])
def test_index_oracle_dense_exact_and_incomplete_hashes(seed, radius):
    """Mix clustered, random, equal pHashes and partial SHA/pHash errors."""
    rng = random.Random(seed)
    seeds = [rng.getrandbits(63) for _ in range(8)]
    values = [rng.getrandbits(63) for _ in range(12)]
    for base in seeds:
        values.extend([base, base, base ^ 1, base ^ 3, base ^ 7])
    images = []
    for i, value in enumerate(values):
        path = f"img-{i:03}.png"
        item = synthetic_hash(path, value)
        if i % 13 == 0:
            item = ImageHash(relative_path=path, phash=item.phash, sha256_error="hash_failed")
        elif i % 11 == 0:
            item = ImageHash(relative_path=path, sha256=item.sha256, phash_error="hash_failed")
        images.append(item)
    # Add actual exact duplicates of already hashed items, which must not
    # appear in the near-pair report even when the distance is zero.
    for i in (2, 3, 7):
        item = images[i]
        images.append(synthetic_hash(f"z-copy-{i:03}.png", int(item.phash, 16), item.sha256))
    images.sort(key=lambda h: h.relative_path)
    expected = set()
    for left, right in combinations(images, 2):
        if left.phash is None or right.phash is None:
            continue
        if left.sha256 is not None and left.sha256 == right.sha256:
            continue
        d = (int(left.phash, 16) ^ int(right.phash, 16)).bit_count()
        if d <= radius:
            expected.add((left.relative_path, right.relative_path, d))
    config = DuplicateConfig(hamming_threshold=radius)
    report = analyze_duplicates(tuple(images), config)
    assert report.search.complete
    assert {
        (m.left.relative_path, m.right.relative_path, m.hamming_distance)
        for m in report.near_matches
    } == expected
    assert (
        analyze_duplicates(tuple(reversed(images)), config).model_dump_json()
        == report.model_dump_json()
    )


def test_orientation_hash_equals_physically_normalized_image():
    from PIL import ImageOps

    rng = np.random.default_rng(2027)
    for i in range(21):
        with Image.fromarray(
            rng.integers(0, 256, (57 + i % 13, 93 + i % 19), dtype=np.uint8)
        ) as im:
            for orientation in range(2, 9):
                im.getexif()[274] = orientation
                with ImageOps.exif_transpose(im) as displayed:
                    assert perceptual_hash(im) == perceptual_hash(displayed)


def test_different_flat_intensities_are_heuristic_not_exact(tmp_path):
    for intensity in (0, 70, 255):
        with Image.new("L", (80, 80), intensity) as image:
            image.save(tmp_path / f"{intensity}.png")
    result = scan_dataset(tmp_path, duplicates=DuplicateConfig())
    assert not result.duplicates.exact_groups
    assert len(result.duplicates.near_matches) == 3
    assert all(m.hamming_distance == 0 for m in result.duplicates.near_matches)


def test_unexpected_sha_failure_keeps_integrity_and_other_hash(tmp_path, monkeypatch):
    from visionaudit import duplicates

    save_pattern(tmp_path / "one.png")
    save_pattern(tmp_path / "two.png")
    original = duplicates.sha256_stream
    calls = 0

    def fail_one(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TypeError("synthetic binary stream failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(duplicates, "sha256_stream", fail_one)
    result = scan_dataset(tmp_path, duplicates=DuplicateConfig())
    assert result.summary.readable == 2
    assert result.duplicates.summary.sha256_failed == 1
    assert result.duplicates.summary.phash_failed == 0
    assert result.duplicates.hashes[0].sha256_error == "hash_failed"
    assert not result.duplicates.summary.analysis_complete


def test_skipped_discovery_path_makes_coverage_incomplete(tmp_path):
    save_pattern(tmp_path / "train" / "one.png")
    (tmp_path / "train" / "link.png").symlink_to(tmp_path / "train" / "one.png")
    result = scan_dataset(tmp_path, duplicates=DuplicateConfig(leakage=True))
    assert result.summary.discovery_issues == 1
    assert result.duplicates.summary.discovery_issue_count == 1
    assert result.duplicates.search.complete
    assert not result.duplicates.summary.analysis_complete
    assert not result.duplicates.summary.leakage_complete


def test_model_rejects_forged_split_policy_and_unreached_limit():
    from visionaudit.duplicate_models import DuplicateAnalysis

    item = synthetic_hash("train/a.png", 0)
    config = DuplicateConfig()
    report = analyze_duplicates((item,), config)
    forged = item.model_copy(update={"split": DatasetSplit.TEST})
    with pytest.raises(ValidationError, match="split assignment"):
        DuplicateAnalysis.model_validate(report.model_dump() | {"hashes": [forged]})
    with pytest.raises(ValidationError, match="limit was not reached"):
        DuplicateAnalysis.model_validate(
            report.model_dump()
            | {"search": {"complete": False, "comparisons": 0, "limit_reason": "max_matches"}}
        )


def test_search_comparison_boundary_and_partial_determinism():
    two = (synthetic_hash("a.png", 0), synthetic_hash("b.png", 1))
    report = analyze_duplicates(two, DuplicateConfig(max_comparisons=1, hamming_threshold=1))
    assert report.search.complete and report.search.comparisons == 1
    hashes = tuple(synthetic_hash(f"{i}.png", i % 2) for i in range(20))
    config = DuplicateConfig(max_matches=3, hamming_threshold=1)
    result = analyze_duplicates(hashes, config)
    exhaustive = analyze_duplicates(hashes, DuplicateConfig(hamming_threshold=1))
    assert not result.search.complete
    assert result.search.limit_reason == "max_matches"
    assert set((m.left.relative_path, m.right.relative_path) for m in result.near_matches) <= set(
        (m.left.relative_path, m.right.relative_path) for m in exhaustive.near_matches
    )
    assert (
        analyze_duplicates(tuple(reversed(hashes)), config).model_dump_json()
        == result.model_dump_json()
    )
