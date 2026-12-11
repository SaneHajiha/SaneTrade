# GitHub verification for G0-E

Check that origin points to SaneHajiha/SaneTrade, that GitHub reports private visibility, and that CLI identity has the authorized repository administrative permissions. Inspect any existing branch rules before changes. Establish main from the tested source only if the repository is empty.

Require the G0-E verification status, an up-to-date branch, at least one independent approval, Code Owner review and dismissal of stale approvals. Apply the restrictions to administrators too. Keep direct pushes, force pushes and deletion disallowed by the applicable branch rule. Verify the rule through GitHub before using any PR to test merge eligibility.

Create two isolated branches from the same tested main. Add an intentional lint failure only to the negative branch. On the corrected branch use a non-operational validation change. Record both PR head SHAs, hosted Actions results and GitHub merge state. Do not merge either test PR while required checks or review are missing.

If GitHub rejects the rule on the private repository, record the response and keep the repository private. A private-repository plan that supports protected branches and an independent reviewer may be needed. An author cannot provide the required independent approval.
