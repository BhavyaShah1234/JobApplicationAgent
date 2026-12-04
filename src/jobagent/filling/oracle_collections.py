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
        return None

    def could_be(self, card, record, others):
        return C._same(card[1], record["name"])

    def wanted(self, record, source_record, latest):
        return {role: record[role].value for role in self.order}

    def changes(self, differences, wanted, operation, invalid):
        return set(wanted) if operation == "force_save" or invalid else {d["role"] for d in differences}


class _SkillCreate(_EducationCreate, _Skill):
    def new_roles(self, record):
        return {"name"}


class _SkillAppend(A._Append, _SkillCreate):
    pass


class _SkillInspect(_SkillAppend):
    append_missing = False


def prepare_skills(facts):
    records, problems = C.source_records(facts, "skills")
    return {"records": sorted(records), "questions": [], "problems": problems, "latest": None}


def policy(entity):
    if entity == "education":
        writer, prepare = W._Write, W.prepare
        creator, appender, inspector = _EducationCreate, _EducationAppend, _EducationInspect
    elif entity == "skills":
        writer, prepare = _Skill, prepare_skills
        creator, appender, inspector = _SkillCreate, _SkillAppend, _SkillInspect
    else:
        raise ValueError("unsupported Oracle collection")

    def operation(factory, append):
        def run(page, facts, *, posting, source_record, intent_path, timeout_s=8):
            return A._run(page, facts, posting=posting, source_record=source_record, intent_path=intent_path,
                          timeout_s=timeout_s, append=append, creator_type=factory, source_preparer=prepare)
        return run

    def inspect(page, facts, *, posting, timeout_s=8):
        ready = prepare(facts)
        if not ready["records"]:
            return {"state": "needs_source", "reason": "no source records"}
        return operation(inspector, True)(page, facts, posting=posting,
                   source_record=ready["records"][0], intent_path=None, timeout_s=timeout_s)

    return {"writer": writer, "repair": creator, "prepare": prepare, "create": operation(creator, False),
            "append": operation(appender, True), "inspect": inspect}


def fill_missing(page, facts, *, entity, posting, intent_dir, timeout_s=8, recover_refused=False):
    return X.fill_missing(page, facts, posting=posting, intent_dir=intent_dir,
                          timeout_s=timeout_s, _policy=policy(entity), recover_refused=recover_refused)
