# Step 11 — Portal sign-in and registration

Before filling (step 12), the agent checks whether the employer requires an account. It uses its saved agent
email for account flows. Guest applications can proceed without signup only after the code verifies an actual
application form. For account portals it signs in first; it registers only when the portal establishes that no
account exists for that email. Password recovery requires the applicable owner authorization. An uncertain registration stops instead of automatically creating the account again.

**Current verification (2026-12-04): partial.** Historical logs show account creation and credential reuse on several Workday employers, Amazon and SuccessFactors. Lever takes direct applications and does not establish signup coverage. The retained mail audit includes completed Workday/Amazon `portal_verify` rows, but does not by itself establish the full original acceptance: three account portals, new and existing flows, used verification mail in Trash, confirmation mail untouched, and credential reuse. Current live checks are tracked separately in `PROJECT_STATUS.md` and `PORTAL_VALIDATION.md`; passing unit tests does not close that evidence gap.

Oracle Cloud and iCIMS can create a candidate profile while entering an application. A login-only screen may have no signup route. The account agent stops at application/profile actions; the application filler handles authorized intermediate profile saves with final application submission disabled. A saved profile is not evidence that the application reached review.

The observed Oracle code-only identity screen belongs to the account agent. A complete group of four to eight explicitly numbered verification-code boxes is filled one character per owned box, without relying on focus or `maxlength`. The agent checks the values and uses only that code screen's Verify/Confirm control; it avoids a second click when the page has already submitted the code. Ambiguous groups and mixed application forms do not qualify. Installed native Oracle runs now prove six-box entry, same-posting application handoff and continuation through the delayed loading shell. This establishes application access, not verified account identity or mail cleanup. Entering a code alone does not authorize mail cleanup: the existing submission and identity proof must confirm acceptance.

The code-entry repair has now reached Oracle's live application form. When the account agent stops at that form's Next action, it can report `application_ready` without claiming `signed_in`, account creation or verified mail. Both the account wrapper and application coordinator freshly check that one form owns the candidate's name/email and a document control, under the original posting's HTTPS job/application route. Generic sign-in failures, another job, talent-network forms and model claims do not qualify. The coordinator preserves the open application instead of reloading it. This continuation passes independent regression checks; its complete live filling validation is still pending.

## Run it

```bash
jobagent portal-login <posting or career-site URL>          # sign in; register only after no-account evidence
jobagent portal-login --fresh <URL>                        # forget the site's session first: a real sign-in
jobagent portal-logout <URL>                               # sign out (confirmed: the site no longer shows the account)
```

## How it works

```mermaid
flowchart TD
    URL[/"Posting or career-site URL"/] --> P{"Workday?"}
    P -- "yes" --> WD["Workday adapter<br/>Sign In > email > Create Account"]
    P -- "no" --> AG["General portal agent<br/>model picks one action per step<br/>over the visible fields (incl. iframes)"]
    WD --> S1
    AG --> G{"Actual guest application verified?"}
    G -- "yes" --> GUEST[/"No account needed; application filler continues"/]
    G -- "no" --> S1
    S1["1. Sign in first<br/>vault portal:host password,<br/>else the shared password"] --> OK{"Signed in?<br/>(matching account email and account controls<br/>with no active password or code prompt)"}
    OK -- "yes" --> DONE[/"Signed in; vault + portal notes updated"/]
    OK -- "no account" --> REG["2. Register<br/>credentials saved in the vault first;<br/>email, password, legal name, phone"]
    REG --> MAIL["3. Verification mail<br/>sender in the portal's family, sent after the action;<br/>link opened or code typed and submitted;<br/>exact used mail trashed only after corroboration"]
    MAIL --> S1
    S1 -- "CAPTCHA shown" --> H["Handed to the user in noVNC<br/>(answer 'done'); never solved by the agent"]
    H --> S1
```

## Credentials

