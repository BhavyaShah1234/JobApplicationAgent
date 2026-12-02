"""Proof for an upload component that keeps server metadata instead of the chosen file.

Some web-component dropzones clear their native FileList on change and keep only
records such as a name and a server id. Neither a record nor a listed filename
shows what was sent, so both must be tied to the byte-checked dispatch by a
successful upload response that this frame received afterwards. Requests are only
observed: nothing is fetched, replayed or guessed.
"""
import hashlib
import json
import re

MAX_REQUESTS=60
MAX_BODY=262_144
MAX_NODES=5000
MAX_DEPTH=8
_ID_KEYS=('fileId','id')
_NAME_KEYS=('fileName','name')
_BAD_STATES={'failed','failure','error','errored','pending','processing','uploading','rejected','invalid','cancelled','canceled'}

# The input's own component: a custom element whose shadow root holds this one file input.
_OWNER_JS=r'''e=>{
    const root=e.getRootNode(),host=root?.host;
    return !!host && e.type==='file' && host.localName.includes('-') &&
        root.querySelectorAll('input[type=file]').length===1 ? host : null;
}'''

# Metadata only: file names and ids stay in memory and never reach diagnostics.
_RECORDS_JS=r'''h=>{
    const files=h.files;
    if(files==null || typeof files!=='object')return {array:false,blobs:false,records:[]};
    const list=Array.isArray(files) ? files : Array.from(files);
    const text=v=>typeof v==='string' ? v : null;
    return {array:Array.isArray(files),blobs:list.some(f=>f instanceof Blob),
        records:list.slice(0,50).map(f=>({fileId:text(f?.fileId),id:text(f?.id),fileName:text(f?.fileName),name:text(f?.name)}))};
}'''

# Every id any component already reports, so a mirrored or earlier record is never "new".
_KNOWN_IDS_JS=r'''()=>{
    const ids=[],walk=r=>{for(const h of r.querySelectorAll('*')){
        const files=h.localName.includes('-') ? h.files : null;
        if(Array.isArray(files))for(const f of files.slice(0,50))for(const v of [f?.fileId,f?.id])if(typeof v==='string')ids.push(v);
        const s=window.__jobagentRoot?.(h)||h.shadowRoot;if(s)walk(s);}};
    walk(document);return ids;
}'''

_STATE_JS=r'''(h,args)=>{
    if(!h.isConnected || h.ownerDocument!==args.doc || document!==args.doc)return {owned:false};
    const probe=args.native.isConnected && args.native.getRootNode().host===h ? args.native.getRootNode() : null;
    const root=probe || window.__jobagentRoot?.(h) || h.shadowRoot;
    if(!root)return {owned:false};
    const inputs=root.querySelectorAll('input[type=file]');
    const visible=n=>{const r=n.getBoundingClientRect(),s=getComputedStyle(n);return !!(r.width&&r.height)&&s.visibility!=='hidden'&&s.display!=='none';};
    const bad='[aria-busy=true],[aria-invalid=true],[role=alert],[role=progressbar],progress,[class*=progress i],[class*=error i],[class*=uploading i]';
    const troubled=h.matches('[aria-busy=true],[aria-invalid=true]') ||
        [...root.querySelectorAll(bad),...h.querySelectorAll(bad)].some(visible);
    const rows=[...root.querySelectorAll('li,[role=listitem]')].filter(row=>visible(row) &&
        [row,...row.querySelectorAll('*')].some(n=>!n.children.length && n.textContent.trim()===args.name && visible(n)));
    return {owned:inputs.length===1,troubled,rows:rows.length};
}'''


