"""Independent retained-slot transport and post-click human-check controls."""
import pytest
import json
from test_slot_attachment import browser,site,proof_for,PDF
from playwright.sync_api import sync_playwright

@pytest.fixture
def download_browser():
    # Trust only this offline fixture's self-signed loopback TLS endpoint.
    # No production launch flags or certificate policy are changed.
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--ignore-certificate-errors'])
        yield b
        b.close()

@pytest.mark.parametrize('held',[PDF,PDF[:-1]+b'X'])
@pytest.mark.parametrize('scheme',['http','https'])
def test_same_origin_browser_download_uses_its_own_bytes(download_browser,tmp_path,held,scheme):
    # Chromium cancels some route.fulfill downloads. An actual loopback server
    # exercises the browser Download transport without enabling external network.
    import threading,ssl,subprocess
    from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
    from test_slot_attachment import page_html
    requests=[]
    html=page_html(held=held).encode()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            requests.append(self.path)
            is_file=self.path=='/file';body=held if is_file else html
            self.send_response(200)
            self.send_header('Content-Type','application/pdf' if is_file else 'text/html')
            self.send_header('Content-Length',str(len(body)))
            if is_file:self.send_header('Content-Disposition','attachment; filename="resume.pdf"')
            self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    if scheme=='https':
        key=tmp_path/'fixture-key.pem';cert=tmp_path/'fixture-cert.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key)
        server.socket=tls.wrap_socket(server.socket,server_side=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    context=download_browser.new_context(accept_downloads=True,ignore_https_errors=True)
    page=context.new_page();page.context.jobagent_policy=lambda _:None
    resume=tmp_path/'resume.pdf';resume.write_bytes(PDF)
    proof=None
    try:
        page.goto(f'{scheme}://127.0.0.1:{server.server_port}/en/job/346620/apply/section/3')
        page.evaluate("window.mode='same-origin'")
        proof=proof_for(page,resume)
        if held==PDF:
            assert proof.prepare() is True
            assert proof.reused_existing and proof.method=='current owned attachment download bytes'
        else:
            with pytest.raises(ValueError,match='nothing was removed'):proof.prepare()
            assert not proof.reused_existing and 'bytes differ' in proof.attachment_download.failure_reason
        assert requests.count('/file')==1
        assert page.evaluate('window.removed')==0 and not page.evaluate('!!window.sent')
    finally:
        if proof:proof.close()
        context.close();server.shutdown();server.server_close();thread.join(timeout=2)


def test_a_human_check_raised_by_the_download_prevents_success(site):
    page=site.show()
    page.evaluate('''() => document.querySelector('.attachment-upload-button__download').addEventListener('click',()=>{
      const f=document.createElement('iframe');f.src='https://newassets.hcaptcha.com/captcha/v1/fixture/hcaptcha.html';
      f.title='Main content of the hCaptcha challenge';f.style='width:350px;height:350px';document.body.append(f);
    },{once:true})''')
    proof=proof_for(page,site.resume)
    try:
        with pytest.raises(ValueError,match='nothing was removed'):proof.prepare()
        assert 'human verification' in proof.attachment_download.failure_reason
        assert 'after the download' in proof.attachment_download.failure_reason
        assert not proof.reused_existing and page.evaluate('window.removed')==0 and not page.evaluate('!!window.sent')
    finally:proof.close()


def test_owned_download_bytes_do_not_need_a_local_browser_path(site,monkeypatch):
    from playwright.sync_api import Download
    def remote_path(_):raise RuntimeError('Remote connections cannot expose browser-local paths')
    monkeypatch.setattr(Download,'path',remote_path)
    page=site.show();proof=proof_for(page,site.resume)
    try:
        assert proof.prepare() is True and proof.reused_existing
        assert page.evaluate('window.removed')==0 and not page.evaluate('!!window.sent')
    finally:proof.close()


def test_failure_to_copy_the_owned_download_never_proves_reuse(site,monkeypatch):
    from playwright.sync_api import Download
    def unavailable(*_):raise RuntimeError('fixture stream unavailable')
    monkeypatch.setattr(Download,'save_as',unavailable)
    page=site.show();proof=proof_for(page,site.resume)
    try:
        with pytest.raises(ValueError,match='nothing was removed'):proof.prepare()
        assert not proof.reused_existing and not proof.verify()
        assert page.evaluate('window.removed')==0 and not page.evaluate('!!window.sent')
    finally:proof.close()