| What | Where |
|---|---|
| Shared password for every portal (user's choice, so sign-in works the first time) | vault `portal_default` (`state/vault.enc`, encrypted) |
| Each portal: email, password used there, account / verified flags, dates | vault `portal:<host>` |
| A portal that refuses the shared password (too weak / common) gets its own strong password, saved before it's typed | `portal:<host>` (`note` says so); Amazon is one |
| Verified guest application: no account needed (not inferred from the provider name alone) | `portal:<host>` `no_account: true` |

## Rules

| Rule | Where |
|---|---|
| Sign in before registering; register only when the portal says no account exists; a used verification mail prevents duplicate registration; password recovery requires applicable owner authorization | `portal_auth.ensure_account` |
| Only fields a person would fill are filled: hidden fields (honeypots) are never listed to the model | `portal_agent.SNAPSHOT_JS` |
| The model types placeholders only: `{EMAIL}`, `{PASSWORD}`, `{ALT_PASSWORD}`, `{FIRST_NAME}`, `{LEGAL_FIRST_NAME}`, `{LAST_NAME}`, `{PHONE}`, `{CODE}`; a password only into a password field | `portal_agent.run` |
| "Signed in" requires the exact matching account email and corroborating account controls or a verified profile/application identity. A name alone, a sign-out caption alone, or a stale header beside an active password/code form does not qualify | `portal_agent.signed_in_evidence` |
| A visible CAPTCHA (also inside a portal's iframe) goes to the user; a hidden pre-loaded one doesn't; a puzzle that keeps coming back stops the run | `challenge.detect`, `portal_agent.run` |
| The same action three times stops the run with a screenshot (`state/logs/portal-stuck-<host>.png`) | `portal_agent.run` |
| Workday adapter can't find its elements (a redesigned page): the general agent takes over the same portal | `portal_auth.ensure_account` |
| Sign out: the agent opens the account menu and clicks Sign out / Log out; done when the landing page no longer shows the account (the profile page isn't revisited: a remembered browser can be signed straight back in) | `portal_auth.sign_out`, `portal_agent.run(goal="sign_out")` |
| Verification mail: sender domain in the portal's family (e.g. Workday tenants mail from myworkday.com, amazon.jobs from amazon.dev) and sent after the agent's action; used mail trashed with a `verification_log` row; nothing else is touched | `inbox.wait_for_verification`, `db.ATS_SENDER_FAMILIES` |

## Historical portal survey (`asu_contacts.csv`, top 120 companies)

This is the original discovery sample, not a current market-share count or a validation matrix. Oracle Recruiting
Cloud and Taleo are different services; their combined historical count below does not validate either service.

| Platform | Companies | Account to apply |
|---|---|---|
| Workday | 35 (Bank of America, USAA, AT&T, Intel, Micron, Wells Fargo, Adobe, ...) | yes, one per employer |
| Oracle Cloud / Taleo | 13 (BAE, JPMorgan Chase, Oracle, Goldman Sachs, Chubb, ...) | yes |
| iCIMS | 5 (General Dynamics Mission Systems, Discount Tire, Exponent, ...) | yes |
| Paylocity, SmartRecruiters, Jobvite, Avature (Cisco), ADP, BrassRing, Dayforce, Greenhouse | 1-4 each | varies |
| Company's own portal / not identifiable from search | 54 (Amazon, Meta, Verizon, IBM, Yelp, ...) | varies |

## Learned while building

- Workday: the first run did create the Adobe account, but the code read Workday's screen-reader status ("Search for
  Jobs page is loaded") as an error; an unverified account answers "wrong email or password or your account might
  be locked"; after registering, Workday returns to the sign-in choices. Symbotic's tenant needs no email
  confirmation. "Create Account" is reliably submitted with Enter in the last field.
- Oracle Cloud candidate sites have no sign-up page: "Manage profile" only finds an existing profile ("We couldn't
  find this email"); a profile is created by starting an application on a posting (Apply, email, terms, an
  emailed code), so for Oracle registration happens at the start of step 12's application flow.
- iCIMS (General Dynamics): the agent's email had no iCIMS account. The password was rejected, reset mails were
  never sent (iCIMS says "Check your email" either way), and "Continue with Google" answered that the iCIMS account must
  already be linked to Google. A new candidate's account is created by starting an application ("Apply for this job
  online", email, then a profile form with a password); the posting's `/login` page only signs in. So for iCIMS, as for
  Oracle, registration happens at the start of step 12. The agent observes persisted rejection limits and stops rather than retrying unknown credentials. Google login
  is not a general recovery route; an existing account may require prior linking. Some tenants need an owner-led
  ordinary-Chrome entry followed by an explicitly approved same-session debugging connection.
- iCIMS and Oracle Cloud show an hCaptcha puzzle after the email is submitted. A challenge may disappear or recur after an intermediate save. The controller rechecks the current page;
  a filled email or an old "done" answer does not establish that a new challenge has cleared.
- Oracle pre-loads a full-size hCaptcha frame hidden with opacity 0: only a frame that's really shown counts.
- amazon.jobs: "My career" menu shows "Sign out" even when signed out; verification mail can come from amazon.dev; the observed UI used six
  one-digit boxes. It refused the shared password as a new password; its sign-in service remembers
  the browser, so a later sign-in may skip the password.
- **Inbox date bug:** the verification wait searched `SINCE <UTC date>`, but Gmail compares its own (Pacific)
  calendar date, so every code arriving after about 5 pm Arizona time was invisible. It now searches from the day
  before and checks each message's own timestamp.
- The model often says "click Continue" but re-sends the same fill: a repeated fill becomes Enter; an entered code
  is submitted by code.
- Workday sessions can depend on session cookies (`CALYPSO_SESSION`, `PLAY_SESSION`). Persistence across commands
  depends on the tenant and browser lifecycle; step 12 therefore checks sign-in in the application session.
  Sign-in then sign-out in one session works (Adobe: open the account button, "Sign Out").
- amazon.jobs looks the same signed in or out (its menu always has "Sign out"); the model never declared itself
  signed out, so a click on a Sign out / Log out control followed by a clear landing page counts. Sign-in then
  sign-out works in two steps.

## How robust is it

| Part | Survives a redesigned page? | Proven on | Not handled |
|---|---|---|---|
| JD scrape (step 7) | Mostly: structured data, then visible text by headings, a model labels sections; vision fallback | 5 ATS families + company pages | promo / degree text sometimes labelled as duties; postings behind a sign-in |
| Workday adapter | No by itself (Workday's element ids), but falls back to the general agent | Adobe, Symbotic | |
| General agent | Reads the visible page each step; robustness depends on the model, current controls and verified outcomes | Lever, Amazon | phone / SMS checks, authenticator apps, Google/LinkedIn-only sign-in, CAPTCHAs (user in noVNC) |
| Sign out | Yes (account menu, Sign out / Log out) | Adobe (Workday), Amazon | |

Next for robustness: a test suite of about 10 portals (one per platform in `asu_contacts.csv`) with success rates
and steps per portal, and replaying a portal's last successful route from its notes before asking the model.

The general account agent's snapshot marks controls covered by another element as `BLOCKED_BY`. It also names icon
buttons using their title, image alternative text or ID when needed. This lets it close a blocking cookie notice before
trying sign-in, without accepting optional tracking cookies or treating intercepted clicks as rejected credentials.
This close-first rule is limited to cookie notices. A required account privacy/terms dialog must instead be read
and acknowledged with its own control; repeatedly closing it does not satisfy the account's required agreement.



## Combined iCIMS account observation (2026-11-29)

The normal apply/submit harness can observe an already authenticated identity after combined profile creation. This observer is deliberately restricted to employer-hosted iCIMS origins. It requires the exact employer origin, prepared vault credentials for the same email, a visible read-only/disabled matching email, candidate/profile/contact context, same-origin profile and dashboard/application navigation, a sign-out control, and no password form. Editable or hidden email, a name alone, a generic successful HTTP response and another tenant do not qualify.

Observation sets account existence and its evidence only. It does not verify the password, set a creation timestamp, reset rejection counters, clear a hold or change credentials. Sites exposing only editable identity remain unobserved until stronger proof appears. Real Chrome fixture coverage establishes these guards; a current real iCIMS observation and end-to-end acceptance remain separate pending live checks.

## Authentication guards added in December 2026

- Workday adapter selection requires the actual provider domain, rather than a matching substring in an unrelated host.
- The adapter uses the same persisted rejection and server-lockout limits as the general account agent, including activation retries. Known-account metadata and the saved account email survive failed sign-in.
- Missing or malformed legacy activation timestamps do not crash into a second authentication path. A previously verified account does not wait for old activation mail on its first failed login.
- A post-dispatch readback failure is unconfirmed, rather than permission for a generic agent to replay the action. An uncertain registration is not resubmitted with Enter or recreated on a rerun.
- The general wrapper does not count a missing email, human challenge or navigation failure as an extra wrong-password attempt. The general agent records actual credential rejections itself.
- Missing verification mail ends the run after one five-minute wait for sign-in, registration and approved recovery. A later explicit run can inspect the current state; the model cannot stack repeated five-minute waits in the same run.

These guards do not solve CAPTCHAs, lift provider restrictions, verify an unknown password or guarantee that a portal sends email. `_confirm_email` reports site acceptance separately from its logged cleanup outcome; a successful sign-in alone is not evidence that cleanup completed.


## Current success and mail-ownership checks (2026-12-03)

The general agent's model chooses visible actions; code independently verifies its terminal claims. A claimed
`no_account_needed` requires one real application form owning candidate name, an email-entry control and an application document
slot or application action. Signup, profile, newsletter, contact and explicit resume-checker forms are refused.
Real HTML `form=` ownership is respected. Unsupported form-less or shadow-owned layouts can be refused safely;
this predicate does not establish that every guest portal works. A CAPTCHA iframe by itself does not imply an
account is required, and the predicate does not inspect CAPTCHA-provider internals.

Normal sign-in proof and verification-mail cleanup are separate. A normal signed-in view requires matching
identity and corroborating controls, with no active password, one-time-code field or verification prompt in the
portal documents. Visible sign-out controls must be real controls, rather than hidden, clipped or offscreen text.
The stronger mail-cleanup check additionally binds the used code to the selected message, its request completion,
portal origin and a fresh authenticated view. A bounded deferred check can inspect the current page or model-chosen
read-only profile links; ambiguous extra POSTs or an interrupted transition leave the message untouched. An
immediately accepted code can corroborate identity only on its exact acceptance URL for the next two model
steps, ending at the next non-wait action. It is not permanent sign-in evidence.

`portal-login` exits nonzero for unconfirmed sign-in. `verified_mail=False` on a password-only successful login
is expected: it does not mean a verification message failed. Tests cover these guards, but the current full
three-portal new/existing-account, reuse and mailbox acceptance remains **partial**. The current strict-identity
Adobe Workday check signed in in 41.5 seconds without registration or an application submission. Amazon's earlier
run reached its profile but failed its terminal proof; a later observation fix exposes ordinary visible header
text to the model and still requires live verification. See the dated run records before treating that as fixed.


## Work-authorization source scope (3 December 2026, unreleased)

Application answers after sign-in are separate from account authentication. The observed wording
“Are you legally allowed to work in the US?” now routes to the saved US authorization declaration.
A declaration for one country cannot answer another or a multi-country question. Generic current
authorization also cannot answer permanent, unrestricted or any-employer rights, nor can a No to
those narrower questions answer No to ordinary current authorization. An exact owner declaration
is preserved; otherwise country and rights qualifiers must match. Citizenship, a generated mailing
address and the usual location of queued jobs are not authorization evidence. A question about an
unnamed job country remains for the owner unless its exact saved declaration exists.

The final independent routing gate passed247 cases in18.33s with no skips. Claude's separate80-case
filling/salary integration gate passed before the parent added the any-employer qualifier; the
final247-case gate includes that extension. These are frozen offline fixture checks, not evidence
that the three-provider signup/login/mail-cleanup acceptance is complete. No canonical answers
were changed. Private proof: `outputs/verification/current-image-smokes-20261203/work-authorization-focused-acceptance.json`.


The December 4 Oracle capture separates code-post transport from account proof: the selected code returned HTTP201 from the backend declared by the site, while the frontend had no same-origin POST. `8ebdc67` corrects the refusal reason (40 source checks; included in the 111-check installed `abdb84b` scope), without accepting a new receipt or consuming mail. A separate API origin still needs an explicit two-origin receipt design and independent account-identity proof. Public asset references alone are insufficient; the newer record writer binds an actual BASE API declaration for its own response classification, not for account/mail acceptance.


A fresh Oracle application exposed a separate stale-target race after its code POST: the form mounted while the account agent was inspecting the old code control. `e9029aa` bounds and pins pre-action metadata reads and discards vanished targets before receipt/code bookkeeping. The original regression fails at the real 30-second missing-control read; the corrected authentication scope passes 59 tests in 51.78 s. The `f03ef8d` image passes 75 installed authentication/writer-intent checks in 115.26 s and the subsequent native retry reaches contact filling without that crash. This does not prove that the exact race occurred again live, nor does application access establish account identity or mail cleanup. Oracle's empty-history creation flow remains incomplete.
