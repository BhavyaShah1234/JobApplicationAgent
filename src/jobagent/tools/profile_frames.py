"""Identify a compact optional social-profile button without reading its document."""
import re
from urllib.parse import urlsplit,unquote

_AUTH = re.compile(r'(?i)(?:captcha|challenge|checkpoint|verification|oauth|authwall|authorize|(?:^|/)login(?:/|$)|sign[-_]?in)')
_OPTIONAL = r'''e => {
  if(e.tagName!=='IFRAME' || e.title!=='LinkedIn Embedded Content' || !e.classList.contains('IN-widget'))return false;
  const r=e.getBoundingClientRect();
  if(r.width<=0 || r.height<=0 || r.width>600 || r.height>80)return false;
  for(let owner=e.parentElement;owner && owner!==e.ownerDocument.body;owner=owner.parentElement){
    const headings=[...owner.querySelectorAll('h1,h2,h3,h4,h5,h6,legend')];
    if(!headings.length)continue;
    if(headings.length!==1 || !/^social\s+profile\s*\(optional\)$/i.test(headings[0].textContent.trim()))return false;
    if(owner.querySelector('input[required],select[required],textarea[required],[aria-required=true]'))return false;
    return /share\s+your\s+full\s+LinkedIn\s+profile\s+in\s+addition\s+to\s+your\s+resume/i.test(owner.textContent);
  }
  return false;
}'''


def optional_social_button(frame):
    """Exclude only the known optional LinkedIn button, never sign-in or a puzzle.

    The provider's compact iframe is not an applicant questionnaire. Its parent
    explicitly offers a supplemental profile; no contents of that frame need
    reading. Unknown structures, expanded widgets and main documents remain in
    scope. A selected provider's login popup is a separate main document.
    """
    element=None
    try:
        if frame is frame.page.main_frame:return False
        url=urlsplit(frame.url)
        if _AUTH.search(unquote(url.path)):return False
        if not (url.scheme=='about' and url.path in ('blank','srcdoc')) and not (
                url.scheme=='https' and url.hostname in ('linkedin.com','www.linkedin.com')):
            return False
        element=frame.frame_element()
        return element.evaluate(_OPTIONAL) is True
    except Exception:
        return False
    finally:
        if element is not None:
            try:element.dispose()
            except Exception:pass