class ComponentUploadReceipt:
    """Observe one component-owned upload from before its dispatch until the proof is closed."""

    def __init__(self, native):
        """Bind the owning component and start observing before the file is dispatched."""
        self.native=native;self.host=None;self.document=None;self.page=None
        host=native.evaluate_handle(_OWNER_JS)
        self.host=host.as_element()
        if self.host is None:
            host.dispose();raise ValueError('The input is not the only file input of its own component')
        self.frame=native.owner_frame()
        if self.frame is None:
            self.close();raise ValueError('Upload input lost its frame')
        self.page=self.frame.page
        self.document=self.frame.evaluate_handle('document')
        self.known_ids=set(self.frame.evaluate(_KNOWN_IDS_JS))
        self.entries=[];self.overflow=False;self.other_frame_posts=0
        self.accepted_id='';self.failure_reason='no upload observed'
        for event,handler in self._listeners():self.page.on(event,handler)

    def _listeners(self):
        """Pair each observed page event with its handler."""
        return (('request',self.requested),('response',self.responded),
                ('requestfinished',self.finished),('requestfailed',self.failed))

    def requested(self, request):
        """Remember ordinary script uploads issued by this frame after the proof was bound."""
        try:
            if request.method not in ('POST','PUT') or request.resource_type not in ('xhr','fetch'):return
            if request.frame!=self.frame:
                self.other_frame_posts+=1;return
            if len(self.entries)>=MAX_REQUESTS:
                self.overflow=True;return
            self.entries.append({'request':request,'response':None,'done':False,'failed':False,'parsed':None})
        except Exception:pass

    def _entry(self, request):
        """Find the record of an observed upload request."""
        return next((x for x in self.entries if x['request']==request),None)

    def responded(self, response):
        """Retain the response of an observed upload; its body is read only during verification."""
        try:
            if entry:=self._entry(response.request):entry['response']=response
        except Exception:pass

    def finished(self, request):
        """Mark an observed upload whose response body has completely arrived."""
        try:
            if entry:=self._entry(request):entry['done']=True
        except Exception:pass

    def failed(self, request):
        """Mark an observed upload that did not complete."""
        try:
            if entry:=self._entry(request):entry['failed']=True
        except Exception:pass

    def applies(self):
        """True when this component reports metadata rather than the dispatched file itself."""
        try:
            records=self.host.evaluate(_RECORDS_JS)
            return records['array'] and not records['blobs']
        except Exception:
            return bool(self.accepted_id)  # an accepted component that vanished never falls back to weaker evidence

    def _request_kind(self, request, name, expected, size):
        """'' unrelated, 'upload' for a possible upload of this file, 'wrong' for visibly different bytes."""
        content_type=(request.headers.get('content-type') or '').strip()
        multipart=content_type.lower().startswith('multipart/form-data')
        body=request.post_data_buffer
        if body is None:return 'upload' if multipart else ''
        exact=len(body)>=size and self._contains(body,expected,size,content_type)
        if not multipart:return 'upload' if exact else ''
        parts=self._file_parts(body,content_type)
        if not parts:return ''
        ours=[data for filename,data in parts if filename==name]
        if not ours:return ''
        # Browsers may omit file bytes from the observable body (an empty part).
        if any(data and hashlib.sha256(data).hexdigest()!=expected for data in ours):return 'wrong'
        return 'upload'

    @staticmethod
    def _file_parts(body, content_type):
        """Split an observable multipart body into (filename, bytes) file parts."""
        match=re.search(r'boundary="?([^";,]+)',content_type,re.I)
        if not match:return []
        parts=[]
        for chunk in body.split(b'--'+match[1].encode('latin1')):
            head,found,data=chunk.partition(b'\r\n\r\n')
            filename=re.search(rb'filename="([^"]*)"',head)
            if found and filename:
                parts.append((filename[1].decode('utf-8','replace').replace('%22','"'),data[:-2] if data.endswith(b'\r\n') else data))
        return parts

    def _contains(self, body, expected, size, content_type):
        """True when the observable body carries exactly the supplied document."""
        if content_type.lower().startswith('multipart/form-data'):
            return any(hashlib.sha256(data).hexdigest()==expected for _,data in self._file_parts(body,content_type))
        return len(body)==size and hashlib.sha256(body).hexdigest()==expected

    @staticmethod
    def _match(payload, file_id, name):
        """Find one JSON record holding both the new id and the filename, outside any error or pending state."""
        seen=0;found={'id':False,'name':False,'record':False,'bad':False,'truncated':False}
        def unhealthy(node):
            """True when a JSON object declares an error or an unfinished state."""
            for key,value in node.items():
                label=str(key).lower()
                if label in ('error','errors','errormessage') and value:return True
                if label in ('success','ok','succeeded') and value is False:return True
                if label in ('status','state','uploadstatus') and isinstance(value,str) and value.lower() in _BAD_STATES:return True
            return False
        def walk(node,depth,bad):
            """Visit the payload within fixed node and depth bounds."""
            nonlocal seen
            seen+=1
            if seen>MAX_NODES or depth>MAX_DEPTH:
                found['truncated']=True;return
            if isinstance(node,dict):
                bad=bad or unhealthy(node)
                values=[v for v in node.values() if isinstance(v,str)]
                found['id']|=file_id in values;found['name']|=name in values
                if file_id in values and name in values:
                    found['record']=True;found['bad']|=bad
                for value in node.values():walk(value,depth+1,bad)
            elif isinstance(node,list):
                for value in node:walk(value,depth+1,bad)
        walk(payload,0,False)
        return found

    @staticmethod
    def _payload(entry):
        """Read one bounded JSON response once; False when it cannot be read."""
        if entry['parsed'] is None:
            response=entry['response'];value=False
            try:
                headers=response.headers
                length=headers.get('content-length')
                if 'json' in (headers.get('content-type') or '').lower() and not (length and int(length)>MAX_BODY):
                    body=response.body()
                    if len(body)<=MAX_BODY:value=(json.loads(body),)
            except Exception:value=False
            entry['parsed']=value
        return entry['parsed']

    def verify(self, name, expected, size):
        """Require current owned metadata and list entry, backed by one fresh successful upload response.

        Args:
            name: Filename of the byte-checked dispatched document.
            expected: SHA-256 digest of the supplied application document.
            size: Exact byte length of that document.
        """
        def refuse(reason):
            """Record why the receipt is not accepted."""
            self.failure_reason=reason;return False
        try:
            records=self.host.evaluate(_RECORDS_JS)
            named=[r for r in records['records'] if name in (r['fileName'],r['name'])]
            if len(named)!=1:return refuse('the component does not report exactly one record with this filename')
            record=named[0]
            if any(record[k] not in (None,name) for k in _NAME_KEYS):return refuse('the record names disagree')
            file_id=next((record[k] for k in _ID_KEYS if record[k]),'')
            if len(file_id)<8 or file_id==name:return refuse('the record has no usable server id')
            if file_id in self.known_ids:return refuse('the record id existed before this dispatch')
            if self.accepted_id and file_id!=self.accepted_id:return refuse('the accepted record was replaced')
            state=self.host.evaluate(_STATE_JS,{'doc':self.document,'native':self.native,'name':name})
            if not state['owned']:return refuse('the owning component or document changed')
            if state['troubled']:return refuse('the owning component shows progress or an error')
            if state['rows']!=1:return refuse('the owning component does not list this file exactly once')
            if self.overflow:return refuse('too many requests to attribute an upload')
            uploads=[]
            for entry in self.entries:
                kind=self._request_kind(entry['request'],name,expected,size)
                if kind=='wrong':return refuse('an upload carried different bytes under this filename')
                if kind:uploads.append(entry)
            if len(uploads)!=1:return refuse(f'{len(uploads)} possible uploads observed; exactly one is required')
            entry=uploads[0]
            response=entry['response']
            if entry['failed']:return refuse('the upload request failed')
            if response is None or not entry['done']:return refuse('the upload is still pending')
            if not 200<=response.status<300:return refuse('the upload response was not successful')
            payload=self._payload(entry)
            if not payload:return refuse('the upload response is not bounded readable JSON')
            match=self._match(payload[0],file_id,name)
            if match['truncated']:return refuse('the upload response is too large to check')
            if not match['record']:return refuse('no response record joins the new id to this filename')
            if match['bad']:return refuse('the response record reports an error or unfinished state')
            self.accepted_id=file_id;self.failure_reason=''
            return True
        except Exception as exc:
            return refuse('component inspection '+type(exc).__name__)

    def owns(self, element):
        """Only the single file input of the exact accepted component belongs to this receipt."""
        if not self.accepted_id:return False
        try:
            return bool(element.evaluate('''(e,args)=>{
                const root=e.getRootNode();
                return e.type==='file' && e.ownerDocument===args.doc && root.host===args.host && args.host.isConnected &&
                    root.querySelectorAll('input[type=file]').length===1;
            }''',{'doc':self.document,'host':self.host}))
        except Exception:return False

    def diagnostic(self, name):
        """Describe observed upload shapes without URLs, names, ids, headers or bodies."""
        observed=[];file_id=''
        try:
            named=[r for r in self.host.evaluate(_RECORDS_JS)['records'] if name in (r['fileName'],r['name'])]
            if len(named)==1:file_id=next((named[0][k] for k in _ID_KEYS if named[0][k]),'')
        except Exception:pass
        def bulky(entry):  # multipart or file-sized bodies first, so telemetry cannot crowd them out
            """Sort likely uploads ahead of small unrelated posts."""
            try:
                request=entry['request']
                return (not (request.headers.get('content-type') or '').lower().startswith('multipart/'),
                        len(request.post_data_buffer or b'')<1024)
            except Exception:return (True,True)
        for entry in sorted(self.entries,key=bulky)[:8]:
            try:
                request,response=entry['request'],entry['response']
                body=request.post_data_buffer
                item={'method':request.method,'request_type':(request.headers.get('content-type') or '').split(';')[0][:60],
                      'body_observable':body is not None,
                      'multipart_names_this_file':bool(body) and any(n==name for n,_ in self._file_parts(body,request.headers.get('content-type') or '')),
                      'status':response.status if response else None,'finished':entry['done'],'failed':entry['failed']}
                if response:
                    item['response_type']=(response.headers.get('content-type') or '').split(';')[0][:60]
                    if file_id and entry['done'] and (payload:=self._payload(entry)):
                        match=self._match(payload[0],file_id,name)
                        item.update({'response_has_current_id':match['id'],'response_has_filename':match['name'],
                                     'response_same_record':match['record']})
                observed.append(item)
            except Exception:pass
        return {'accepted':bool(self.accepted_id),'failure_reason':self.failure_reason,'same_frame_posts':len(self.entries),
                'other_frame_posts':self.other_frame_posts,'observed':observed}

    def close(self):
        """Remove request observers and release the retained component and document handles."""
        if self.page is not None:
            for event,handler in self._listeners():
                try:self.page.remove_listener(event,handler)
                except Exception:pass
            self.page=None
        for handle in (self.host,self.document):
            if handle is not None:
                try:handle.dispose()
                except Exception:pass
        self.host=None;self.document=None
        if hasattr(self,'entries'):self.entries=[]
