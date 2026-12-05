"""Oracle's saved Resume / Cover Letter: a declared upload component that already holds a file and has no file input.

Reuse only: the component's own Download action must hand the browser the supplied document's exact bytes. A filename, a success
message or a parser's receipt proves nothing, and this module never presses Remove (its lifecycle is not yet verified).
"""
import hashlib
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from jobagent.tools import application_handoff
from jobagent.tools.form_scope import CONCEALED_CONTROL_JS

_HOSTS = "resume-upload-button,cover-letter-upload-button"
MAX_BYTES = 5_000_000
EXTRA_DOWNLOAD_WAIT_S = 0.7
MISMATCH = "the saved file's bytes differ from the supplied document"

# (host) => the filled slot of one declared component, or null. Every part of the shape is required; used by the page reader too.
SLOT_JS = r"""(host) => {
  const specs = {'RESUME-UPLOAD-BUTTON': ['resume', 'model:resumeUploadButtonViewModel', 'Upload Resume'],
                 'COVER-LETTER-UPLOAD-BUTTON': ['cover_letter', 'model:coverLetterUploadButtonViewModel', 'Upload Cover Letter']};
  const spec = specs[host.tagName];
  if (!spec || (host.getAttribute('params') || '').replace(/\s+/g, '') !== spec[1] ||
      host.ownerDocument.querySelectorAll(host.localName).length !== 1) return null;
  const one = (root, selector) => { const found = root.querySelectorAll(selector); return found.length === 1 ? found[0] : null; };
  const widget = one(host, '.attachment-upload-button'), box = one(host, '.attachment-upload-button__container'),
        filled = one(host, '.attachment-upload-button__filled');
  if (!widget || !box || !filled || widget.getAttribute('role') !== 'application' || !widget.contains(box) || !box.contains(filled) ||
      !widget.classList.contains('attachment-upload-button--filled') || widget.classList.contains('attachment-upload-button--required'))
    return null;
  if (host.querySelector('input,select,textarea,[contenteditable=true],.input-row--invalid,[aria-invalid=true],[aria-busy=true],' +
                         '[role=progressbar],progress,[role=alert]') ||
      [...host.querySelectorAll('[id^="file-upload-errors"]')].some(e => e.textContent.trim())) return null;
  const download = one(filled, 'button.attachment-upload-button__download'),
        remove = one(filled, 'button.attachment-upload-button__bottom-button');
  if (!download || !remove || download === remove || host.querySelectorAll('button,a,[role=button]').length !== 2 ||
      [download, remove].some(b => b.type !== 'button' || b.disabled)) return null;
  // the component's own captured bindings: a similarly styled button wired to anything else is not pressed
  const bound = (b, action) => new RegExp('(?:^|,)\\s*click:\\s*' + action + '\\s*(?:,|$)').test(b.getAttribute('data-bind') || '');
  if (!bound(download, 'downloadAttachment') || !bound(remove, 'removeFile')) return null;
  const region = host.closest('[role=region][aria-label]'), filename = download.textContent.trim();
  if (!region || !filename || /[\r\n\/\\]/.test(filename)) return null;
  return {role: spec[0], label: spec[2], filename, box, download, section: region.getAttribute('aria-label').replace(/\s+/g, ' ').trim()};
}"""


def owner(element):
    """The declared component handle, when `element` is the container of its filled slot; else None."""
    handle = element.evaluate_handle(
        "(e, hosts) => { const host = e.closest(hosts); if (!host || !e.matches('.attachment-upload-button__container')) return null;"
        " const slot = (" + SLOT_JS + ")(host); return slot && slot.box === e ? host : null; }", _HOSTS)
    found = handle.as_element()
    if found is None:
        handle.dispose()
    return found


def adapter_for(widget):
    """A reuse adapter when `widget` is a declared component with a filled slot; else None."""
    try:
        if not widget.evaluate("(e, hosts) => e.matches(hosts) && !!(" + SLOT_JS + ")(e)", _HOSTS):
            return None
    except Exception:
        return None
    return SlotAttachment(widget)


