# G0-E protected public repository

سیاست جاری GitHub در [ADR-027](../adr/ADR-027.md) ثبت شده است. الزام تأیید دوم و Code Owner که در پیشینهٔ این سند آمده، در ۲۲ دسامبر ۲۰۲۶ از قانون شاخه برداشته شد. آزمون‌های مستقل نرم‌افزاری و مجوز جداگانهٔ ادغام برقرارند.

G0-E verification is mandatory on main and bound to the GitHub Actions app. A direct update to main requires a PR. Administrative enforcement, no force push and no deletion are part of the observed rule. An independent Code Owner approval is also required, and the last pusher cannot satisfy it.

The negative and corrected verification PRs are non-draft. The merge API rejected both. On the negative PR the response included the failed required check, and on the corrected PR only independent approval remained. The owner is the sole observed repository collaborator. Preserve the existing review requirement and leave both probes unmerged. For future actual source changes, use a second authorized person as Code Owner or arrange for another contributor to author the PR so the owner can review independently. Any narrower exception would require a separate documented owner decision and must not weaken CI, direct-push restrictions or admin enforcement. No exception is active.

Audit every public Git branch, PR ref and CI artifact before including operational material. Broker samples, terminal account data, keys and runtime files stay outside Git. Only publish sanitized source and synthetic tests. The G0-E evidence is tied to the tested protected main revision, with later work isolated from main until reviewed.
