# Step 4c: the skill graph

A persistent, versioned graph in `state/skills/` (`graph.json`, `history.jsonl`, `vectors.json`, `approved.json`, `graph.mmd`):

```
Role (data/target_roles.yaml)  -->  Duty (a kind of work)  -->  Skill (a technology)       many to many at both levels
e.g.  ML Engineer --> model training --> PyTorch, TensorFlow, HuggingFace
                  --> model deployment and hosting --> Triton Inference Server, vLLM
      Software Engineer --> databases --> PostgreSQL, MongoDB
```

Two skills are neighbours when they share a duty; edge weights count the postings that support a link.

Model categories must be one of `language`, `framework`, `database`, `cloud`, `tool`, or `method`. A build migrates blank
legacy categories to the generic `tool` default and records that fallback explicitly. A later classified observation can replace
the default. This migration preserves skill identity, ownership and edges.

**Growing it.** `jobagent skills build` reads the roles file and every saved posting (`outputs/*/*/jd.json`; the role is the queue's match,
else the first role whose title pattern fits), asks the fast model once per posting to group the posting's technologies by duty, merges
near-identical DUTY names by embedding similarity (`skills_duty_merge`), then folds duplicate duties with one extra call. Skills are
identified by name and recorded alias only: a similar technology is a different skill, because ownership follows identity. Rerunning skips postings already in the graph. Every posting the pipeline scrapes is added automatically, and a role added to
`data/target_roles.yaml` appears with no duties until `jobagent skills sync` collects postings for it (scrape only, never apply; it first
looks at the queue, then re-runs discovery over the companies already known) and their postings give it duties and skills.

**Using it.** For a posting, the skills it names lead to their duties and from there to the neighbours. A neighbour the candidate already
has (template Technical Skills, `master_profile.yaml`, GitHub repo stacks, `jobagent skills approve`) may fill spare room on a skills line
(the one-page and layout checks still decide); any other neighbour is only written to `skill_suggestions.json` and listed on the review
screen as "Suggested skills (not added)", and generated lines have such skills removed. Nothing the candidate lacks is added by the graph,
and `master_profile.yaml` is never edited (approvals live in `state/skills/approved.json`).

Commands: `skills build|sync|show [--role]|explain SKILL|suggest JOB_DIR|approve SKILL|export [--role]`. Switch and limits: `config/skills.yaml`
(`skills_use_graph`, `skills_max_neighbours`, `skills_duty_merge`, `skills_model`). A graph failure is one log line; it never stops a
run. The tests keep the graph off (`SKILLS_USE_GRAPH=false` in `tests/conftest.py`) unless a test is about it.

## Behaviour fixed after review (2026-11-16)
- **Ownership is enforced at the render**, not only in the prompt: every writer and refresh (single writer, multi-agent drafts, ATS refresh) renders
  through `tailor.apply_fill`, which removes any related skill listed for review (term, name in parentheses, `tools_for`, aliases) and drops
  a category that ends up empty; `documents` re-checks the finished resume and a violation blocks it.
- **Skills are identified by name and alias only.** Embedding similarity places duties (which carry no ownership) but never merges two
  technologies, so TensorFlow and PyTorch stay separate and owning one never makes the other "owned".
- **Concurrent runs:** the graph is read-modified-written under a file lock (`state/skills/.lock`) and saved atomically with a version taken
  from committed state; the model call happens outside the lock. A pipeline that cannot get the lock within 5 s logs it and moves on.
- **A posting read again with changed content** replaces its old support (a content fingerprint of skills, responsibilities and role).
- **The "general tooling" bucket** (skills a posting never tied to a duty) creates no neighbours.
- **`skill_suggestions.json`** carries fingerprints of the posting, graph and your skills and is rewritten every time (empty too); a stale one
  is ignored by the review screen and the guard.
- **The resume stage's cache inputs** include the graph's effect (`jobagent tailor` rebuilds after you approve a skill, the graph grows or
  you switch it off) without `--force`.
- `jobagent skills sync` exits non-zero when any scrape failed and says which roles found nothing.

## Place names are not skills (2026-11-19)
Postings often list places beside their technologies (pay-transparency sections: "NY, WA, CA"), and the first live runs showed "NY", "WA" and "Seattle" among the
review suggestions. They never reached a resume (only owned skills can), but they were noise. Now US states (names and capitalised codes), work-mode words
(remote, hybrid) and the posting's own locations are dropped when a posting is read, and `jobagent skills prune` removes the ones older builds stored.


## Generic skill labels and ownership policy (2026-11-28 review)

Generic singleton labels such as Algorithms, Frameworks, Tools and Databases are filtered at ingestion and from legacy graph suggestions. Named technologies, including .NET, C++, C#, R and Go, retain their spelling. This corrects the generic-node part of D10.

The owner-adopted 2026-11-16 rule in `5a957bb` also counts skills named in first-party experience/project prose as owned. This review does **not** withdraw that rule. The proposed explicit-lists-only replacement was not integrated. Distinguishing positive experience from negations or third-party README descriptions remains an ownership-evidence follow-up; do not claim D10 wholly resolved or infer that every prose mention proves use.


## Ownership and incremental growth hardening (2026-11-29)

Positive candidate experience/project prose remains eligible ownership evidence. The reader now extracts resume bullets, summary and project stacks rather than employer headings, URLs or comments, and parses only candidate-work fields from the master profile. Negative, aspirational and third-party descriptions stay review-only. Compound technical nouns such as deep learning and path planning remain valid; short aliases and ordinary-English technology names have separate guards. Contributor repository summaries do not establish personal use; the previously adopted explicit repository-stack policy is retained.

Incremental saved ingestion refreshes every configured role under the graph lock, including roles with no postings and role changes when the JD is unchanged. This local refresh makes no model call. Unknown new duty names must use posting vocabulary; an ungrounded name falls back to general tooling without losing the posting’s real skills. Canonical duties remain reusable. Existing graph data needs an operational rebuild before this new-ingestion guard can be claimed to have removed an old bad node.

The combined implementation gate passed 388 tests in 110.49 seconds, including graph, source-routing and real local Chrome regressions; this is not a fresh full-suite or fresh tailoring acceptance claim. Live graph operations and current portal acceptance are recorded separately in PROJECT_STATUS.md.


## Advisory company demand (Step 31, private candidate)

`jobagent skills company-context 'Company name' [--role ROLE_ID] [--json]` reads
accepted JD evidence by canonical employer and role family. It counts unique
postings and distinguishes required, preferred, duty and unspecified mentions,
retaining source quotes, URLs, capture times and acceptance hashes. Refreshes
replace each posting's current contribution without deleting observation history.
Mixed qualification wording is kept conservative rather than promoted to a
mandatory requirement.

This is a separate advisory ledger, not candidate ownership or automatic resume
reranking. It makes no model calls and never changes `approved.json` or the
profile. Incomplete extractions, unaccepted worker files and legacy cached JDs
without a fresh acceptance marker add no evidence. A missing database or ledger
returns an explicit no-evidence result without migration. CLI output limits the
number of displayed skills and sources; counts remain observational demand,
not a complete statement of hiring requirements or interview probability.

The source and caller tests pass; current-image/live acceptance is recorded in
[Step 31](31-async-execution.md). The existing Role → Duty → Skill suggestion and
ownership gates above remain independent.