class PendingSlot:
    """Hold a declared empty Oracle upload component across replacement of its file input.

    Completion still requires the same host/document and the filled slot's own
    Download delivering the supplied bytes. A green tick or filename is insufficient.
    """
    def __init__(self, element):
        handle = element.evaluate_handle(r'''e=>{
          const host=e.closest('resume-upload-button,cover-letter-upload-button');
          const specs={'RESUME-UPLOAD-BUTTON':'model:resumeUploadButtonViewModel',
                       'COVER-LETTER-UPLOAD-BUTTON':'model:coverLetterUploadButtonViewModel'};
          if(!host||host.ownerDocument.querySelectorAll(host.localName).length!==1||
             (host.getAttribute('params')||'').replace(/\s+/g,'')!==specs[host.tagName])return null;
          const inputs=host.querySelectorAll('input,select,textarea,[contenteditable=true]');
          const box=host.querySelector('.attachment-upload-button[role=application]');
          if(inputs.length!==1||inputs[0]!==e||e.type!=='file'||e.disabled||e.name!=='attachment-upload'||
             !/^attachment-upload-\d+$/.test(e.id)||!box||!box.contains(e)||
             host.querySelector('.attachment-upload-button__filled,[aria-invalid=true],[role=alert]')||
             !host.closest('[role=region][aria-label]'))return null;
          return host;
        }''')
        self.host = handle.as_element()
        if self.host is None:
            handle.dispose()
        self.frame = self.host.owner_frame() if self.host else None
        self.document = self.frame.evaluate_handle('document') if self.frame else None
        self.address = self.frame.url if self.frame else ''
        self.adapter = None

    def verify(self, name, expected, size):
        """Verify the replacement slot within the original document and application.

        Args:
            name: Supplied document filename expected in the filled slot.
            expected: SHA-256 digest of the supplied document.
            size: Supplied document size in bytes.

        Returns:
            Whether the owned Download action delivered those exact bytes.
        """
        if not self.host or not self.frame.evaluate('([doc,host])=>document===doc&&host.isConnected', [self.document,self.host]):
            return False
        if self.frame.url != self.address and not application_handoff.same_application(self.address, self.frame.url):
            return False
        if self.adapter is None:
            self.adapter = adapter_for(self.host)
        return bool(self.adapter and self.adapter.verify(name, expected, size))

    def close(self):
        """Release the upload adapter and retained document/component handles."""
        if self.adapter:
            self.adapter.close()
        for handle in (self.document, self.host):
            if handle is not None:
                try:handle.dispose()
                except Exception:pass
        self.document = self.host = None


def filled_resume(frame) -> dict | None:
    """The one declared, filled Resume component of this document (shown or on a later step). Presence only: never a proof."""
    return frame.evaluate("() => { const found = [...document.querySelectorAll('resume-upload-button')];"
                          " const slot = found.length === 1 ? (" + SLOT_JS + ")(found[0]) : null;"
                          " return slot ? {role: slot.role, label: slot.label} : null; }")


