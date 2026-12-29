# Community and maintenance

VisionAudit audits authorized computer-vision datasets locally. OpenDatasets is
a separate metadata discovery catalog. Both can be used independently; a catalog
entry or successful audit command is not a certification of raw data quality.

## Proposed starter tasks

These are candidate contributions, not assigned issues or promises of new
modules. Check existing issues first; if no matching issue exists, discuss scope.

| Candidate | Small acceptance criteria |
| --- | --- |
| Documentation example | Explain first-frame inspection or report coverage with a tested synthetic example and no data upload. |
| Annotation documentation | Add a minimal reproducible example for an unusual supported YOLO/COCO layout; verify actual options and expected coverage. |
| Regression fixture | Reproduce a confirmed decoding, duplicate or annotation edge case using generated local data; add a regression test. |
| Accessibility review | Demonstrate one reproducible keyboard or screen-reader issue in the local dashboard and add a targeted fix/test. |

Avoid duplicating an existing feature or inventing bugs for contribution credit.
Maintain a small review queue: label genuine starter tasks only after a maintainer
has reproduced their acceptance criteria, keep unrelated changes separate, and
record evidence when closing an issue. A maintainer decides merge and release
readiness; no contributor is promised acknowledgement, authorship or a merge.

## Sustainable maintenance

Weekly: triage security reports first, then confirmed defects and small PRs;
inspect dependency audit findings and external suggestions. Monthly: review
supported environments, unresolved security/compatibility issues, docs examples
and noisy checks. Reserve larger module proposals for reviewed milestones.
Collect only public aggregate contribution counts and voluntary feedback. Do not
add tracking or require real dataset uploads. Discuss scope in public issues;
handle sensitive findings privately following [SECURITY.md](../SECURITY.md).
