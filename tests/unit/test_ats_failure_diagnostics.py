"""Typed, evidenced ATS provider failures (offline fakes only: no browser, network or scan).

A disabled control or a timeout is never reported as an exhausted allowance; only the site's own wording is. Rejected
input is recorded as not sent. Diagnostics hold visible text and control state, never raw HTML, e-mails or URL queries."""
import json
import re
from types import SimpleNamespace

import pytest

from jobagent.tools import ats_providers as providers, ats_sites
from jobagent.tools.ats_accounts import AutomationBlocked


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Control:
    """One owned control or region. `enabled` may be a list consumed per poll."""

    def __init__(self, page, key, text="", count=1, visible=True, enabled=True):
        self.page, self.key, self.text = page, key, text
        self._count, self._visible, self._enabled, self.value = count, visible, enabled, ""

    first = property(lambda self: self)

    def count(self):
        return self._count

    def is_visible(self):
        return self._visible

    def is_enabled(self):
        if isinstance(self._enabled, list):
            return self._enabled.pop(0) if len(self._enabled) > 1 else self._enabled[0]
        return self._enabled

    def inner_text(self, **kw):
        return self.text() if callable(self.text) else self.text

    def click(self, **kw):
        self.page.clicks.append(self.key)

    def fill(self, value):
        self.value = value
        self.page.filled.append((self.key, value))

    def input_value(self):
        return self.value

    def set_input_files(self, path):
        self.page.uploads.append(self.key)

    def wait_for(self, **kw):
        return None

    def locator(self, selector):
        return self.page.control(f"{self.key} >> {selector}")

    def get_by_text(self, text, exact=False):
        return self.page.control(f"{self.key} >> text={text}")


class Page:
    def __init__(self, body="", url="https://site.example/dashboard/abc?token=SECRET#frag", clock=None):
        self.body, self.url, self.clock = body, url, clock or Clock()
        self.controls, self.clicks, self.filled, self.uploads, self.visited = {}, [], [], [], []

    def control(self, key, **kw):
        if key not in self.controls:
            self.controls[key] = Control(self, key, **kw)
        return self.controls[key]

    def locator(self, selector):
        if selector == "body":
            return self.control("body", text=lambda: self.body)
        return self.control(selector)

    def get_by_role(self, role, name=None, exact=False):
        return self.control(f"role={role}:{name.pattern if hasattr(name, 'pattern') else name}")

    def get_by_text(self, text, exact=False):
        return self.control(f"text={text}", count=0)

    def get_by_label(self, label, exact=False):
        return self.control(f"label={label}")

    def goto(self, url, **kw):
        self.visited.append(url)

    def wait_for_timeout(self, ms):
        self.clock.now += ms / 1000

    def wait_for_url(self, pattern, **kw):
        self.url = "https://skillsfirst.example/galleries/resumes/42"

    def screenshot(self, path, **kw):
        open(path, "wb").write(b"png")


@pytest.fixture
def evidence_root(tmp_path, monkeypatch):
    root = tmp_path / "logs" / "ats"
    monkeypatch.setattr(providers, "_diagnostics_root", lambda: root)
    return root


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(providers, "time", SimpleNamespace(monotonic=c))
    return c


START = "role=button:start scan"


def friendly_page(clock, body, start_enabled=True, start_count=1):
    page = Page(body, clock=clock)
    page.control("input[type=file]")                     # the wizard is at its first step
    page.control(START, enabled=start_enabled, count=start_count)
    return page


def run_friendly(monkeypatch, page, tmp_path):
    monkeypatch.setattr(ats_sites, "google_login", lambda *a, **kw: None)
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF")
    return ats_sites.atsfriendly(page, pdf, "Build robots in Python.")


def test_atsfriendly_explicit_zero_allowance_is_quota_and_never_clicks_start(monkeypatch, tmp_path, clock,
                                                                             evidence_root):
    page = friendly_page(clock, "Paste the job. You have 0 free scans this week.")
    with pytest.raises(AutomationBlocked) as error:
        run_friendly(monkeypatch, page, tmp_path)
    assert error.value.status == "quota_exhausted"
    assert START not in page.clicks


def test_atsfriendly_common_blocker_wording_is_checked_before_the_click(monkeypatch, tmp_path, clock, evidence_root):
    page = friendly_page(clock, "Weekly limit reached. Upgrade to continue.")
    with pytest.raises(AutomationBlocked) as error:
        run_friendly(monkeypatch, page, tmp_path)
    assert error.value.status == "quota_exhausted" and START not in page.clicks


