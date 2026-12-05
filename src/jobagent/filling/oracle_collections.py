"""Source-backed collection policies used by the normal Oracle application flow.

All entry, validation and ownership checks use the same writer as Education and
Experience. No HTTP replay, framework-state access or application submission.
"""
import re

from . import oracle_record_controller as C
from . import oracle_record_writer as W
from . import oracle_education_create as A
from . import oracle_experience_writer as X
from jobagent.tools import oracle_validation


class _EducationCreate(A._Create):
    finish = X._CreateExperience.finish

    def __init__(self, *args):
        super().__init__(*args)
        self.saved_validations = []

    def foreign(self):
        """Return requests not covered by a completed saved-record validation."""
        return [r for r in super().foreign() if not any(r is old for old in self.saved_validations)]


class _EducationAppend(A._Append, _EducationCreate):
    pass


class _EducationInspect(_EducationAppend):
    append_missing = False


class _Skill(W._Write):
    entity, title, variant = "skills", "Skills", "skills"
    keys = {role: key for key, role in C.EDITOR_KEYS["skills"].items()}
    order = ("name", "years")
    save_items = re.compile(r"/hcmRestApi/resources/(?:latest|\d{1,3}(?:\.\d{1,3}){1,4})/recruitingCECandidateSkillItems(/[^/]+)?")
    items_kind, validation_kind = "skill_items", "skill_validation"
    classify_validation = staticmethod(oracle_validation.classify_skill)

    def latest(self, records):
        """Return None because skill records have no most-recent ordering."""
        return None

    def could_be(self, card, record, others):
        """Match a saved skill caption to this record's sourced name."""
        return C._same(card[1], record["name"])

    def wanted(self, record, source_record, latest):
        """Return the sourced skill name and optional years for field entry."""
        return {role: record[role].value for role in self.order}

    def changes(self, differences, wanted, operation, invalid):
        """Select all desired roles for a forced or invalid save, otherwise differences."""
        return set(wanted) if operation == "force_save" or invalid else {d["role"] for d in differences}


class _SkillCreate(_EducationCreate, _Skill):
    def new_roles(self, record):
        """Require the skill name when recognizing an empty new editor."""
        return {"name"}


class _SkillAppend(A._Append, _SkillCreate):
    pass


class _SkillInspect(_SkillAppend):
    append_missing = False


def prepare_skills(facts):
    """Collect sourced skill IDs and report source problems before UI work.

    Args:
        facts: Compiled candidate facts containing owner or resume skill lists.

    Returns:
        Sorted record IDs, source problems, and empty question/latest metadata.
    """
    records, problems = C.source_records(facts, "skills")
    return {"records": sorted(records), "questions": [], "problems": problems, "latest": None}


def policy(entity):
    """Select the guarded writer and collection operations for an entity.

    Args:
        entity: Supported collection name, either education or skills.

    Returns:
        Writer class and bound prepare, create, append, and inspect operations.

    Raises:
        ValueError: The entity has no supported collection policy.
    """
    if entity == "education":
        writer, prepare = W._Write, W.prepare
        creator, appender, inspector = _EducationCreate, _EducationAppend, _EducationInspect
    elif entity == "skills":
        writer, prepare = _Skill, prepare_skills
        creator, appender, inspector = _SkillCreate, _SkillAppend, _SkillInspect
    else:
        raise ValueError("unsupported Oracle collection")

    def operation(factory, append):
        """Bind a creator class and append mode to the common operation signature."""
        def run(page, facts, *, posting, source_record, intent_path, timeout_s=8):
            """Run the selected collection transaction with its source preparer.

            Args:
                page: Live browser page holding the application.
                facts: Compiled candidate facts used to identify the record.
                posting: Requested posting URL that bounds the application.
                source_record: ID of the sourced record being checked or added.
                intent_path: Durable Add-intent path, or None for inspection.
                timeout_s: Bound for browser and response waits.

            Returns:
                The guarded operation's state and verification report.
            """
            return A._run(page, facts, posting=posting, source_record=source_record, intent_path=intent_path,
                          timeout_s=timeout_s, append=append, creator_type=factory, source_preparer=prepare)
        return run

    def inspect(page, facts, *, posting, timeout_s=8):
        """Inspect all sourced records without adding missing entries.

        Args:
            page: Live application page.
            facts: Compiled candidate facts for the selected collection.
            posting: Requested posting URL that bounds the application.
            timeout_s: Bound for browser and response waits.

        Returns:
            A needs-source report or the collection inspection result.
        """
        ready = prepare(facts)
        if not ready["records"]:
            return {"state": "needs_source", "reason": "no source records"}
        return operation(inspector, True)(page, facts, posting=posting,
                   source_record=ready["records"][0], intent_path=None, timeout_s=timeout_s)

    return {"writer": writer, "repair": creator, "prepare": prepare, "create": operation(creator, False),
            "append": operation(appender, True), "inspect": inspect}


def fill_missing(page, facts, *, entity, posting, intent_dir, timeout_s=8, recover_refused=False):
    """Fill and verify a supported collection through its guarded policy.

    Args:
        page: Live application page.
        facts: Compiled candidate facts supplying collection records.
        entity: Education or skills policy to use.
        posting: Requested posting URL that bounds the application.
        intent_dir: Directory for durable per-record Add intents.
        timeout_s: Bound for browser and response waits.
        recover_refused: Allow the existing single-retry path for a refused Add.

    Returns:
        Per-record outcomes and the final closed-record verification state.
    """
    return X.fill_missing(page, facts, posting=posting, intent_dir=intent_dir,
                          timeout_s=timeout_s, _policy=policy(entity), recover_refused=recover_refused)
