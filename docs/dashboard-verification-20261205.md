# Dashboard acceptance and Voyager key probe — 5 December 2026 UTC

This verification uses the committed dashboard and private fixtures/state. No
portal is visited, application submitted, production job queued, or canonical
applicant/template data changed. Owner-device delivery is a separate observation
from Chrome accepting a Notification API call.

## Document approval

The owner explicitly approved the newly generated resumes and cover letters.
Step 9's bounded document acceptance is complete. The exact eight PDF/TeX pairs
(seven requested West Pharmaceutical roles plus the original Vision Engineer
regression) are hash-bound in
`outputs/verification/dashboard-closeout-20261205/owner-document-approval.json`.
This does not authorize application submission or establish universal reliability.
Release-wide verification and deployment remain separate.

## Dashboard and notifications

Claude's dashboard design and notification diagnostic implementation were
finished and handed back on 3 December. The current frontend passes 132 tests.
Real Chrome diagnostics verify permission changes without reload, generic test
alerts, Available/Away behaviour and permission withdrawal. Separate background
checks exercise native file HITL, two-page deduplication, click-to-Questions and
retirement after completion, without changing production state.

The owner initially saw no notification, then enabled notifications. A new native
HITL request in the private current-image dashboard at port 8767 was answered
`done` after 11.07 seconds. The owner explicitly confirmed: “Alert appeared;
clicked it and answered done.” This completes the previously missing owner-device
delivery and click-routing acceptance. The native request/answer and confirmation
are retained in `owner-notification-acceptance.json` under the evidence directory.

Scope: dashboard open in the background, site notification permission granted,
and Available. This is not closed-browser/mobile push; OS settings, sleeping or
throttled tabs can still delay alerts. Port 8767's permission does not grant
permission for another origin/port, including the production dashboard at 8765.

The independent keyboard recheck found a real defect that the earlier design
report missed. Calling `scrollIntoView` on the selected navigation link changed
Chrome's sequential keyboard starting point; first Tab bypassed Skip to content.
The old installed bundle fails the new real-browser regression. The fix scrolls
only the overflowing navigation container, retaining selection visibility on
phones without changing keyboard entry. The rebuilt bundle passes the regression
across all eight routes at widths 360, 768 and 1280. Initial failed reports are
retained, rather than treating a script's zero exit code as acceptance when its
JSON report contains failures.

Layout checks cover eight routes, two colour schemes and three widths (48 views).
Screen-reader software, physical touch devices, Safari/Firefox and closed-browser
push are outside this acceptance. Installed final-image results and the final
JSON reports are retained in the evidence directory; deployment is separate.

## Quick Voyager comparison

Both keys were accepted. The keys themselves are never included in reports or
commits. The additional key is stored privately in the ignored
`state/benchmarks/voyager-secondary.key`; production key routing is unchanged.

The probe uses `devstral2-123b`, temperature zero, streaming, max 64 tokens,
30-second timeout and no retries. Prompts are synthetic, short and contain no
applicant information. A 401, 403 or 429 stops further probing; no key rotation
is used to continue past a rejection. All 38 requests across the initial trial
and follow-up completed successfully with normal stop reasons and no fallback.

The initial 16-request trial showed a large batch-time difference (same key
3.87 s, split keys 1.08 s median), so a 22-request counterbalanced follow-up
controlled for whether concurrent calls share one SDK client or use two clients.
Each concurrent condition has three waves of two calls. Follow-up completions
all used 16 output tokens.

| Follow-up condition | Median first visible token | Median request completion | Median two-request batch |
|---|---:|---:|---:|
| One key, shared client | 0.520 s | 1.019 s | 1.056 s |
| One key, two clients | 0.592 s | 1.113 s | 1.139 s |
| Two keys, two clients | 0.496 s | 0.981 s | 1.001 s |

The apparent large initial gain did not reproduce: the controlled difference is
about 5% in first-token/batch latency. This small sample and observed variability
do not establish a useful key-based speedup. One key already supports the tested
two concurrent calls. There is no basis here to add key pooling to production,
claim faster document generation, or infer separate account/model rate limits.
Long prompts, sustained load and other models are not tested.

Evidence: `outputs/verification/dashboard-closeout-20261205/`, including both
Voyager result JSON files, native notification confirmation, failed and corrected
keyboard checks, frontend test logs and installed-image results. Credentials and
private access tokens must not be copied into tracked documentation.