def test_disabled_start_with_neutral_text_is_start_disabled_with_passive_evidence_not_quota(monkeypatch, tmp_path,
                                                                                          clock, evidence_root):
    page = friendly_page(clock, "Ready to scan. Contact owner@example.test for help.", start_enabled=False)
    with pytest.raises(providers.ProviderFailure) as error:
        run_friendly(monkeypatch, page, tmp_path)
    exc = error.value
    assert exc.status == "start_disabled" and "quota" not in str(exc).lower()
    assert START not in page.clicks                      # no blind 30 s click on a disabled control
    assert clock.now - 1000 < 30                         # bounded settle, not the old click timeout
    ev = exc.evidence
    assert ev["evidence_unavailable"] is False and ev["control"]["enabled"] is False
    assert ev["url"] == "https://site.example/dashboard/abc"
    folder = evidence_root / ev["path"].rsplit("/", 1)[-1]
    assert str(folder) == ev["path"]                     # one unique folder per attempt under state_dir/logs/ats
    saved = json.loads((folder / "diagnostics.json").read_text())
    dumped = json.dumps(saved)
    assert "SECRET" not in dumped and "owner@example.test" not in dumped and "<html" not in dumped
    assert saved["status"] == "start_disabled" and saved["screenshot"] == "page.png"


def test_start_control_that_enables_while_settling_is_clicked_once(clock, evidence_root):
    page = Page("Ready", clock=clock)
    start = page.control(START, enabled=[False, False, True])
    providers.click_when_enabled(page, start, "Example", settle_s=10)
    assert page.clicks == [START]


def test_absent_start_control_is_start_missing(clock, evidence_root):
    page = Page("Ready", clock=clock)
    start = page.control(START, count=0)
    with pytest.raises(providers.ProviderFailure) as error:
        providers.click_when_enabled(page, start, "Example", settle_s=2)
    assert error.value.status == "start_missing" and not page.clicks


def test_report_wait_timeout_is_typed_report_timeout_not_quota(clock, evidence_root):
    page = Page("Analyzing your resume...", clock=clock)
    submit = page.control("role=button:Get my ATS score")
    with pytest.raises(providers.ProviderFailure) as error:
        providers._wait_report(page, "ATSAlign", lambda text: "Job Match" in text, control=submit)
    exc = error.value
    assert isinstance(exc, RuntimeError) and not isinstance(exc, AutomationBlocked)
    assert exc.status == "report_timeout" and "no completed report within 120s" in str(exc)
    assert exc.context == {"timeout_s": 120} and exc.evidence["path"]


def test_settled_report_timeout_is_typed(clock, evidence_root):
    page = Page("Loading", clock=clock)
    with pytest.raises(providers.ProviderFailure) as error:
        providers._wait_settled_report(page, "SkillSyncer", lambda text: None)
    assert error.value.status == "report_timeout"


def test_evidence_that_cannot_be_saved_still_raises_the_original_status(monkeypatch, clock):
    def unwritable():
        raise PermissionError("read-only")
    monkeypatch.setattr(providers, "_diagnostics_root", unwritable)
    page = SimpleNamespace(url="https://x.example/a?b=c", wait_for_timeout=lambda ms: setattr(clock, "now", clock.now + 1),
                           locator=lambda sel: SimpleNamespace(inner_text=lambda **kw: "spinner"))
    with pytest.raises(providers.ProviderFailure) as error:
        providers._wait_report(page, "ATSAlign", lambda text: False, timeout_s=3)
    assert error.value.status == "report_timeout"
    assert error.value.evidence["evidence_unavailable"] is True and "folder" in error.value.evidence["unavailable"]


def test_complete_report_showing_zero_remaining_credits_is_still_accepted(clock, evidence_root):
    text = "Job Match 81 / 100\nAvailable scans: 0"
    assert providers._wait_report(Page(text, clock=clock), "ATSAlign", lambda t: "Job Match" in t) == text
    providers._wait_settled_report(Page(text, clock=clock), "SkillSyncer", lambda t: 81)   # returns once stable


def skillsfirst_page(clock, report="Skills Gaps:\n1. Show existing Kubernetes work.\nDownload Report"):
    page = Page("", url="https://skillsfirst.example/organizations/x", clock=clock)
    page.control('input[type="password"]:visible', count=0)
    page.control("#pjax-modal >> #filteredItemsListGpt", text=report)
    return page


def test_overlimit_skillsfirst_sends_nothing_and_records_lengths(clock, evidence_root, tmp_path):
    page = Page("")
    jd = "Requirement line about robotics.\n" * 300               # > 7,000 and no explicit overview heading
    with pytest.raises(ats_sites.SiteError) as error:
        ats_sites.skillsfirst(page, tmp_path / "r.pdf", jd)
    exc = error.value
    assert exc.status == "input_too_long" and exc.context["attempted_chars"] == len(jd.strip())
    assert exc.context["jd_original_chars"] == len(jd) and exc.context["limit"] == 7000
    assert not page.visited and not page.filled                  # rejected before the site was even opened
    sent = ats_sites._payload.last
    assert sent["sent"] is False and sent["jd_chars_sent"] == 0 and sent["rejected_before_fill"] == "input_too_long"