class SlotAttachment:
    """Binds one component node in one document of one posting's application."""

    def __init__(self, widget):
        self.host = widget
        self.frame = widget.owner_frame()
        self.bound = self.frame.url
        self.document = self.frame.evaluate_handle("document")
        self.caption = widget.evaluate("e => (" + SLOT_JS + ")(e).label")
        self.refused = False
        self.failure_reason = ""

    @property
    def route(self) -> str:
        """The current address while it is still the bound application (its steps change the path), else the bound one."""
        now = self.frame.url
        return now if now == self.bound or application_handoff.same_application(self.bound, now) else self.bound

    def current_widget(self):
        """Return the original connected, declared component in its bound document, or None."""
        if (self.document is None or self.frame.url != self.route or
                not self.frame.evaluate("old => document === old", self.document)):
            return None
        return self.host if self.host.evaluate("e => e.isConnected && !!(" + SLOT_JS + ")(e)") else None

    def _state(self, name):
        """(download button handle, shown) of the bound slot holding `name`, or (None, False)."""
        host = self.current_widget()
        if host is None:
            return None, False
        handle = host.evaluate_handle("(e, name) => { const s = (" + SLOT_JS + ")(e); return s && s.filename === name ? s.download : null; }",
                                      name)
        button = handle.as_element()
        if button is None:
            handle.dispose()
            return None, False
        return button, button.is_visible()

    def owns(self, element, name) -> bool:
        """Check that an element belongs to this component's slot for the named file.

        Args:
            element: Browser element whose ownership is being checked.
            name: Expected filename in this component's filled slot.

        Returns:
            Whether the slot exists and contains the supplied element.
        """
        button, _ = self._state(name)
        if button is None:
            return False
        return bool(element.evaluate("(e, host) => e === host || host.contains(e)", self.host))

    def _refuse(self, reason: str) -> bool:
        self.refused, self.failure_reason = True, reason
        return False

    def _blocked(self) -> str:
        from jobagent.tools import challenge
        page = self.frame.page
        if policy := getattr(page.context, "jobagent_policy", None):
            policy(page)
        if challenge.detect(page) is not None:
            return "human verification is showing"
        if self.frame.locator("dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]").filter(visible=True).count():
            return "a dialog is open"
        return ""

    def _download_helper(self, popup) -> bool:
        """Only the direct child downloader in this application's exact site namespace.

        This is not an application page and may own no editable form or human
        check. Its URL never supplies the file: only its actual browser Download
        can supply bytes. A different window or namespace is left untouched.
        """
        from jobagent.tools import challenge
        try:
            page = self.frame.page
            here, there = urlsplit(self.frame.url), urlsplit(popup.url)
            namespace, separator, _ = here.path.rpartition('/job/')
            if (not separator or popup.opener() is not page or
                    (there.scheme, there.netloc, there.path, there.query, there.fragment) !=
                    (here.scheme, here.netloc, namespace+'/downloader', '', '')):
                return False
            block = challenge.detect(popup)
            # This observed helper intentionally has an empty body after it
            # sends the file. Only the detector's definite blank-body result
            # is expected here; provider frames and inspection errors refuse.
            empty_helper = bool(block and block.kind == 'unknown' and
                                block.excerpt == 'Page is blank or transitioning')
            if block is not None and not empty_helper:
                return False
            # The real downloader includes an empty, hidden Oracle chat
            # textarea/file picker. Those are inert; a form, authentication
            # control, populated control or any editable visible field is not.
            return popup.evaluate("""() => {
                const concealed = ("""+CONCEALED_CONTROL_JS+""");
                if(document.querySelector('form,[role=form]'))return false;
                const controls=[...document.querySelectorAll(
                  'input:not([type=hidden]),select,textarea,[contenteditable=true],[role=combobox]')];
                if(controls.some(e=>{
                  const r=e.getBoundingClientRect(),s=getComputedStyle(e);
                  const inactive=concealed(e)||r.width===0||r.height===0||s.opacity==='0';
                  const value=e.type==='file'?!!e.files?.length:String(e.value??e.textContent??'').trim();
                  return !inactive||value||e.type==='password'||e.getAttribute('autocomplete')==='one-time-code'||
                    e.required||e.getAttribute('aria-required')==='true'||e.getAttribute('aria-invalid')==='true'||e.hasAttribute('form');
                }))return false;
                return ![...document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]')]
                  .some(e=>{const r=e.getBoundingClientRect();return r.width&&r.height&&!concealed(e)});
            }""")
        except Exception:
            return False

    def verify(self, name, expected, size) -> bool:
        """Press the owned Download once and compare the bytes of that very download with the supplied document."""
        if self.refused:
            return False
        popups, created, downloads, listeners = [], [], [], []
        owned_sources = set()
        try:
            if why := self._blocked():
                self.failure_reason = why
                return False
            button, shown = self._state(name)
            if button is None or not shown:                    # hidden on another step: unproven now, nothing was tried
                self.failure_reason = "the saved attachment is not shown as one filled slot"
                return False
            page = self.frame.page
            owned_sources.add(page)

            def opened(popup):                    # Playwright needs a plain function, not a bound built-in
                """Remember a popup opened by the one owned Download action."""
                popups.append(popup)

            def listen(source):
                """Attach a download listener and retain it for deterministic cleanup."""
                def started(item):
                    """Associate an observed download with the page that emitted it."""
                    downloads.append((source, item))
                source.on('download', started)
                listeners.append((source, started))

            def new_page(popup):
                """Record a new page and observe downloads before its popup event arrives."""
                created.append(popup)
                listen(popup)  # context emits before popup: do not miss an immediate child download

            for source in page.context.pages:
                listen(source)
            page.context.on('page', new_page)
            page.on("popup", opened)
            try:
                button.click(timeout=5000)
                deadline = time.monotonic()+8
                while not downloads and time.monotonic() < deadline:
                    page.wait_for_timeout(100)
                if not downloads:
                    raise TimeoutError('the owned action produced no browser download')
                until = time.monotonic() + EXTRA_DOWNLOAD_WAIT_S
                while time.monotonic() < until and len(downloads) < 2:
                    page.wait_for_timeout(100)
            finally:
                page.remove_listener("popup", opened)
                page.context.remove_listener('page', new_page)
                for source, listener in listeners:
                    source.remove_listener('download', listener)
            if len(downloads) != 1:
                return self._refuse("the press did not cause exactly one download")
            source, download = downloads[0]
            helper = None
            if created or popups:
                if (len(created)!=1 or len(popups)!=1 or created[0] is not popups[0] or
                        source is not created[0] or not self._download_helper(source)):
                    return self._refuse("the download did not come from this page's own origin and owned helper")
                helper = source
                owned_sources.add(helper)
                if policy := getattr(page.context, 'jobagent_policy', None):
                    policy(helper)  # attached-browser policy may forbid ancillary windows; never bypass it
            elif source is not page:
                return self._refuse("the download belongs to another page")
            address, here = download.url, urlsplit(self.frame.url)
            target = urlsplit(address)
            own = address.startswith(f"blob:{here.scheme}://{here.netloc}/") or (
                target.scheme in ("http", "https") and (target.scheme, target.netloc) == (here.scheme, here.netloc))
            # Oracle's observed child downloader emits data:text/plain bytes.
            # Accept only that actual owned Download, never an arbitrary data
            # URL, refetch, or file inferred from the helper's mere presence.
            data = bool(helper is not None and address.startswith('data:') and
                        ',' in address and len(address) <= MAX_BYTES*4+1024)
            if not own and not data:
                return self._refuse("the download did not come from this page's own origin")
            if download.suggested_filename != name:
                return self._refuse("the download names another file")
            # save_as streams this Download's own bytes in both local and
            # attached browsers; path() is unavailable on remote connections.
            with TemporaryDirectory(prefix="jobagent-slot-download-") as folder:
                saved = Path(folder) / "attachment"
                download.save_as(str(saved))
                if saved.stat().st_size > MAX_BYTES:
                    return self._refuse("the download exceeds the size limit")
                content = saved.read_bytes()
            if len(content) != size or hashlib.sha256(content).hexdigest() != expected:
                return self._refuse(MISMATCH)
            if helper is not None:
                if not self._download_helper(helper):
                    return self._refuse('the owned downloader changed during the download')
                helper.close()  # only this action's verified, noneditable helper; preserve the application
            if why := self._blocked():            # the press itself may have raised a check or a dialog
                self.failure_reason = why + " after the download"
                return False
            after, _ = self._state(name)
            if after is None or not after.evaluate("(e, old) => e === old", button):
                return self._refuse("the attachment component changed during the download")
            self.failure_reason = ""
            return True
        except Exception as exc:
            return self._refuse("attachment download " + type(exc).__name__)
        finally:
            for source, item in downloads:
                if source not in owned_sources:
                    continue
                try:
                    item.delete()
                except Exception:
                    pass
            for popup in created:
                if self._download_helper(popup):
                    try:
                        popup.close()
                    except Exception:
                        pass

    def prepare(self, proof) -> bool:
        """Reuse the saved file when it is the supplied document; otherwise stop. Nothing is ever removed or dispatched."""
        keep = "replacing it is not yet verified, so nothing was removed"
        button, _ = self._state(proof.name)
        if button is None:
            raise ValueError(f"The saved {self.caption} is another file or no longer one filled slot; {keep}")
        if self.verify(proof.name, proof.expected, proof.size):
            proof.method, proof.reused_existing = "current owned attachment download bytes", True
            return True
        raise ValueError(f"The saved {self.caption} was not proven to be the supplied document ({self.failure_reason}); {keep}")

    def close(self):
        """Dispose of the retained document handle without changing the attachment."""
        if self.document is not None:
            try:
                self.document.dispose()
            except Exception:
                pass
        self.document = None
