import type { AuditConfig, AuditRequest, SplitConfig } from "./types.ts";

export const defaults = {
  dataset: ".", quality: true, duplicates: true, leakage: true, annotations: "none",
  statistics: true, imageDir: "images", labelDir: "labels", annotationFile: "annotations.json",
  classFile: "", coordinateSpace: "decoded", blur: "100", dark: "40", bright: "215",
  contrast: "20", minWidth: "64", minHeight: "64", minAspect: "", maxAspect: "",
  hamming: "8", maxComparisons: "2000000", maxMatches: "100000",
  maxPixels: "25000000", maxBytes: "67108864", maxAnnotationBytes: "16777216",
  train: "", validation: "", test: "", autoSplit: true, minObjects: "10", minProportion: "0.01",
};
export type Form = typeof defaults;

function relative(value: string, label: string, allowRoot = true) {
  const path = value.trim();
  if (!path || path.length > 1024 || path.startsWith("/") || /[:\\\x00-\x1f]/.test(path)
      || path.split("/").includes("..") || (!allowRoot && !path.split("/").some(x => x && x !== "."))) {
    throw new Error(label + " must be a dataset-relative path.");
  }
  return path;
}
function numeric(value: string, label: string, min: number, max: number, integer = false) {
  const number = Number(value);
  if (!value.trim() || !Number.isFinite(number) || number < min || number > max ||
      (integer && !Number.isSafeInteger(number))) {
    throw new Error(label + " must be " + (integer ? "an integer " : "") + "between " + min + " and " + max + ".");
  }
  return number;
}
function optional(value: string, label: string) {
  return value.trim() ? numeric(value, label, Number.MIN_VALUE, Number.MAX_VALUE) : null;
}
function prefixes(value: string, label: string): string[] {
  return [...new Set(value.split(",").map(x => x.trim()).filter(Boolean).map(x =>
    relative(x, label, false).split("/").filter(p => p && p !== ".").join("/")))].sort();
}

export function buildAudit(form: Form): AuditRequest {
  const config: AuditConfig = {
    max_pixels: numeric(form.maxPixels, "Pixel limit", 1, 25_000_000, true),
    max_file_bytes: numeric(form.maxBytes, "File byte limit", 1, 67_108_864, true),
  };
  if (form.quality) {
    const dark = numeric(form.dark, "Dark threshold", 0, 255);
    const bright = numeric(form.bright, "Bright threshold", 0, 255);
    if (dark >= bright) throw new Error("Dark threshold must be below bright threshold.");
    const minAspect = optional(form.minAspect, "Minimum aspect ratio");
    const maxAspect = optional(form.maxAspect, "Maximum aspect ratio");
    if (minAspect !== null && maxAspect !== null && minAspect > maxAspect) {
      throw new Error("Minimum aspect ratio must not exceed maximum aspect ratio.");
    }
    config.quality = {
      blur_threshold: numeric(form.blur, "Blur threshold", 0, Number.MAX_VALUE),
      dark_threshold: dark, bright_threshold: bright,
      contrast_threshold: numeric(form.contrast, "Contrast threshold", 0, 127.5),
      min_width: numeric(form.minWidth, "Minimum width", 1, Number.MAX_SAFE_INTEGER, true),
      min_height: numeric(form.minHeight, "Minimum height", 1, Number.MAX_SAFE_INTEGER, true),
      min_aspect_ratio: minAspect, max_aspect_ratio: maxAspect,
    };
  }
  let splits: SplitConfig = { train: [], validation: [], test: [], auto_detect: form.autoSplit };
  if (form.duplicates || form.statistics) {
    splits = {train: prefixes(form.train, "Training prefix"), validation: prefixes(form.validation, "Validation prefix"),
      test: prefixes(form.test, "Test prefix"), auto_detect: form.autoSplit};
    const groups = [splits.train, splits.validation, splits.test];
    for (let i = 0; i < groups.length; i++) for (let j = i + 1; j < groups.length; j++) {
      for (const a of groups[i]) for (const b of groups[j]) {
        if (a === b || a.startsWith(b + "/") || b.startsWith(a + "/")) {
          throw new Error("Different split prefixes must not overlap.");
        }
      }
    }
  }
  if (form.duplicates) config.duplicates = {
    hamming_threshold: numeric(form.hamming, "Hamming threshold", 0, 63, true),
    max_comparisons: numeric(form.maxComparisons, "Comparison limit", 1, 2_000_000, true),
    max_matches: numeric(form.maxMatches, "Match limit", 1, 100_000, true),
    leakage: form.leakage, splits,
  };
  if (form.annotations !== "none") {
    if (form.annotations !== "coco" && form.annotations !== "yolo") throw new Error("Invalid annotation format.");
    if (form.coordinateSpace !== "decoded" && form.coordinateSpace !== "display") throw new Error("Invalid coordinate space.");
    config.annotations = {
      format: form.annotations, image_dir: relative(form.imageDir, "Image directory"),
      max_annotation_bytes: numeric(form.maxAnnotationBytes, "Annotation byte limit", 1, 16_777_216, true),
      coordinate_space: form.coordinateSpace,
      ...(form.annotations === "yolo" ? {
        label_dir: relative(form.labelDir, "Label directory"),
        class_file: form.classFile.trim() ? relative(form.classFile, "Class file", false) : null,
      } : {annotation_file: relative(form.annotationFile, "Annotation file", false)}),
    };
  }
  if (form.statistics) config.statistics = {
    image_dir: relative(form.imageDir, "Statistics image directory"),
    splits, min_class_objects: numeric(form.minObjects, "Minimum class objects", 0, Number.MAX_SAFE_INTEGER, true),
    min_class_proportion: numeric(form.minProportion, "Minimum class proportion", 0, 1),
  };
  return { dataset_path: relative(form.dataset, "Dataset path"), config };
}