def test_overlimit_skillsfirst_through_observe_never_claims_the_full_jd_was_sent(tmp_path):
    jd = "x" * 7500
    result = ats_sites.observe("skillsfirst", Page(""), tmp_path / "r.pdf", jd, "", "", "fp")
    bd = result.breakdown
    assert result.score is None and bd["status"] == "input_too_long"
    assert bd["payload"]["sent"] is False and bd["payload"]["jd_chars_sent"] == 0
    assert bd["context"]["attempted_chars"] == 7500 and bd["error_type"] == "SiteError"
    assert len(bd["observations"]) == 1


def test_empty_skillsfirst_input_is_invalid_input(tmp_path):
    with pytest.raises(ats_sites.SiteError) as error:
        ats_sites.skillsfirst(Page(""), tmp_path / "r.pdf", "   \n ")
    assert error.value.status == "invalid_input"


def test_trimmed_skillsfirst_payload_records_the_accepted_text(clock, evidence_root, tmp_path):
    intro = "About the company. " * 300                           # ~5,700 chars of introduction
    overview = "JOB OVERVIEW\n" + "Build perception systems in C++.\n" * 100
    jd = intro + "\n" + overview
    assert len(jd) > 7000
    page = skillsfirst_page(clock)
    result = ats_sites.skillsfirst(page, tmp_path / "r.pdf", jd)
    filled = dict(page.filled)["#pjax-modal >> #analyze_text_field"]
    assert filled == overview.strip()
    sent = ats_sites._payload.last
    assert sent["jd_chars_sent"] == len(filled) and sent["jd_chars_total"] == len(jd)
    assert sent["readback"] is True and sent["readback_matches"] is True and sent["intro_removed"] is True
    assert result.score is None and result.breakdown["feedback_only"] is True                 # return shape kept
    assert result.breakdown["jd_submitted_chars"] == len(filled) and result.advice


def test_human_required_is_not_repeated_for_a_repeated_provider(monkeypatch):
    calls = []

    def blocked(*args):
        calls.append(1)
        raise AutomationBlocked("HireFlow: verify you are human", "human_required")
    monkeypatch.setitem(ats_sites.SITES, "hireflow", blocked)
    assert ats_sites.REPEATS["hireflow"] == 2
    result = ats_sites.observe("hireflow", None, "r.pdf", "JD", "", "", "fp")
    assert calls == [1] and result.breakdown["status"] == "human_required"
    assert {"human_required", "authentication_required", "input_too_long", "start_disabled",
            "report_timeout"} <= ats_sites.NO_RETRY_STATUS


def test_observe_keeps_status_evidence_and_safe_error_without_assuming_the_jd_was_sent(monkeypatch):
    evidence = {"status": "report_timeout", "path": "/state/logs/ats/atsalign-x", "evidence_unavailable": False}

    def timed_out(*args):
        raise providers.ProviderFailure("ATSAlign: no completed report within 120s at https://a.example/r?t=SECRET "
                                        "for owner@example.test", "report_timeout", evidence, timeout_s=120)
    monkeypatch.setitem(ats_sites.SITES, "atsalign", timed_out)
    bd = ats_sites.observe("atsalign", None, "r.pdf", "JD text", "", "", "fp").breakdown
    assert bd["status"] == "report_timeout" and bd["evidence"] == evidence and bd["context"] == {"timeout_s": 120}
    assert bd["error_type"] == "ProviderFailure" and bd["observed_at"]
    assert "SECRET" not in bd["error"] and "owner@example.test" not in bd["error"]
    assert bd["payload"]["sent"] is None and "jd_chars_sent" not in bd["payload"]


def test_plain_errors_keep_status_error():
    assert ats_sites.SiteError("parser changed").status == "error"
    assert re.fullmatch(r"https://a\.example/p", providers.safe_text("https://a.example/p?code=1#x", 100))


def test_explicit_exhausted_free_scan_message_is_quota_before_start(monkeypatch, tmp_path, clock, evidence_root):
    page = friendly_page(clock, "You have exhausted your free scans. Please Upgrade to continue scanning.",
                         start_enabled=False)
    with pytest.raises(AutomationBlocked) as error:
        run_friendly(monkeypatch, page, tmp_path)
    assert error.value.status == "quota_exhausted"
    assert START not in page.clicks
