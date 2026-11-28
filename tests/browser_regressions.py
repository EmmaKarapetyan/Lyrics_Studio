"""Browser regression tests using ChromeDriver's HTTP API (Python standard library only).

Run: python tests/browser_regressions.py --driver PATH_TO_CHROMEDRIVER [--chrome PATH]
The server adds test exports to app.js in memory; production source has no test hooks.
"""
import argparse
import base64
import functools
import http.server
import io
import json
from pathlib import Path
import subprocess
import threading
import time
import urllib.request
import wave

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / 'tests' / '.artifacts'
EXPORTS = '''
export const qa = {
  state: () => JSON.parse(JSON.stringify({blocks, style, manualDraft, manualSelected, savedMediaName, lyrics: lyrics.value, selected})),
  reset: (cues, options = {}) => {
    projectRevision++;
    blocks = sanitizeBlocks(cues); selected = blocks.length ? 0 : -1;
    lyrics.value = options.lyrics ?? cues.map(b => b.text).join('\\n');
    manualDraft = sanitizeBlocks(options.manualDraft || []); savedMediaName = options.mediaName ?? ''; undoStack.length = 0; redoStack.length = 0;
    applyStyle(options.style || DEFAULT_STYLE); selectionOverride = -1; renderManualDraft(); renderAll();
  },
  fmt, loadMedia, sanitizeBlocks, renderAll, renderPreview, setZoom, setActiveTab, moveLine,
  snapshot, undo, redo, autosave, startTapAlong, finishTapAlong, unloadMedia, STORAGE_KEY, sessionStore,
  selectBlock, renderManualDraft, waitForFonts, loadFFmpeg, getMediaBounds, captionReferenceHeight,
  pauseAutosaveTimer: () => clearInterval(autosaveTimer),
  simulateTap: () => { const b = blocks[0]; b.start = 1; b.end = 4.9; tap.pending.delete(0); tap.touched.add(b.id); tap.position = 1; },
  deferAI: () => { const original = loadAligner; let resolve; loadAligner = () => new Promise(r => resolve=r); return () => { loadAligner=original; resolve(); }; },
  deferConverter: () => { const original = loadFFmpeg; loadFFmpeg = () => new Promise(() => {}); return () => {loadFFmpeg=original;}; },
  captureExport: (acceptClipping = true) => { const original = downloadFile; let result; const observer = new MutationObserver(() => { if (acceptClipping && document.getElementById('exportReview').open) document.getElementById('exportAsIs').click(); }); observer.observe(document.getElementById('exportReview'), {attributes:true,attributeFilter:['open']}); downloadFile = (blob,name,type) => { if(type==='video/mp4')result={blob,name}; else original(blob,name,type); }; return {get:()=>result,restore:()=>{observer.disconnect();downloadFile=original;}}; },
  recordCanvasVideo, drawCaptions, waitForMedia, editingLayouts
};
'''

class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_POST(self):
        data = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        (ARTIFACTS / Path(self.path).name).write_bytes(data)
        self.send_response(200);self.end_headers()
    def do_GET(self):
        if self.path.split('?')[0] == '/app.js':
            data = ((ROOT / 'app.js').read_text(encoding='utf-8') + EXPORTS).encode()
            self.send_response(200); self.send_header('Content-Type', 'text/javascript; charset=utf-8')
            self.end_headers(); self.wfile.write(data)
        elif self.path == '/fixture.wav':
            buffer = io.BytesIO()
            with wave.open(buffer, 'wb') as audio:
                audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
                audio.writeframes(b'\0\0' * 12 * 8000)
            self.send_response(200); self.send_header('Content-Type', 'audio/wav'); self.end_headers(); self.wfile.write(buffer.getvalue())
        else: super().do_GET()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--driver', required=True); parser.add_argument('--chrome', default=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    parser.add_argument('--mp4', action='store_true', help='Also download FFmpeg WASM and test full MP4 conversion')
    args = parser.parse_args()
    ARTIFACTS.mkdir(exist_ok=True)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    driver = subprocess.Popen([args.driver, '--port=9517'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    session = None
    def request(method, route, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request('http://127.0.0.1:9517' + route, data=data, method=method, headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=180) as response: result = json.load(response)['value']
        except urllib.error.HTTPError as err: raise RuntimeError(err.read().decode()) from err
        if isinstance(result, dict) and 'error' in result: raise RuntimeError(result)
        return result
    def js(script, async_=False):
        return request('POST', f'/session/{session}/execute/' + ('async' if async_ else 'sync'), {'script': script, 'args': []})
    def keys(selector, value):
        element = request('POST', f'/session/{session}/element', {'using':'css selector','value':selector})['element-6066-11e4-a52e-4f735466cecf']
        request('POST', f'/session/{session}/element/{element}/value', {'text':value})
    def test(name, script):
        result = js('const done = arguments[arguments.length-1]; (async () => { const {qa} = await import("/app.js"); const assert = (ok, text) => {if (!ok) throw Error(text)}; ' + script + '\n})().then(() => done({ok:true}), e => done({ok:false,error:e.stack}));', True)
        print(('PASS ' if result['ok'] else 'FAIL ') + name, flush=True)
        if not result['ok']: raise AssertionError(result['error'])
    try:
        for _ in range(50):
            try: request('GET', '/status'); break
            except Exception: time.sleep(.2)
        capabilities = {'browserName': 'chrome', 'goog:chromeOptions': {'binary': args.chrome, 'args': ['--headless=new', '--no-sandbox', '--window-size=1500,1050', '--autoplay-policy=no-user-gesture-required', '--user-data-dir=' + str(ARTIFACTS / 'chrome-profile')],
                         'prefs': {'download.default_directory': str(ARTIFACTS)}}, 'goog:loggingPrefs': {'browser': 'ALL'}}
        session = request('POST', '/session', {'capabilities': {'alwaysMatch': capabilities}})['sessionId']
        request('POST', f'/session/{session}/timeouts', {'script': 120000})
        request('POST', f'/session/{session}/url', {'url': f'http://127.0.0.1:{server.server_port}/'})
        test('startup and media loading', '''
          const video = document.getElementById('video');
          const bytes = await (await fetch('/fixture.wav')).arrayBuffer();
          await qa.loadMedia(new File([bytes], 'fixture.wav', {type:'audio/wav'}));
          await qa.waitForMedia(video, 'loadedmetadata', () => video.readyState >= 1);
          assert(video.duration === 12, 'fixture duration');
          assert(document.getElementById('styleX'), 'global controls exist');
        ''')
        test('FRESH01 failed replacement preserves source, position, filename and export readiness', '''
          const video=document.getElementById('video');qa.reset([{text:'Keep',start:0,end:2}]);video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          const src=video.src,state=qa.state(),duration=video.duration;
          assert(await qa.loadMedia(new File(['corrupt'],'invalid.mp4',{type:'video/mp4'}))===false,'invalid source accepted');
          assert(video.src===src&&video.duration===duration&&video.currentTime===1&&JSON.stringify(qa.state())===JSON.stringify(state),'failed replacement changed working state');
          await video.play();video.pause();assert(video.readyState>=2,'old source no longer playable');
          const canvas=document.createElement('canvas');canvas.width=64;canvas.height=36;const result=await qa.recordCanvasVideo(canvas,canvas.getContext('2d'),64,36,new AbortController().signal);assert(result.blob.size>32,'old source no longer exportable');
          await qa.autosave(true);
          const bytes=await(await fetch('/fixture.wav')).arrayBuffer();assert(await qa.loadMedia(new File([bytes],'valid-C.wav',{type:'audio/wav'}))===true,'valid replacement rejected');await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);assert(qa.state().savedMediaName==='valid-C.wav'&&video.src!==src,'valid C not committed');
          qa.unloadMedia();qa.reset([{text:'Zero A',start:0,end:2},{text:'Zero B',start:0,end:2}],{mediaName:''});assert(await qa.loadMedia(new File(['bad'],'empty-invalid.mp4',{type:'video/mp4'}))===false&&qa.state().savedMediaName==='','empty failure saved filename');
          qa.renderPreview();assert(!document.querySelector('.subtitle-overlay')&&!document.getElementById('emptyStage').classList.contains('hidden'),'empty preview obstructed');
          await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);qa.renderPreview();assert(document.querySelectorAll('.subtitle-overlay').length===2,'reattachment lost simultaneous captions');
        ''')
        for restored_start in [0,2]:
            test('FRESH02 prepare restored overlapping cues', "qa.reset([{text:'Restore A',start:"+str(restored_start)+",end:4},{text:'Restore B',start:"+str(restored_start)+",end:4}],{mediaName:'fixture.wav'});await qa.loadMedia(new File(['bad'],'rejected-B.mp4',{type:'video/mp4'}));await qa.autosave(true);")
            request('POST',f'/session/{session}/refresh',{})
            test('FRESH02 actual reload hides captions until media is ready', '''
              const video=document.getElementById('video');assert(qa.state().blocks.length===2&&qa.state().savedMediaName==='fixture.wav','restore lost cues or expected source');assert(!document.querySelector('.subtitle-overlay')&&!document.getElementById('emptyStage').classList.contains('hidden'),'restored captions obscure media prompt');
              const bytes=await(await fetch('/fixture.wav')).arrayBuffer();await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);video.currentTime=qa.state().blocks[0].start;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();assert(document.querySelectorAll('.subtitle-overlay').length===2,'reattachment did not restore both captions');
            ''')
        test('LS26 shorter source lists cut and omitted cues, excludes exact boundary, preserves timings', '''
          const video=document.getElementById('video'),bytes=await(await fetch('/fixture.wav')).arrayBuffer(),short=bytes.slice(0,44+3200),header=new DataView(short);header.setUint32(4,short.byteLength-8,true);header.setUint32(40,short.byteLength-44,true);
          await qa.loadMedia(new File([short],'short.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);assert(Math.abs(video.duration-.2)<.001,'short fixture');
          qa.reset([{text:'Cut',start:0,end:1},{text:'Omitted',start:1,end:2},{text:'Exact',start:0,end:.2}],{style:{size:20,y:50}});const before=qa.state();
          const job=document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});for(let i=0;i<100&&!document.getElementById('exportReview').open;i++)await new Promise(r=>setTimeout(r,20));const list=document.getElementById('exportClippingList');assert(list.children.length===2&&list.textContent.includes('cut short')&&list.textContent.includes('omitted')&&!list.textContent.includes('Exact'),'timing review did not distinguish boundary and missing lines');document.getElementById('cancelExportReview').click();await job;assert(JSON.stringify(qa.state())===JSON.stringify(before),'review altered saved cues');
          await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);const restore=qa.deferConverter(),normal=document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});for(let i=0;i<100&&!document.getElementById('status').textContent.includes('Loading the MP4 converter');i++)await new Promise(r=>setTimeout(r,20));assert(!document.getElementById('exportReview').open,'reattaching intended source retained timing warning');document.getElementById('cancelExport').click();await normal;restore();
        ''')
        test('LS26 compact panel keeps size/width resets independent and local sliders scoped', '''
          qa.reset([{text:'Custom',start:0,end:1,size:43,width:40,font:'kelvinch'},{text:'Other',start:0,end:1,width:65}],{style:{width:80}});qa.setActiveTab('selected');assert(!document.querySelector('#inspector .more-style').open,'More style starts expanded');
          for(const id of ['resetCueSize','resetCueWidth'])assert(!document.getElementById(id).closest('label'),'reset placed inside input label');
          document.getElementById('resetCueWidth').click();assert(qa.state().blocks[0].width===undefined&&qa.state().blocks[0].size===43,'width reset changed size');qa.undo();document.getElementById('resetCueSize').click();assert(qa.state().blocks[0].size===undefined&&qa.state().blocks[0].width===40,'size reset changed width');qa.undo();
          const x=document.getElementById('posX');assert(x.type==='range'&&document.getElementById('posY').type==='range','position sliders replaced');x.value=55;x.dispatchEvent(new Event('input',{bubbles:true}));assert(qa.state().blocks[0].x===55&&qa.state().style.x===50,'local slider moved global anchor');
        ''')
        test('Mockup buttons retain geometry and enable only meaningful property resets', '''
          qa.reset([{text:'Mockup',start:0,end:2,width:60,size:45},{text:'Other',start:0,end:2,width:80,size:36}],{style:{width:80,size:36,y:50}});qa.setActiveTab('selected');
          const ids=['editSize','editWidth','resetCueSize','resetCueWidth'];const rects=()=>ids.map(id=>{const r=document.getElementById(id).getBoundingClientRect();return [r.x,r.y,r.width,r.height]});const before=rects();
          for(const [input,button] of [['editSize','resetCueSize'],['editWidth','resetCueWidth'],['editStart','setStart'],['editEnd','setEnd']]){const a=document.getElementById(input).getBoundingClientRect(),b=document.getElementById(button).getBoundingClientRect();assert(Math.abs(a.y+a.height/2-b.y-b.height/2)<.1,'button not vertically centered: '+button);}
          for(const id of ['resetCueSize','resetCueWidth'])assert(!document.getElementById(id).disabled&&getComputedStyle(document.getElementById(id)).display!=='none','custom reset unavailable');
          document.getElementById('resetCueWidth').click();assert(qa.state().blocks[0].width===undefined&&qa.state().blocks[0].size===45&&document.getElementById('resetCueWidth').disabled&&!document.getElementById('resetCueSize').disabled,'width reset state wrong');assert(JSON.stringify(rects())===JSON.stringify(before),'width reset shifted controls');
          document.getElementById('resetCueSize').click();assert(qa.state().blocks[0].size===undefined&&document.getElementById('resetCueSize').disabled,'size reset state wrong');assert(JSON.stringify(rects())===JSON.stringify(before),'size reset shifted controls');
          qa.undo();assert(!document.getElementById('resetCueSize').disabled&&document.getElementById('resetCueWidth').disabled,'Undo did not update reset states');qa.redo();assert(document.getElementById('resetCueSize').disabled,'Redo did not update reset state');
          qa.selectBlock(1,false);assert(document.getElementById('resetCueSize').disabled&&document.getElementById('resetCueWidth').disabled,'equal local values should disable resets');
          qa.setActiveTab('style');const input=document.getElementById('styleWidth');input.value=90;input.dispatchEvent(new Event('input',{bubbles:true}));qa.setActiveTab('selected');assert(document.getElementById('editWidth').value==='90'&&document.getElementById('resetCueWidth').disabled,'global change did not refresh state');
        ''')
        test('Position sync setup', '''
          qa.reset([{text:'Position sync',start:0,end:4}],{style:{x:50,y:50}});qa.setActiveTab('style');document.getElementById('styleYNumber').focus();
        ''')
        keys('#styleYNumber','\ue009a\ue00063\ue004')
        test('Y numeric blur synchronizes slider and readout immediately', '''
          assert(document.getElementById('styleY').value==='63'&&qa.state().style.y===63&&document.getElementById('globalPositionReadout').textContent.includes('63.0%'),'Y numeric left stale slider');document.getElementById('styleY').focus();
        ''')
        keys('#styleY','\ue014')
        test('Y arrow steps from typed position', '''
          assert(Math.abs(qa.state().style.y-63.1)<.001&&document.getElementById('styleYNumber').value==='63.1','Y arrow jumped');document.getElementById('styleXNumber').focus();
        ''')
        keys('#styleXNumber','\ue009a\ue00067\ue004')
        test('X numeric blur synchronizes slider immediately', '''
          assert(document.getElementById('styleX').value==='67'&&qa.state().style.x===67,'X numeric left stale slider');document.getElementById('styleX').focus();
        ''')
        keys('#styleX','\ue014')
        test('X arrow, Undo and Redo keep all controls synchronized', '''
          assert(Math.abs(qa.state().style.x-67.1)<.001,'X arrow jumped');qa.undo();assert(document.getElementById('styleX').value===String(qa.state().style.x)&&document.getElementById('styleXNumber').value===String(qa.state().style.x),'Undo left stale controls');qa.redo();assert(document.getElementById('styleX').value==='67.1'&&document.getElementById('styleXNumber').value==='67.1','Redo left stale controls');
        ''')
        test('Simplified panels show effective typography and separate reset actions', '''
          qa.reset([{text:'Selected',start:0,end:2,font:'kelvinch',weight:800,italic:true,width:60,size:45}],{style:{font:'webstart',weight:400,italic:false,width:80,size:36}});qa.setActiveTab('selected');const more=document.querySelector('#inspector .more-style');more.open=true;
          for(const id of ['cueFont','cueWeight','cueItalic'])assert(![...document.getElementById(id).options].some(o=>o.textContent==='Use global'),'placeholder still offered');
          const weight=document.getElementById('cueWeight');weight.value='600';weight.dispatchEvent(new Event('change',{bubbles:true}));assert(!document.querySelector('[data-reset-property="weight"]').disabled,'reset state waited for font loading');
          for(const [key,id,expected] of [['font','cueFont','webstart'],['weight','cueWeight','400'],['italic','cueItalic','false']]){document.querySelector('[data-reset-property="'+key+'"]').click();assert(document.getElementById(id).value===expected&&document.querySelector('[data-reset-property="'+key+'"]').disabled,'reset did not display effective '+key);}
          const reset=document.getElementById('useGlobal'),del=document.getElementById('deleteSelected');assert(reset.closest('.editor-footer')&&reset.getBoundingClientRect().left<del.getBoundingClientRect().left,'footer actions misplaced');reset.click();assert(qa.state().blocks[0].size===undefined&&qa.state().blocks[0].width===undefined,'Reset did not reset local style');qa.undo();assert(qa.state().blocks[0].size===45&&qa.state().blocks[0].width===60,'Reset undo failed');
          qa.setActiveTab('style');for(const id of ['applyFontAll','applyWeightAll','applySizeAll'])assert(getComputedStyle(document.getElementById(id)).display==='none','obsolete apply action visible');const center=document.getElementById('centerGlobalPosition');assert(center.closest('.position-footer')&&document.getElementById('globalPositionReadout').closest('.position-footer'),'position footer not grouped');
        ''')
        test('Apply all restores current global style without changing text timings or lanes', '''
          qa.reset([{text:'Custom',start:0,end:2,font:'kelvinch',weight:400,italic:true,size:45,width:60,x:35,y:55},{text:'Inherited',start:0,end:2}],{style:{font:'webstart',weight:800,italic:false,size:36,width:80,x:50,y:86},manualDraft:[{text:'Draft',start:0,end:2,width:30,size:55}]});qa.setActiveTab('style');const before=qa.state();assert(!document.getElementById('applyAllStyle').disabled,'Apply all unavailable without global edit');document.getElementById('applyAllStyle').click();const after=qa.state();assert(JSON.stringify(after.style)===JSON.stringify(before.style),'Apply all changed global choices');
          for(const group of ['blocks','manualDraft'])for(let i=0;i<after[group].length;i++){for(const key of Object.keys(before.style))assert(after[group][i][key]===undefined,'local override survived '+key);for(const key of ['id','text','start','end','lane'])assert(after[group][i][key]===before[group][i][key],'Apply all changed '+key);}
          assert(document.getElementById('applyAllStyle').disabled,'Apply all should disable when every line inherits');qa.undo();assert(JSON.stringify(qa.state())===JSON.stringify(before),'Apply all Undo did not restore overrides');qa.redo();assert(JSON.stringify(qa.state())===JSON.stringify(after),'Apply all Redo failed');
          qa.undo();const input=document.getElementById('styleWidth');input.value=90;input.dispatchEvent(new Event('input',{bubbles:true}));assert(qa.state().style.width===90&&qa.state().blocks.every(cue=>cue.width===undefined)&&qa.state().blocks[0].size===45,'global edit did not apply immediately or changed unrelated properties');
          assert(['applyFontAll','applyWeightAll','applySizeAll'].every(id=>getComputedStyle(document.getElementById(id)).display==='none'),'individual Apply actions returned');
        ''')
        test('LS28 width menu reapplies unchanged global width only and returns focus', '''
          qa.reset([{text:'Custom',start:0,end:2,width:40,size:45,font:'kelvinch',x:35,y:55},{text:'Other',start:0,end:2,width:65}],{style:{width:100,size:36},manualDraft:[{text:'Draft',start:0,end:2,width:25,size:60}]});qa.setActiveTab('style');const before=qa.state();document.getElementById('styleWidth').scrollIntoView({behavior:'instant',block:'center'});document.getElementById('globalWidthActions').click();await new Promise(r=>setTimeout(r,30));assert(document.getElementById('globalWidthMenu').matches(':popover-open')&&document.activeElement.id==='applyWidthAll','width menu not accessible');document.getElementById('applyWidthAll').click();const after=qa.state();assert(after.style.width===100&&after.blocks.every(cue=>cue.width===undefined)&&after.manualDraft[0].width===undefined,'bulk width not reapplied');
          for(const group of ['blocks','manualDraft'])for(let i=0;i<before[group].length;i++){const a={...before[group][i]},b={...after[group][i]};delete a.width;delete b.width;assert(JSON.stringify(a)===JSON.stringify(b),'width action changed unrelated property');}assert(!document.getElementById('globalWidthMenu').matches(':popover-open')&&document.activeElement.id==='globalWidthActions','menu did not close and return focus');qa.undo();assert(JSON.stringify(qa.state())===JSON.stringify(before),'width-menu Undo failed');qa.redo();assert(qa.state().blocks[0].size===45&&qa.state().blocks[0].width===undefined,'width-menu Redo changed size');
          document.getElementById('globalWidthActions').click();document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));assert(!document.getElementById('globalWidthMenu').matches(':popover-open'),'Escape did not close menu');
        ''')
        test('LS27 prepare wheel chaining across all tabs', '''
          qa.reset(Array.from({length:30},(_,i)=>({text:'Scroll caption '+i,start:i*.3,end:i*.3+.2})));assert(getComputedStyle(document.querySelector('.tab-panel-body')).overscrollBehaviorY==='auto','vertical scroll containment remains');
        ''')
        for wheel_tab in ['selected','style','edit','list']:
            for wheel_direction in [1,-1]:
                point=js("const scroller=document.querySelector('.tab-panel-body');document.getElementById('tab-"+wheel_tab+"').click();const more=document.querySelector('.tab-content.active > .more-style')||document.querySelector('.tab-content.active .more-style');if(more)more.open=true;const card=document.querySelector('.right-panel');card.scrollIntoView({behavior:'instant',block:'center'});scroller.scrollTop="+('scroller.scrollHeight' if wheel_direction==1 else '0')+";const r=scroller.getBoundingClientRect();return {x:r.left+5,y:Math.min(innerHeight-60,Math.max(60,r.top+r.height/2)),page:scrollY,max:document.documentElement.scrollHeight-innerHeight}")
                time.sleep(.1)
                point=js("const scroller=document.querySelector('.tab-panel-body');scroller.scrollTop="+('scroller.scrollHeight' if wheel_direction==1 else '0')+";const r=scroller.getBoundingClientRect();return {x:r.left+5,y:Math.min(innerHeight-60,Math.max(60,r.top+r.height/2)),page:scrollY,max:document.documentElement.scrollHeight-innerHeight}")
                request('POST',f'/session/{session}/goog/cdp/execute',{'cmd':'Input.dispatchMouseEvent','params':{'type':'mouseMoved','x':point['x'],'y':point['y']}})
                request('POST',f'/session/{session}/actions',{'actions':[{'type':'wheel','id':'qa-wheel','actions':[{'type':'scroll','x':round(point['x']),'y':round(point['y']),'deltaX':0,'deltaY':wheel_direction*140,'duration':120}]}]})
                time.sleep(.3)
                moved=js('return scrollY')
                assert moved>point['page'] if wheel_direction==1 else moved<point['page'],('wheel did not chain',wheel_tab,wheel_direction,point,moved,js("const el=document.elementFromPoint("+str(point['x'])+","+str(point['y'])+");const s=document.querySelector('.tab-panel-body');return {hit:el?.className,top:s.scrollTop,max:s.scrollHeight-s.clientHeight,behavior:getComputedStyle(s).overscrollBehaviorY}"))
        test('LS27 a fitting tab scrolls the page directly', '''
          qa.reset([{text:'Short',start:0,end:2}]);qa.setActiveTab('list');const scroller=document.querySelector('.tab-panel-body');assert(scroller.scrollHeight<=scroller.clientHeight+1,'fixture tab should fit');document.querySelector('.right-panel').scrollIntoView({behavior:'instant',block:'center'});
        ''')
        point=js("const r=document.querySelector('.tab-panel-body').getBoundingClientRect();return {x:r.left+5,y:Math.min(innerHeight-60,r.top+r.height/2),page:scrollY}")
        request('POST',f'/session/{session}/goog/cdp/execute',{'cmd':'Input.dispatchMouseEvent','params':{'type':'mouseWheel','x':point['x'],'y':point['y'],'deltaX':0,'deltaY':120}});time.sleep(.3)
        assert js('return scrollY')>point['page'],'fitting tab trapped page scroll'
        point=js("const r=document.querySelector('.tab-panel-body').getBoundingClientRect();return {x:r.left+5,y:Math.min(innerHeight-60,Math.max(60,r.top+r.height/2)),page:scrollY}")
        request('POST',f'/session/{session}/actions',{'actions':[{'type':'wheel','id':'qa-wheel','actions':[{'type':'scroll','x':round(point['x']),'y':round(point['y']),'deltaX':0,'deltaY':-120,'duration':120}]}]});time.sleep(.3)
        assert js('return scrollY')<point['page'],'fitting tab trapped upward scroll'
        test('LS27 prepare native internal scrolling', '''
          qa.setActiveTab('style');document.querySelector('#stylePanel > .more-style').open=true;document.getElementById('armenianFontSamples').open=true;await new Promise(r=>setTimeout(r,100));document.querySelector('.right-panel').scrollIntoView({behavior:'instant',block:'center'});document.querySelector('.tab-panel-body').scrollTop=0;
        ''')
        point=js("const s=document.querySelector('.tab-panel-body'),r=s.getBoundingClientRect();return {x:r.left+5,y:Math.min(innerHeight-60,Math.max(60,r.top+r.height/2)),page:scrollY,max:s.scrollHeight-s.clientHeight}")
        assert point['max']>100,'internal scroll fixture should overflow'
        request('POST',f'/session/{session}/actions',{'actions':[{'type':'wheel','id':'qa-wheel','actions':[{'type':'scroll','x':round(point['x']),'y':round(point['y']),'deltaX':0,'deltaY':100,'duration':120}]}]});time.sleep(.3)
        assert js("return document.querySelector('.tab-panel-body').scrollTop")>0 and abs(js('return scrollY')-point['page'])<1,'wheel did not scroll inside panel first'
        test('LS27 prepare nested textarea scroll', '''
          qa.reset([{text:Array.from({length:60},(_,i)=>'Long text '+i).join(String.fromCharCode(10)),start:0,end:2}]);qa.setActiveTab('selected');document.querySelector('.right-panel').scrollIntoView({behavior:'instant',block:'center'});document.querySelector('.tab-panel-body').scrollTop=0;document.getElementById('editText').scrollTop=0;
        ''')
        point=js("const r=document.getElementById('editText').getBoundingClientRect();return {x:r.left+20,y:r.top+20,page:scrollY}")
        request('POST',f'/session/{session}/actions',{'actions':[{'type':'wheel','id':'qa-wheel','actions':[{'type':'scroll','x':round(point['x']),'y':round(point['y']),'deltaX':0,'deltaY':100,'duration':120}]}]});time.sleep(.3)
        assert js("return document.getElementById('editText').scrollTop")>0 and abs(js('return scrollY')-point['page'])<1,'textarea wheel was intercepted by page handoff'
        test('319-LS13 239, 240, 241 and 300 short split cues commit at their generated precision', '''
          for(const count of [239,240,241,300]){
            qa.reset([],{lyrics:Array.from({length:count},(_,i)=>'QA cue '+(i+1)).join(String.fromCharCode(10))});
            document.getElementById('manualTiming').click();const draft=qa.state().manualDraft;
            assert(draft.length===count&&draft[0].start===0&&draft.at(-1).end===12&&draft.every(b=>b.end>b.start),'invalid generated split '+count);
            const displayed=document.querySelector('[data-manual-end="0"]');assert(Number(displayed.value)===draft[0].end,'draft display loses generated precision');
            document.getElementById('manualNext').click();const committed=qa.state();
            assert(committed.blocks.length===count&&!committed.manualDraft.length,'Next rejected generated short cues '+count);
            assert(committed.blocks.every((b,i)=>b.start===draft[i].start&&b.end===draft[i].end),'Next stretched or rounded generated times '+count);
          }
          const before=qa.state().blocks;for(let i=0;i<5;i++)document.getElementById('addBlock').click();
          assert(qa.state().blocks.length===305&&qa.state().blocks.slice(0,300).every((b,i)=>b.id===before[i].id&&b.start===before[i].start&&b.end===before[i].end),'manual insertion hit a count cap or moved existing cues');
          await qa.autosave(true);
        ''')
        request('POST',f'/session/{session}/refresh',{})
        test('319-LS13 short cues and extra inserted lines survive actual reload', '''
          assert(qa.state().blocks.length===305&&qa.state().blocks.slice(0,300).every(b=>b.end>b.start&&b.end-b.start<.041),'reload lost short or extra cues');
          const bytes=await (await fetch('/fixture.wav')).arrayBuffer(),video=document.getElementById('video');await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadedmetadata',()=>video.readyState>=1);
          qa.reset([],{lyrics:Array.from({length:300},(_,i)=>'QA cue '+(i+1)).join(String.fromCharCode(10))});document.getElementById('manualTiming').click();
          const row=document.querySelector('[data-manual-row="100"]');row.click();const end=row.querySelector('[data-manual-end]');end.value='4.1';end.dispatchEvent(new Event('input',{bubbles:true}));
          const prefix=qa.state().manualDraft.slice(0,101);document.getElementById('refreshManualTiming').click();const resplit=qa.state().manualDraft;
          assert(JSON.stringify(resplit.slice(0,101))===JSON.stringify(prefix)&&resplit[101].start===4.1&&resplit.at(-1).end===12&&resplit.every(b=>b.end>b.start),'re-split stretched short cues or changed earlier timings');
          const start=document.querySelector('[data-manual-start="0"]');start.value='bad';start.dispatchEvent(new Event('input',{bubbles:true}));const bad=qa.state().manualDraft;
          document.getElementById('manualNext').click();assert(!qa.state().blocks.length&&JSON.stringify(qa.state().manualDraft)===JSON.stringify(bad)&&document.getElementById('status').textContent.includes('Line 1: enter numeric'),'invalid draft was mutated or got a misleading error');
          start.value='0';start.dispatchEvent(new Event('input',{bubbles:true}));document.getElementById('manualNext').click();assert(qa.state().blocks.length===300,'valid re-split draft was rejected');
          const short=bytes.slice(0,44+4*8000*2),header=new DataView(short);header.setUint32(4,short.byteLength-8,true);header.setUint32(40,short.byteLength-44,true);
          await qa.loadMedia(new File([short],'four-seconds.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadedmetadata',()=>video.readyState>=1);assert(video.duration===4,'4-second fixture failed');
          for(const count of [80,81]){qa.reset([],{lyrics:Array.from({length:count},(_,i)=>'Short '+i).join(String.fromCharCode(10))});document.getElementById('manualTiming').click();document.getElementById('manualNext').click();assert(qa.state().blocks.length===count&&qa.state().blocks.at(-1).end===4,'duration-specific threshold remains');}
          await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));await qa.waitForMedia(video,'loadedmetadata',()=>video.readyState>=1);
          window.scrollTo({top:0,behavior:'instant'});
        ''')
        test('LS-01/16 saved timings, position bounds and legacy migration', '''
          qa.reset([{text:'Saved', start:40.65,end:40.9,x:95,y:5}]);
          const b = qa.state().blocks[0];
          assert(b.start===40.65 && b.end===40.9 && b.x===95 && b.y===5, 'canonical values changed');
          assert(b.id && b.lane===0, 'stable identity/lane migration');
          const copy = qa.sanitizeBlocks(JSON.parse(JSON.stringify([b])))[0];
          assert(JSON.stringify(copy)===JSON.stringify(b), 'round trip drift');
        ''')
        test('R1 adjacent lanes, vertical/horizontal dragging, collisions, undo and zoom', '''
          qa.reset([{text:'Alpha',start:0,end:4},{text:'Beta',start:4,end:8},{text:'Gamma',start:8,end:12}]);
          const original = qa.state().blocks;
          assert(original.every(b => b.lane===0), 'touching cues must share initial lane');
          qa.setZoom(100);
          assert(qa.state().blocks.every(b=>b.lane===0), 'zoom moved lanes');
          const clip = document.querySelector('.clip[data-index="0"]'), r=clip.getBoundingClientRect();
          clip.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:r.left+20,clientY:r.top+15,pointerId:1}));
          const tracks=document.getElementById('tracks');
          tracks.dispatchEvent(new PointerEvent('pointermove',{clientX:r.left+20,clientY:r.top+57,pointerId:1}));
          tracks.dispatchEvent(new PointerEvent('pointerup',{pointerId:1}));
          let after=qa.state().blocks;
          assert(after[0].lane===1 && after[0].start===0, 'vertical drag changed time or failed');
          assert(JSON.stringify(after.slice(1))===JSON.stringify(original.slice(1)), 'untouched cues moved');
          qa.undo(); assert(qa.state().blocks[0].lane===0,'undo lane'); qa.redo();
          const c=document.querySelector('.clip[data-index="0"]'), q=c.getBoundingClientRect();
          c.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:q.left+20,clientY:q.top+15,pointerId:2}));
          tracks.dispatchEvent(new PointerEvent('pointermove',{clientX:q.left+20+4.39*tracks.getBoundingClientRect().width/12,clientY:q.top+15,pointerId:2,altKey:true}));
          tracks.dispatchEvent(new PointerEvent('pointerup',{pointerId:2}));
          after=qa.state().blocks; assert(Math.abs(after[0].start-4.39)<.02 && after[0].lane===1,'horizontal overlap drag');
          const d=document.querySelector('.clip[data-index="0"]'), z=d.getBoundingClientRect();
          d.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:z.left+20,clientY:z.top+15,pointerId:3}));
          tracks.dispatchEvent(new PointerEvent('pointermove',{clientX:z.left+20,clientY:z.top-27,pointerId:3}));
          assert(document.querySelector('.clip.collision'),'no collision preview');
          tracks.dispatchEvent(new PointerEvent('pointerup',{pointerId:3}));
          assert(qa.state().blocks[0].lane===1,'collision was not rejected');
        ''')
        test('R2 overlapping English/Armenian captions and shared canvas layout', '''
          qa.reset([{text:'Beta',start:4,end:8},{text:'Հայերեն Alpha',start:4.39,end:8.39}]);
          const video=document.getElementById('video'); video.currentTime=5;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking); qa.renderPreview();
          const nodes=[...document.querySelectorAll('#overlay .subtitle-overlay')];
          assert(nodes.length===2,'not all simultaneous captions visible');
          assert(nodes[0].style.top===nodes[1].style.top,'intentional overlap displaced');
          const {captionLayouts}=await import('/caption-layout.js');
          const canvas=document.createElement('canvas'); const ctx=canvas.getContext('2d');
          const bounds=document.getElementById('videoWrap').getBoundingClientRect();
          const layouts=captionLayouts(ctx,qa.state().blocks,qa.state().style,bounds.width,bounds.height);
          assert(layouts.length===2 && layouts[0].y===layouts[1].y,'canvas overlap displaced');
          video.currentTime=4.2; await qa.waitForMedia(video,'seeked',()=>!video.seeking); qa.renderPreview();
          assert(document.querySelectorAll('#overlay .subtitle-overlay').length===1,'half-open boundary');
        ''')
        test('LS-04/05 project import, blank lyrics, filename, undo and redo', '''
          qa.reset([{text:'A',start:0,end:4}],{lyrics:'A lyrics',mediaName:'A.wav'});
          const json={blocks:[{text:'B',start:4.65,end:4.9,x:95,y:5}], lyrics:'',mediaName:'B.wav'};
          await document.getElementById('projectFile').onchange({target:{files:[{text:async()=>JSON.stringify(json)}],value:''}});
          assert(qa.state().lyrics==='' && qa.state().savedMediaName==='B.wav','blank/import metadata');
          qa.undo(); assert(qa.state().lyrics==='A lyrics' && qa.state().savedMediaName==='A.wav','incomplete undo');
          qa.redo(); assert(qa.state().lyrics==='' && qa.state().savedMediaName==='B.wav','incomplete redo');
        ''')
        test('LS-04 line reorder restores lyrics with cue state', '''
          qa.reset([{text:'Alpha',start:0,end:4},{text:'Beta',start:4,end:8}]);
          qa.moveLine(0,1); assert(qa.state().lyrics==='Beta\\nAlpha','reorder did not sync');
          qa.undo(); assert(qa.state().lyrics==='Alpha\\nBeta' && qa.state().blocks[0].text==='Alpha','undo reorder');
          qa.redo(); assert(qa.state().lyrics==='Beta\\nAlpha','redo reorder');
        ''')
        test('LS-15 draft save and autosave', '''
          qa.reset([],{lyrics:'One\\nTwo'}); document.getElementById('manualTiming').click();
          const field=document.querySelector('[data-manual-text="0"]');
          field.value='QA DRAFT ONLY';field.dispatchEvent(new Event('input',{bubbles:true}));await qa.autosave();
          const saved=JSON.parse(localStorage.getItem('lyricsStudio.session.v1'));
          assert(saved.manualDraft[0].text==='QA DRAFT ONLY','autosave dropped draft');
          document.getElementById('saveProject').click();
        ''')
        # A real navigation verifies restoration, not just serialization.
        request('POST', f'/session/{session}/refresh', {})
        test('LS-15 draft restored after reload', '''
          assert(qa.state().manualDraft[0].text==='QA DRAFT ONLY','reload dropped draft');
          assert(document.querySelector('[data-manual-text="0"]').value==='QA DRAFT ONLY','draft editor not restored');
          const bytes=await(await fetch('/fixture.wav')).arrayBuffer();await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));
          await qa.waitForMedia(document.getElementById('video'),'loadedmetadata',()=>document.getElementById('video').readyState>=1);
        ''')
        test('R3 global inheritance, cue override, drag and undo', '''
          qa.reset([{text:'One',start:0,end:4},{text:'Override',start:0,end:4,x:75,y:30}]);
          const video=document.getElementById('video');video.currentTime=1;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.setActiveTab('style');qa.renderPreview();
          const input=document.getElementById('styleX');input.value=35;input.dispatchEvent(new Event('input',{bubbles:true}));
          assert(qa.state().style.x===35 && qa.state().blocks[0].x===undefined && qa.state().blocks[1].x===undefined&&qa.state().blocks[1].y===30,'global X did not replace only X');
          const layer=document.getElementById('overlay'), node=document.getElementById('globalPositionHandle'), r=node.getBoundingClientRect();
          node.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:r.left+5,clientY:r.top+5,pointerId:6}));
          layer.dispatchEvent(new PointerEvent('pointermove',{clientX:r.left+35,clientY:r.top+20,pointerId:6}));
          layer.dispatchEvent(new PointerEvent('pointerup',{pointerId:6}));
          assert(qa.state().style.x>35 && qa.state().blocks[1].x===undefined&&qa.state().blocks[1].y===undefined,'global drag did not replace coordinates');
          qa.undo();assert(qa.state().style.x===35,'drag not one undo');
          document.getElementById('styleFont').value='serif'; document.getElementById('styleFont').dispatchEvent(new Event('change',{bubbles:true}));
          await document.fonts.ready; assert(qa.state().style.font==='serif','font selection');
        ''')
        test('LS-14 tap stop preserves untouched cue times', '''
          qa.reset([{text:'One',start:.55,end:2.08},{text:'Two',start:4.56,end:6.13},{text:'Three',start:8.6,end:10.04}]);
          const before=qa.state().blocks.slice(1);qa.startTapAlong();qa.simulateTap();qa.finishTapAlong(false);
          assert(JSON.stringify(qa.state().blocks.slice(1))===JSON.stringify(before),'untapped cues changed');
        ''')
        test('LS-06 script coverage and LS-10 minute rounding', '''
          const {tokenizeLines}=await import('/align.js');
          const result=tokenizeLines(['Hello','Հայերեն','Привет','こんにちは','English 日本語','مرحبا','Ελληνικά']);
          assert(result.ranges.slice(0,3).every(Boolean),'supported scripts missing');
          assert(result.unsupported.slice(3).every(Boolean),'unsupported scripts not flagged');
          assert(qa.fmt(59.999)==='01:00.00','minute rollover');
        ''')
        test('104-LS09 EOF offers an explicit readable ending cue without changing existing lines', '''
          qa.reset([{text:'Existing end',start:8,end:12,lane:0}]);const before=qa.state().blocks;
          const video=document.getElementById('video');video.currentTime=12;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();
          assert(JSON.stringify(qa.state().blocks)===JSON.stringify(before),'EOF silently created a cue');
          assert(!document.getElementById('addLineNotice').classList.contains('hidden')&&document.getElementById('addLineNotice').textContent.includes('No line was added'),'EOF explanation missing');
          assert(document.getElementById('addEndingLine').textContent.includes('2.00 s'),'ending duration is unclear');
          document.getElementById('addEndingLine').click();
          const b=qa.state().blocks.at(-1);assert(b.start===10&&b.end===12&&b.lane===1,'ending cue not readable or collides');
          assert(JSON.stringify(qa.state().blocks[0])===JSON.stringify(before[0]),'existing cue moved to make room');
          qa.undo();assert(JSON.stringify(qa.state().blocks)===JSON.stringify(before),'ending cue is not undoable');
          document.getElementById('addBlock').click();document.getElementById('cancelAddLine').click();assert(qa.state().blocks.length===1,'cancel added a cue');
          document.getElementById('addBlock').click();document.getElementById('moveForNewLine').click();await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          assert(video.currentTime===10&&qa.state().blocks.length===1,'move earlier changed cues');
          video.currentTime=11.95;await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();
          assert(qa.state().blocks.length===1&&document.getElementById('addLineNotice').textContent.includes('0.05 s'),'near-EOF silently added a short cue');
          qa.reset([]);document.getElementById('addEndingLine').click();assert(!qa.state().blocks.length,'stale offer added a line after project changed');
        ''')
        test('LS-08 focused button retains native Space activation', '''
          const button=document.getElementById('addBlock');button.focus();
          const event=new KeyboardEvent('keydown',{bubbles:true,cancelable:true,code:'Space',key:' '});button.dispatchEvent(event);
          assert(!event.defaultPrevented && document.activeElement===button,'Space hijacked');
        ''')
        test('602-LS10 prepare native End/Home seek regression', '''
          qa.reset([{text:'One',start:0,end:4},{text:'Two',start:4,end:8},{text:'Three',start:8,end:12}]);
          document.getElementById('video').pause();document.getElementById('previewSeek').focus();
        ''')
        keys('#previewSeek', '\ue010')
        test('602-LS10 EOF action names its exact insertion range', '''
          const video=document.getElementById('video');await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          assert(video.currentTime===12,'native End did not reach media end');document.getElementById('addBlock').click();
          window.qaStaleEndingButton=document.getElementById('addEndingLine');
          assert(window.qaStaleEndingButton.textContent.includes('00:10.00–00:12.00'),'ending range is missing from action');
        ''')
        keys('#previewSeek', '\ue011')
        test('602-LS10 Home dismisses EOF offer and rejects its detached action', '''
          const video=document.getElementById('video');await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          assert(video.currentTime===0,'native Home did not reach start');
          assert(document.getElementById('addLineNotice').classList.contains('hidden')&&!document.getElementById('addEndingLine'),'EOF warning/action survived Home');
          assert(!document.getElementById('status').textContent.includes('Choose an option beside Add line'),'closed offer left a stale status');
          window.qaStaleEndingButton.click();delete window.qaStaleEndingButton;assert(qa.state().blocks.length===3,'detached stale button added an ending cue');
          document.getElementById('addBlock').click();const added=qa.state().blocks.at(-1);
          assert(added.start===0&&added.end===2,'main Add did not use the new playhead');qa.undo();
          video.currentTime=12;await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();
          const stale=document.getElementById('addEndingLine');video.currentTime=0;stale.click();
          assert(qa.state().blocks.length===3,'action accepted a seek before media events fired');await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          video.currentTime=12;await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();document.getElementById('timelineStart').click();
          assert(document.getElementById('addLineNotice').classList.contains('hidden'),'timeline seek kept EOF prompt');await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          video.currentTime=11.8;await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();await video.play();video.pause();
          assert(document.getElementById('addLineNotice').classList.contains('hidden')&&qa.state().blocks.length===3,'playback kept a stale prompt');
        ''')
        test('LS-11 Play line stops at cue end', '''
          qa.reset([{text:'One',start:0,end:.25},{text:'Two',start:.25,end:4}]);
          const video=document.getElementById('video');document.querySelector('[data-play]').click();
          const deadline=performance.now()+5000;while(!(video.paused&&Math.abs(video.currentTime-.25)<.02)&&performance.now()<deadline)await new Promise(r=>setTimeout(r,50));
          assert(video.paused && Math.abs(video.currentTime-.25)<.02,'Play line ran into next caption');
        ''')
        test('LS-09 stale AI inputs cannot replace current cues', '''
          qa.reset([{text:'Keep me',start:0,end:1}],{lyrics:'Hello'}); window.confirm=()=>true;
          const release=qa.deferAI(), job=document.getElementById('generate').onclick();
          document.getElementById('lyrics').value='Changed project';
          release();await job;
          assert(qa.state().blocks[0].text==='Keep me','stale AI overwrote cues');
          assert(document.getElementById('status').textContent.includes('discarded'),'no stale result notice');
        ''')
        test('LS-12 fullscreen includes captions and preserves time/play state', '''
          qa.reset([{text:'Fullscreen',start:0,end:12}]);
          const video=document.getElementById('video');video.pause();video.currentTime=1;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
          await document.getElementById('fullscreen').onclick();
          const root=document.fullscreenElement || document.querySelector('.fullscreen-fallback');
          assert(root && root.contains(document.getElementById('overlay')),'captions outside fullscreen');
          assert(video.currentTime===1 && video.paused,'fullscreen changed playback');
          await document.getElementById('fullscreen').onclick();
          assert(!document.fullscreenElement && !document.querySelector('.fullscreen-fallback'),'fullscreen exit');
        ''')
        test('QAV2-03 restored draft requires verified media for re-split', '''
          qa.reset([],{lyrics:'One\\nTwo\\nThree'});document.getElementById('manualTiming').click();
          const before=JSON.stringify(qa.state().manualDraft);
          qa.unloadMedia();qa.renderManualDraft();
          document.querySelector('[data-manual-row="0"]').click();
          assert(document.getElementById('refreshManualTiming').disabled,'unverified re-split enabled');
          document.getElementById('refreshManualTiming').onclick();
          assert(JSON.stringify(qa.state().manualDraft)===before,'unverified re-split changed draft');
          assert(document.getElementById('manualNext').disabled,'unverified commit enabled');
          const bytes=await(await fetch('/fixture.wav')).arrayBuffer();await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));
          await qa.waitForMedia(document.getElementById('video'),'loadedmetadata',()=>document.getElementById('video').readyState>=1);
          assert(!document.getElementById('refreshManualTiming').disabled,'verified re-split stayed disabled');
        ''')
        test('QAV2-04/05 typed collisions offer free lanes and paused captions refresh', '''
          qa.reset([{text:'Alpha',start:0,end:4},{text:'Beta',start:4,end:8},{text:'Gamma',start:8,end:12}]);
          qa.selectBlock(1,true);const video=document.getElementById('video');video.currentTime=5;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
          const untouched=JSON.stringify([qa.state().blocks[0],qa.state().blocks[2]]);
          let input=document.getElementById('editStart');input.focus();input.value=3;input.dispatchEvent(new Event('input',{bubbles:true}));
          assert(qa.state().blocks[1].start===4,'colliding numeric time was committed');
          assert(document.getElementById('acceptFreeLane'),'missing free lane choice');
          document.getElementById('acceptFreeLane').click();
          assert(qa.state().blocks[1].start===3 && qa.state().blocks[1].lane===1,'free lane edit not applied');
          assert(JSON.stringify([qa.state().blocks[0],qa.state().blocks[2]])===untouched,'unrelated cues changed');
          qa.undo();assert(qa.state().blocks[1].start===4&&qa.state().blocks[1].lane===0,'time/lane undo');qa.redo();
          input=document.getElementById('editStart');input.focus();input.value=6;input.dispatchEvent(new Event('input',{bubbles:true}));
          assert(!document.querySelector('#overlay .subtitle-overlay'),'paused caption stayed after moving away');
          input=document.getElementById('editStart');input.value=4.5;input.dispatchEvent(new Event('input',{bubbles:true}));
          assert(document.querySelector('#overlay .subtitle-overlay')?.textContent==='Beta','paused caption did not extend into playhead');
        ''')
        test('QAV2-04 Set start, reorder and imports protect all lanes', '''
          qa.reset([{text:'Alpha',start:0,end:4,lane:0},{text:'Beta',start:4,end:8,lane:0}]);qa.selectBlock(1,true);
          const video=document.getElementById('video');video.currentTime=3;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          document.getElementById('setStart').click();assert(document.getElementById('acceptFreeLane'),'Set start missed collision');
          document.getElementById('cancelTimingEdit').click();assert(qa.state().blocks[1].start===4,'cancel changed time');
          qa.reset([{text:'A',start:0,end:4,lane:0},{text:'B',start:2,end:6,lane:1},{text:'C',start:4,end:8,lane:0}]);
          const keep=JSON.stringify(qa.state().blocks[2]);qa.moveLine(0,1);
          assert(document.getElementById('acceptFreeLane'),'reorder missed collision');
          document.getElementById('acceptFreeLane').click();
          const {laneConflicts}=await import('/caption-layout.js');
          assert(!laneConflicts(qa.state().blocks),'reorder left colliding lanes');
          assert(JSON.stringify(qa.state().blocks.find(b=>b.text==='C'))===keep,'reorder moved untouched cue');
          const imported=qa.sanitizeBlocks([{text:'A',start:0,end:4,lane:0},{text:'B',start:2,end:6,lane:0}]);
          assert(imported[1].start===2 && imported[1].end===6 && !laneConflicts(imported),'import lost times or kept lane collision');
        ''')
        test('QAV2-07 Add line starts at near-end playhead', '''
          qa.reset([]);const video=document.getElementById('video');video.currentTime=11;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();
          const cue=qa.state().blocks[0];assert(cue.start===11 && cue.end===12,'near-end cue moved backward');
        ''')
        test('LS17 dense captions preserve explicit overlap and size', '''
          const {captionLayouts}=await import('/caption-layout.js');
          const cues=qa.sanitizeBlocks(['One large caption','Երկրորդ տող','Three large caption'].map(text=>({text,start:0,end:2,size:160,x:50,y:86})));
          const before=JSON.stringify(cues);const canvas=document.createElement('canvas');const ctx=canvas.getContext('2d');
          const layouts=captionLayouts(ctx,cues,{...qa.state().style,size:160,box:true},180,320);
          assert(layouts.length===3&&layouts.every(l=>l.size===160&&l.x===90&&l.y===.86*320&&l.overflow),'dense captions were resized or displaced');
          assert(JSON.stringify(cues)===before,'dense layout changed saved style');
        ''')
        test('font families, native Armenian, weight/italic and cue overrides', '''
          qa.reset([{text:'Hello Հայերեն',start:0,end:12},{text:'Override',start:0,end:12,font:'serif',weight:600,italic:false}]);
          const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
          const select=document.getElementById('styleFont');assert(select.options.length===18,'font families missing');
          for(const option of select.options){select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));await qa.waitForFonts();
            assert(qa.state().style.font===option.value,'font choice did not apply');}
          const weight=document.getElementById('styleWeight');weight.value=400;weight.dispatchEvent(new Event('change',{bubbles:true}));
          const italic=document.getElementById('styleItalic');italic.checked=true;italic.dispatchEvent(new Event('change',{bubbles:true}));await qa.waitForFonts();
          const {fontSpec}=await import('/caption-layout.js');
          assert(fontSpec(qa.state().blocks[0],qa.state().style,36).startsWith('italic 400'),'global font style not inherited');
          assert(qa.state().blocks.every(b=>b.weight===undefined),'global weight missed a custom line');
          assert(fontSpec(qa.state().blocks[1],qa.state().style,36).startsWith('italic 400'),'global slant/weight missed custom line');
          qa.selectBlock(1,false);const localWeight=document.getElementById('cueWeight');localWeight.value='600';localWeight.dispatchEvent(new Event('change',{bubbles:true}));await qa.waitForFonts();
          assert(fontSpec(qa.state().blocks[1],qa.state().style,36).startsWith('italic 600'),'local weight did not preserve global italic');
          const localFont=document.getElementById('cueFont');localFont.value='serif';localFont.dispatchEvent(new Event('change',{bubbles:true}));const localSlant=document.getElementById('cueItalic');localSlant.value='false';localSlant.dispatchEvent(new Event('change',{bubbles:true}));
          const restored=qa.sanitizeBlocks(JSON.parse(JSON.stringify(qa.state().blocks)));
          assert(restored[1].weight===600&&restored[1].italic===false&&restored[1].font==='serif','font override persistence');
          qa.selectBlock(1,false);document.getElementById('useGlobal').click();
          assert(qa.state().blocks[1].font===undefined&&qa.state().blocks[1].weight===undefined&&qa.state().blocks[1].italic===undefined,'font override reset');
          qa.undo();assert(qa.state().blocks[1].weight===600,'font reset undo');
        ''')
        test('C4-LS01 global handle follows pointer while custom positions/fonts stay intact', '''
          qa.reset([{text:'Custom line',start:0,end:12,x:5,y:5,font:'script',size:64},{text:'Inheriting line',start:0,end:12}]);
          const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          qa.setActiveTab('style');qa.renderPreview();const before=qa.state();
          let node=document.querySelector('#overlay [data-cue-id="'+before.blocks[0].id+'"]'),r=node.getBoundingClientRect();
          node.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:r.left+r.width/2,clientY:r.top+r.height/2,pointerId:21}));
          document.getElementById('overlay').dispatchEvent(new PointerEvent('pointermove',{clientX:r.left+r.width/2+40,clientY:r.top+r.height/2+30,pointerId:21}));
          assert(qa.state().style.x===before.style.x&&qa.state().style.y===before.style.y,'custom caption silently changed global target');
          assert(!document.getElementById('positionScopeNotice').classList.contains('hidden'),'override explanation missing');
          const handle=document.getElementById('globalPositionHandle'),h=handle.getBoundingClientRect();
          handle.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:h.x+h.width/2,clientY:h.y+h.height/2,pointerId:22}));
          handle.dispatchEvent(new PointerEvent('pointermove',{clientX:h.x+h.width/2+30,clientY:h.y+h.height/2-30,pointerId:22}));
          handle.dispatchEvent(new PointerEvent('pointerup',{pointerId:22}));
          assert(Math.abs(handle.getBoundingClientRect().x-h.x-30)<1,'global drag handle did not follow pointer');
          assert(qa.state().style.x>before.style.x&&qa.state().style.y<before.style.y,'global handle did not change global controls');
          for(const key of ['X','Y'])assert(Number(document.getElementById('style'+key).value)===qa.state().style[key.toLowerCase()]&&Number(document.getElementById('style'+key+'Number').value)===qa.state().style[key.toLowerCase()],'handle left stale position control');
          assert(qa.state().blocks[0].x===undefined&&qa.state().blocks[0].y===undefined&&qa.state().blocks[0].font==='script','global drag did not limit replacement to position');
          qa.undo();assert(qa.state().style.x===before.style.x,'global handle drag not one undo');
          document.getElementById('useSelectedGlobalPosition').click();
          assert(qa.state().blocks[0].x===undefined&&qa.state().blocks[0].y===undefined&&qa.state().blocks[0].font==='script','position reset cleared font');
          assert(qa.state().blocks[0].size===64,'position reset cleared size');
          qa.reset([{text:'Only X override',start:0,end:12,x:5,font:'mono'}]);qa.setActiveTab('style');
          assert(!document.getElementById('positionScopeNotice').classList.contains('hidden'),'partial override explanation missing');
          document.getElementById('useSelectedGlobalPosition').click();assert(qa.state().blocks[0].font==='mono'&&qa.state().blocks[0].x===undefined,'partial reset cleared font');
        ''')
        test('C4-LS02 Edit Lines rejects invalid/reversed times with field errors', '''
          qa.reset([{text:'A',start:3.5,end:4},{text:'B',start:5,end:6}]);qa.setActiveTab('edit');
          const video=document.getElementById('video');video.currentTime=3.7;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          const row=document.querySelector('.edit-block-row'),input=row.querySelectorAll('input')[0];
          for(const value of ['banana','','-1','4','4.8']){
            input.focus();assert(document.activeElement===input,'Edit Lines input cannot focus '+JSON.stringify({panel:getComputedStyle(document.getElementById('editPanel')).display,hidden:document.getElementById('editPanel').hidden,connected:input.isConnected}));input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));input.blur();
            assert(qa.state().blocks[0].start===3.5&&qa.state().blocks[0].end===4,'invalid timing changed canonical cue: '+value);
            assert(input.getAttribute('aria-invalid')==='true'&&input.nextElementSibling.textContent.length>0,'missing field error: '+value);
          }
          const end=row.querySelectorAll('input')[1];end.value='3';end.dispatchEvent(new Event('input',{bubbles:true}));end.blur();
          assert(qa.state().blocks[0].end===4&&end.getAttribute('aria-invalid')==='true','end before start accepted');
          end.value='4';end.dispatchEvent(new Event('input',{bubbles:true}));
          input.focus();input.value='3.6';input.dispatchEvent(new Event('input',{bubbles:true}));input.blur();
          assert(qa.state().blocks[0].start===3.6&&qa.state().blocks[0].end===4,'valid timing not applied exactly');
          assert(Number(input.value)===qa.state().blocks[0].start&&input.getAttribute('aria-invalid')==='false','valid field disagrees with committed timing');
          qa.undo();assert(qa.state().blocks[0].start===3.5,'valid timing not undoable');
        ''')
        test('C4-LS03 external controls leave corner and bottom captions reachable', '''
          qa.reset([{text:'Corner caption',start:0,end:12,x:95,y:5}]);qa.setActiveTab('selected');
          const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
          document.getElementById('videoWrap').scrollIntoView({block:'center'});
          let node=document.querySelector('#overlay .subtitle-overlay'),r=node.getBoundingClientRect();
          assert(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===node,'corner caption intercepted by controls');
          assert(!video.controls,'native scrubber still overlays captions');
          const picture=document.getElementById('videoWrap').getBoundingClientRect(),toolbar=document.querySelector('.preview-transport').getBoundingClientRect();
          assert(toolbar.top>=picture.bottom-.1,'toolbar overlaps picture');
          assert(document.getElementById('fullscreen').getBoundingClientRect().top>=picture.bottom-.1,'fullscreen overlays picture');
          qa.reset([{text:'English',start:0,end:4},{text:'Հայերեն',start:2,end:8}],{style:{size:52,y:95,box:true}});
          video.currentTime=3;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
          document.getElementById('videoWrap').scrollIntoView({block:'center'});
          for(node of document.querySelectorAll('#overlay .subtitle-overlay')){r=node.getBoundingClientRect();assert(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.classList.contains('subtitle-overlay'),'bottom caption intercepted by controls');}
          document.getElementById('previewPlay').click();assert(!video.paused,'external play failed');document.getElementById('previewPlay').click();assert(video.paused,'external pause failed');
          await document.getElementById('fullscreen').onclick();
          const shell=document.fullscreenElement||document.querySelector('.fullscreen-fallback');assert(shell.contains(document.querySelector('.preview-transport'))&&shell.contains(document.getElementById('overlay')),'fullscreen lost toolbar/captions');
          await document.getElementById('fullscreen').onclick();
        ''')
        test('C4-LS05 gap feedback keeps playback truth and previews only on request', '''
          qa.reset([{text:'Starts later',start:3.5,end:4}]);const video=document.getElementById('video');video.pause();video.currentTime=1;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.setActiveTab('style');
          const font=document.getElementById('styleFont');font.value='serif';font.dispatchEvent(new Event('change',{bubbles:true}));await qa.waitForFonts();
          assert(video.currentTime===1&&!document.querySelector('#overlay .subtitle-overlay'),'style edit changed playhead or added false caption');
          assert(!document.getElementById('gapNotice').classList.contains('hidden'),'gap explanation missing');
          assert(document.getElementById('styleSwatch').textContent.includes('Բարև')&&document.getElementById('styleSwatch').textContent.includes('Verse 1'),'global style swatch missing');
          document.getElementById('previewSelected').click();await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
          assert(video.currentTime===3.5&&video.paused&&document.querySelector('#overlay .subtitle-overlay'),'explicit selected-line preview failed');
        ''')
        test('C4-LS04 set up native size entry', '''
          qa.reset([{text:'Long caption Հայերեն '.repeat(20),start:0,end:12,size:64,font:'script',x:40,y:80},{text:'Inherited',start:0,end:12}]);
          const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.setActiveTab('style');
          document.getElementById('styleSize').focus();
        ''')
        keys('#styleSize','\ue009a\ue000180\ue004')
        test('C4-LS04 global invalid size clamps on real Tab and replaces only size overrides', '''
          assert(document.getElementById('styleSize').value==='120'&&document.getElementById('styleSize').validity.valid,'global size still invalid after Tab');
          assert(qa.state().style.size===120&&qa.state().blocks[0].size===undefined&&qa.state().blocks[0].font==='script','global size did not replace only size');
          qa.setActiveTab('selected');document.getElementById('editSize').focus();
        ''')
        keys('#editSize','\ue009a\ue000999\ue004')
        test('C4-LS04 saved/fitted size and explicit apply-to-all are clear and undoable', '''
          assert(document.getElementById('editSize').value==='160'&&document.getElementById('editSize').validity.valid,'selected size still invalid after Tab');
          assert(qa.state().blocks[0].size===160&&document.getElementById('sizeScope').textContent==='Custom','custom size scope wrong');
          assert(document.getElementById('selectedFitInfo').textContent.includes('Saved size 160')&&!document.getElementById('selectedFitInfo').textContent.includes('fitted'),'saved/fitted sizes not distinguished');
          qa.setActiveTab('style');document.getElementById('applySizeAll').click();assert(qa.state().blocks.every(b=>b.size===undefined),'apply default to all did not reset overrides');
          qa.undo();assert(qa.state().blocks[0].size===160,'apply-to-all not undoable');
          qa.setActiveTab('selected');document.getElementById('resetCueSize').click();assert(qa.state().blocks[0].size===undefined&&qa.state().blocks[0].font==='script'&&qa.state().blocks[0].x===40,'size reset affected another style group');
        ''')
        test('C4-LS06 set up keyboard timeline navigation', '''
          qa.reset([{text:'Keyboard A',start:1,end:2},{text:'Keyboard B',start:3,end:4}]);qa.setActiveTab('selected');
          document.getElementById('timelineZoom').focus();
        ''')
        keys('#timelineZoom','\ue004')
        test('C4-LS06 Tab reaches named timeline clip', '''
          const clip=document.activeElement;assert(clip.classList.contains('clip')&&clip.getAttribute('role')==='button','Tab cannot reach a clip');
          assert(clip.getAttribute('aria-label').includes('Keyboard A')&&clip.getAttribute('aria-label').includes('Lane 1'),'clip has no descriptive name');
        ''')
        keys('.clip[data-index="0"]','\ue007\ue014')
        test('C4-LS06 Enter selects and ArrowRight nudges focused clip', '''
          assert(Math.abs(qa.state().blocks[0].start-1.05)<.001&&qa.state().selected===0,'keyboard nudge failed');
          assert(document.activeElement.classList.contains('clip')&&document.activeElement.getAttribute('aria-pressed')==='true','clip focus/selection lost');
        ''')
        keys('.clip[data-index="0"]','\ue008\ue014\ue000\ue015')
        test('C4-LS06 Shift nudge and vertical lane keys preserve other cues', '''
          assert(Math.abs(qa.state().blocks[0].start-1.55)<.001&&qa.state().blocks[0].lane===1,'Shift/lane nudge failed');
          assert(qa.state().blocks[1].start===3&&qa.state().blocks[1].lane===0,'keyboard moved unrelated cue');
          document.getElementById('tab-selected').focus();
        ''')
        keys('#tab-selected','\ue014')
        test('C4-LS06 tabs expose state and support keyboard arrows', '''
          assert(document.activeElement.id==='tab-style'&&document.getElementById('tab-style').getAttribute('aria-selected')==='true','tab selection not exposed');
          assert(document.getElementById('tab-selected').getAttribute('aria-selected')==='false'&&document.getElementById('inspector').hidden&&!document.getElementById('stylePanel').hidden,'panel state disagrees');
          qa.setActiveTab('selected');document.getElementById('editStart').focus();window.beforeFieldArrow=JSON.stringify(qa.state().blocks);
        ''')
        keys('#editStart','\ue014')
        test('C4-LS06 input arrow keys retain native editing', '''
          assert(JSON.stringify(qa.state().blocks)===window.beforeFieldArrow,'field arrow triggered timeline shortcut');
        ''')
        test('Preview volume supports intermediate levels and restores level after mute', '''
          const video=document.getElementById('video'),slider=document.getElementById('previewVolume');
          for(const level of [17,45,83]){slider.value=level;slider.dispatchEvent(new Event('input',{bubbles:true}));assert(Math.abs(video.volume-level/100)<.001&&!video.muted,'volume slider only toggles mute');assert(document.getElementById('previewVolumeValue').textContent===level+'%','volume level feedback');}
          document.getElementById('previewMute').click();assert(video.muted&&slider.value==='0','mute did not reflect silence');
          document.getElementById('previewMute').click();assert(!video.muted&&slider.value==='83'&&Math.abs(video.volume-.83)<.001,'unmute lost previous volume');
          slider.value=0;slider.dispatchEvent(new Event('input',{bubbles:true}));document.getElementById('previewMute').click();assert(!video.muted&&Math.abs(video.volume-.83)<.001,'restore from zero lost volume');
          document.getElementById('previewMute').click();slider.value=32;slider.dispatchEvent(new Event('input',{bubbles:true}));assert(!video.muted&&Math.abs(video.volume-.32)<.001,'dragging slider while muted did not restore sound');
        ''')
        test('077-LS15 every global property replaces matching overrides, stays local otherwise and supports Undo', '''
          const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          const changes=[['font','styleFont','kelvinch','change'],['weight','styleWeight',400,'change'],['italic','styleItalic',true,'change'],['size','styleSize',45,'input'],['y','styleY',70,'input'],['x','styleX',30,'input'],['color','styleColor','#00ff00','input'],['outlineWidth','styleOutlineWidth',3,'input'],['outline','styleOutline','#123456','input'],['box','styleBox',true,'change'],['boxColor','styleBoxColor','#112233','input'],['boxOpacity','styleBoxOpacity',.6,'input']];
          for(const [key,id,value,event] of changes){
            qa.reset([{text:'First custom',start:0,end:4,font:'typewriter',weight:600,italic:false,size:57,x:25,y:30},{text:'Overlap',start:0,end:4},{text:'Later',start:5,end:8}],{manualDraft:[{text:'Draft',start:0,end:2,font:'typewriter',weight:600,italic:false,size:57,x:25,y:30}]});qa.setActiveTab('style');
            if(key==='outline'){const width=document.getElementById('styleOutlineWidth');width.value=3;width.dispatchEvent(new Event('input',{bubbles:true}));}
            if(['boxColor','boxOpacity'].includes(key)){const box=document.getElementById('styleBox');box.checked=true;box.dispatchEvent(new Event('change',{bubbles:true}));}
            const before=qa.state(),input=document.getElementById(id);assert(!input.disabled,'global test control unavailable: '+key);if(input.type==='checkbox')input.checked=value;else input.value=value;input.dispatchEvent(new Event(event,{bubbles:true}));await qa.waitForFonts();
            const after=qa.state();assert(after.style[key]===value&&after.blocks.every(b=>b[key]===undefined)&&after.manualDraft[0][key]===undefined,'global property missed first/overlap/later/draft: '+key);
            for(const group of ['blocks','manualDraft'])for(let i=0;i<before[group].length;i++){const a={...before[group][i]},b={...after[group][i]};delete a[key];delete b[key];assert(JSON.stringify(a)===JSON.stringify(b),'global '+key+' reset an unrelated property');}
            qa.undo();assert(JSON.stringify(qa.state())===JSON.stringify(before),'Undo did not restore global and local '+key);qa.redo();assert(qa.state().style[key]===value&&qa.state().blocks[0][key]===undefined,'Redo missed '+key);
          }
          qa.reset([{text:'Local weight',start:0,end:4}],{style:{weight:400}});qa.setActiveTab('selected');const local=document.getElementById('cueWeight');local.value='600';local.dispatchEvent(new Event('change',{bubbles:true}));assert(qa.state().blocks[0].weight===600&&qa.state().style.weight===400,'Selected Line edit was not local');
          qa.setActiveTab('style');const input=document.getElementById('styleWeight');input.value='800';input.dispatchEvent(new Event('change',{bubbles:true}));assert(qa.state().blocks[0].weight===undefined,'later global edit skipped new local override');
          await qa.autosave(true);const saved=JSON.parse(localStorage.getItem(qa.STORAGE_KEY));assert(saved.style.weight===800&&saved.blocks[0].weight===undefined,'global replacement not persisted');
        ''')
        test('Fullscreen preserves caption proportions, wrapping and export geometry', '''
          qa.reset([{text:'English caption near the wrapping boundary with more words',start:0,end:12},{text:'Հայերեն տեքստ և երկրորդ տող',start:0,end:12}],{style:{size:40,box:true,outlineWidth:2,y:86}});
          const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);await qa.waitForFonts();qa.renderPreview();
          const original=qa.state();const reference=qa.captionReferenceHeight();
          const sample=()=>{const bounds=qa.getMediaBounds();return [...document.querySelectorAll('#overlay .subtitle-overlay')].map(n=>{const r=n.getBoundingClientRect(),css=getComputedStyle(n);return {id:n.dataset.cueId,text:n.textContent,font:parseFloat(css.fontSize)/bounds.height,width:r.width/bounds.width,height:r.height/bounds.height,x:(r.x+r.width/2-bounds.left)/bounds.width,y:(r.y+r.height/2-bounds.top)/bounds.height,stroke:parseFloat(css.webkitTextStrokeWidth)/bounds.height};});};
          const inline=sample();await document.getElementById('fullscreen').onclick();await new Promise(r=>setTimeout(r,200));qa.renderPreview();
          assert(Math.abs(qa.captionReferenceHeight()-reference)<.01,'fullscreen changed caption design height');
          const expanded=sample();for(const a of inline){const b=expanded.find(n=>n.id===a.id);assert(b.text===a.text,'fullscreen changed wrapping');for(const key of ['font','width','height','x','y','stroke'])assert(Math.abs(a[key]-b[key])<.003,'fullscreen changed caption '+key+': '+a[key]+' vs '+b[key]);}
          const {captionLayouts}=await import('/caption-layout.js'),canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');
          const exportLayouts=captionLayouts(ctx,qa.state().blocks,qa.state().style,320,180,180/reference);
          for(const a of inline){const b=exportLayouts.find(l=>l.cue.id===a.id);assert(b.lines.join('\\n')===a.text&&Math.abs(b.size/180-a.font)<.001,'export differs from inline/fullscreen');}
          await document.getElementById('fullscreen').onclick();await new Promise(r=>setTimeout(r,100));qa.renderPreview();
          const restored=sample();for(const a of inline){const b=restored.find(n=>n.id===a.id);assert(a.text===b.text&&Math.abs(a.font-b.font)<.001,'leaving fullscreen changed typography');}
          assert(JSON.stringify(qa.state().blocks)===JSON.stringify(original.blocks)&&qa.state().style.size===40,'fullscreen changed saved sizes');
        ''')
        test('Reference player has fixed icon controls and a full-width seek track', '''
          const video=document.getElementById('video'),shell=document.getElementById('previewShell');shell.scrollIntoView({block:'center'});
          const button=document.getElementById('previewMute'),volume=document.getElementById('previewVolume'),seek=document.getElementById('previewSeek');
          volume.value=74;volume.dispatchEvent(new Event('input',{bubbles:true}));
          const before={mute:button.getBoundingClientRect(),seek:seek.getBoundingClientRect(),volume:volume.getBoundingClientRect(),fullscreen:document.getElementById('fullscreen').getBoundingClientRect()};
          button.click();const muted=button.getBoundingClientRect();button.click();const restored=button.getBoundingClientRect();
          assert(before.mute.width===muted.width&&muted.width===restored.width,'mute/unmute button resizes');
          assert(seek.getBoundingClientRect().width===before.seek.width&&volume.getBoundingClientRect().x===before.volume.x,'mute toggling moves player controls');
          const toolbar=document.querySelector('.preview-transport').getBoundingClientRect();assert(toolbar.right<=window.innerWidth&&toolbar.left>=0,'toolbar overflows');
          assert(seek.getBoundingClientRect().width>=toolbar.width-26,'seek bar is not full width');
          assert(seek.getBoundingClientRect().top>=button.getBoundingClientRect().bottom,'seek bar is not below icon controls');
          assert(before.fullscreen.left>before.mute.left,'fullscreen not next to volume');
          assert(button.querySelector('svg')&&document.getElementById('previewPlay').querySelector('svg')&&button.getAttribute('aria-label')==='Mute preview','reference icons or accessible labels missing');
          document.getElementById('previewMore').click();assert(!document.getElementById('previewMenu').hidden&&document.getElementById('previewMore').getAttribute('aria-expanded')==='true','player options do not open');
          const speed=document.querySelector('#previewMenu [data-rate=\"0.75\"]');speed.click();assert(video.playbackRate===.75&&document.getElementById('previewMore').textContent==='0.75×','speed label does not reflect rate');document.getElementById('previewMore').click();
          document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));assert(document.getElementById('previewMenu').hidden&&document.activeElement.id==='previewMore','player menu Escape does not close and return focus');video.playbackRate=1;
        ''')
        test('077 Armenian font picker, real glyphs, native variants and saved legacy families', '''
          qa.reset([{text:'«Բարև, ո՞նց ես։ Ե՛կ երգենք» · Verse 1',start:0,end:12,font:'script',weight:600,x:25,size:48}]);qa.setActiveTab('style');
          const {ARMENIAN_FONT_IDS,FONT_FAMILIES,fontSpec,FONT_SAMPLE}=await import('/caption-layout.js');
          assert(ARMENIAN_FONT_IDS.join(',')==='webstart,kelvinch,bainsley,openGost,tiny5duo,armenianCondensed,typewriter','requested Armenian choices missing');
          const select=document.getElementById('styleFont'),groups=select.querySelectorAll('optgroup');assert(groups[0].querySelectorAll('option').length===7&&groups[1].querySelectorAll('option').length===6&&groups[2].hidden,'visible/Latin/legacy grouping wrong');
          for(const weight of [400,600,800])for(const italic of [false,true])await Promise.all(ARMENIAN_FONT_IDS.map(font=>document.fonts.load(fontSpec({font,weight,italic},qa.state().style,64),FONT_SAMPLE)));
          const canvas=document.createElement('canvas');canvas.width=1500;canvas.height=150;const ctx=canvas.getContext('2d'),hashes=[],armenianHashes=[],armenianOnly=[...FONT_SAMPLE].filter(c=>c.codePointAt(0)>=0x530&&c.codePointAt(0)<=0x58f).join('');
          const raster=text=>{ctx.clearRect(0,0,1500,150);ctx.fillText(text,10,100);const pixels=ctx.getImageData(0,0,1500,150).data;let hash=2166136261;for(let i=3;i<pixels.length;i+=4)hash=Math.imul(hash^pixels[i],16777619)>>>0;return hash;};
          for(const id of ARMENIAN_FONT_IDS){ctx.font=fontSpec({font:id,weight:400,italic:false},qa.state().style,64);ctx.fillStyle='#fff';hashes.push(raster(FONT_SAMPLE));armenianHashes.push(raster(armenianOnly));}
          assert(new Set(hashes).size===7,'Armenian choices silently share fallback glyphs');
          assert(new Set(armenianHashes).size===7,'different Latin faces disguised a shared Armenian fallback');
          document.getElementById('armenianFontSamples').open=true;await new Promise(r=>setTimeout(r,30));const samples=document.querySelectorAll('#armenianFontSampleList [data-font]');assert(samples.length===7&&[...samples].every(button=>button.querySelector('span').textContent===FONT_SAMPLE),'comparison does not use required text');
          document.querySelector('#armenianFontSampleList [data-font="tiny5duo"]').click();await qa.waitForFonts();assert(qa.state().style.font==='tiny5duo'&&qa.state().blocks[0].font===undefined&&qa.state().blocks[0].weight===600&&qa.state().blocks[0].x===25&&qa.state().blocks[0].size===48,'sample selection did not apply only font globally');
          qa.undo();assert(qa.state().blocks[0].font==='script','font selection Undo lost override');
          for(const font of ['sans','serif','mardoto','armenianMono','handjet']){qa.reset([{text:FONT_SAMPLE,start:0,end:12,font}],{style:{font}});assert(document.getElementById('styleFont').value===font&&document.getElementById('cueFont').value===font,'legacy saved font not represented');await qa.waitForFonts();assert(qa.sanitizeBlocks(qa.state().blocks)[0].font===font,'legacy font dropped on import');}
          qa.reset([{text:FONT_SAMPLE,start:0,end:12}],{style:{size:36}});assert(qa.state().style.font==='sans','pre-picker project changed its original default font');
          const condensed=[...document.fonts].filter(face=>face.family.replaceAll('"','')==='Studio Armenian Condensed');assert(condensed.length===4&&condensed.every(face=>face.unicodeRange.includes('530-58F')),'condensed face can steal English glyphs');
          await document.fonts.load(fontSpec({font:'sans',weight:400,italic:false},qa.state().style,64),'Verse 1');const latinRaster=font=>{ctx.clearRect(0,0,1500,150);ctx.font=fontSpec({font,weight:400,italic:false},qa.state().style,64);ctx.fillText('Verse 1',10,100);return canvas.toDataURL();};assert(latinRaster('armenianCondensed')===latinRaster('sans'),'condensed English does not use existing Latin sans fallback');
        ''')
        test('077-LS14 speed and volume flyouts never cover bottom-right captions', '''
          qa.reset([{text:'Երկու',start:0,end:12,x:95,y:95}]);qa.setActiveTab('selected');const video=document.getElementById('video');video.currentTime=1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);await qa.waitForFonts();qa.renderPreview();document.getElementById('previewShell').scrollIntoView({block:'center'});
          const node=document.querySelector('#overlay .subtitle-overlay'),r=node.getBoundingClientRect(),picture=document.getElementById('videoWrap').getBoundingClientRect(),timeline=document.querySelector('.timeline-panel').getBoundingClientRect().top+scrollY;
          document.getElementById('previewMore').click();const menu=document.getElementById('previewMenu').getBoundingClientRect();assert(menu.top>=picture.bottom&&menu.top>=document.getElementById('previewSeek').getBoundingClientRect().bottom&&menu.right<=innerWidth&&menu.left>=0,'speed menu covers picture/seek or overflows');assert(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===node,'speed menu hides caption');
          document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));document.getElementById('previewMute').focus();const volume=document.querySelector('.preview-volume-popover').getBoundingClientRect();assert(volume.top>=picture.bottom,'volume popup covers picture');assert(Math.abs(document.querySelector('.timeline-panel').getBoundingClientRect().top+scrollY-timeline)<1,'flyout shifted timeline');document.getElementById('previewMore').focus();
          await document.getElementById('fullscreen').onclick();await new Promise(r=>setTimeout(r,100));document.getElementById('previewMore').click();const fullMenu=document.getElementById('previewMenu').getBoundingClientRect(),fullPicture=document.getElementById('videoWrap').getBoundingClientRect();assert(fullMenu.top>=fullPicture.bottom&&fullMenu.bottom<=innerHeight&&fullMenu.left>=0,'fullscreen speed menu clipped or covered picture');for(const item of document.querySelectorAll('#previewMenu button')){const r=item.getBoundingClientRect();assert(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===item,'fullscreen speed option unreachable');}document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));await document.getElementById('fullscreen').onclick();
        ''')
        test('LS-03 actual canvas recording retains opening and overlap captions', '''
          // Fixed synthetic VP8/Opus fixture: color changes and a beep, no user media.
          // Pinning encoded bytes avoids MediaRecorder startup/decoding flakiness in the test itself.
          const fixture=await(await fetch('/tests/fixtures/clock.webm')).arrayBuffer();
          const file=new File([fixture],'clock.webm',{type:'video/webm'});window.qaFixture=file;
          await qa.loadMedia(file);const video=document.getElementById('video');
          await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
          qa.reset([{text:'OPEN',start:0,end:.1},{text:'BETA',start:.5,end:1.4},{text:'ALPHA',start:.55,end:1.45}]);
          const canvas=document.createElement('canvas');canvas.width=320;canvas.height=180;
          const recorded=await qa.recordCanvasVideo(canvas,canvas.getContext('2d'),320,180,new AbortController().signal);
          await fetch('/clock-recording.ivf',{method:'POST',body:recorded.blob});
          await fetch('/clock-source.webm',{method:'POST',body:file});
          const data=new Uint8Array(await recorded.blob.arrayBuffer()), header=new DataView(data.buffer);
          const count=header.getUint32(24,true),fps=header.getUint32(16,true);
          assert(Math.abs(count/fps-video.duration)<1/30+.001,'encoded duration drift');
          const samples=[];
          const sample=element=>{
            const c=document.createElement('canvas');c.width=320;c.height=180;const ctx=c.getContext('2d');ctx.drawImage(element,0,0);
            const pixels=ctx.getImageData(0,0,320,180).data;let white=0;
            for(let i=0;i<pixels.length;i+=4)if(pixels[i]>180&&pixels[i+1]>180&&pixels[i+2]>180)white++;
            return {white, rgb:[pixels[0],pixels[1],pixels[2]]};
          };
          let decodeError;
          const decoder=new VideoDecoder({output:frame=>{samples.push({time:frame.timestamp/1e6,...sample(frame)});frame.close();},error:e=>{decodeError=e;}});
          decoder.configure({codec:'vp8',codedWidth:320,codedHeight:180});
          let offset=32;
          while(offset<data.length){const size=header.getUint32(offset,true),timestamp=Number(header.getBigUint64(offset+4,true))*1e6/fps;offset+=12;decoder.decode(new EncodedVideoChunk({type:timestamp===0?'key':'delta',timestamp,data:data.slice(offset,offset+size)}));offset+=size;}
          await decoder.flush();decoder.close();if(decodeError)throw decodeError;
          const at=time=>samples.reduce((a,b)=>Math.abs(a.time-time)<Math.abs(b.time-time)?a:b);
          const opening=at(0),gap=at(.3),before=at(.466666),after=at(.6);
          assert(opening.time===0 && opening.white>10,'opening caption was lost');
          assert(gap.white<5 && before.white<5,'caption is ahead of source time '+JSON.stringify({opening,gap,before,after}));
          assert(after.white>opening.white,'both overlap captions were not recorded '+JSON.stringify({opening,gap,before,after}));
          video.currentTime=.6;await qa.waitForMedia(video,'seeked',()=>!video.seeking);const original=sample(video);
          assert(after.rgb.every((v,i)=>Math.abs(v-original.rgb[i])<20),'picture clock differs from captions');
          window.qaRecording=recorded.blob;
          const {encodeFrames}=await import('/frame-encoder.js');
          const short=await encodeFrames({width:320,height:180,duration:.08,draw:async()=>canvas,signal:new AbortController().signal,progress:()=>{}});
          assert(new DataView(await short.blob.arrayBuffer()).getUint32(24,true)===3,'sub-250ms frames lost');
        ''')
        test('Video fullscreen preserves English/Armenian typography', '''
          qa.reset([{text:'Landscape English line with wrapping words',start:0,end:12},{text:'Հայերեն տեքստ և երկրորդ տող',start:0,end:12}],{style:{size:40,box:true,outlineWidth:2}});
          const video=document.getElementById('video');video.currentTime=.6;await qa.waitForMedia(video,'seeked',()=>!video.seeking);await qa.waitForFonts();qa.renderPreview();
          const read=()=>{const h=qa.getMediaBounds().height;return [...document.querySelectorAll('#overlay .subtitle-overlay')].map(n=>({id:n.dataset.cueId,text:n.textContent,font:parseFloat(getComputedStyle(n).fontSize)/h}));};
          const before=read(),reference=qa.captionReferenceHeight();await document.getElementById('fullscreen').onclick();await new Promise(r=>setTimeout(r,100));qa.renderPreview();
          const after=read();for(const a of before){const b=after.find(n=>n.id===a.id);assert(a.text===b.text&&Math.abs(a.font-b.font)<.001,'video fullscreen changed caption appearance');}
          assert(Math.abs(reference-qa.captionReferenceHeight())<.01,'video fullscreen changed reference height');
          await document.getElementById('fullscreen').onclick();qa.renderPreview();
        ''')
        test('6F editor sizing, scrolling and focus remain stable across all four tabs', '''
          window.qaCheckEditorLayout=async()=>{
            const nextFrame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
            const video=document.getElementById('video'),step=(Number.isFinite(video.duration)?video.duration:12)/30;
            qa.reset(Array.from({length:30},(_,i)=>({text:'Line '+(i+1)+' · Հայերեն',start:i*step,end:(i+1)*step})));
            qa.setActiveTab('selected');await document.fonts.ready;await nextFrame();
            const card=document.querySelector('.right-panel'),preview=document.getElementById('previewCard'),scroller=document.querySelector('.tab-panel-body'),timeline=document.querySelector('.timeline-panel');
            document.querySelector('.main-editor').scrollIntoView({block:'start'});await nextFrame();
            const base=card.getBoundingClientRect(),timelineTop=timeline.getBoundingClientRect().top+scrollY,pageY=scrollY;
            for(const tab of ['selected','style','edit','list']){
              document.getElementById('tab-'+tab).click();await nextFrame();
              const r=card.getBoundingClientRect(),p=preview.getBoundingClientRect(),head=card.querySelector('.tab-head').getBoundingClientRect(),strip=card.querySelector('.tab-strip');
              assert(Math.abs(r.height-p.height)<1&&Math.abs(r.top-p.top)<1&&Math.abs(r.bottom-p.bottom)<1,'editor does not match Preview on '+tab);
              assert(Math.abs(r.height-base.height)<1&&Math.abs(r.width-base.width)<1,'tab changed editor size: '+tab);
              assert(Math.abs(timeline.getBoundingClientRect().top+scrollY-timelineTop)<1,'tab moved timeline: '+tab);
              assert(strip.scrollWidth<=strip.clientWidth+1,'desktop tabs have horizontal overflow');
              scroller.scrollTop=scroller.scrollHeight;await nextFrame();
              const last=document.querySelector('.tab-content.active').querySelectorAll('button,input,textarea,select,summary');const target=[...last].reverse().find(el=>!el.disabled&&el.getClientRects().length);
              target.focus();await nextFrame();const t=target.getBoundingClientRect(),s=scroller.getBoundingClientRect();
              assert(t.top>=s.top-1&&t.bottom<=s.bottom+1,'last control unreachable: '+tab);
              assert(Math.abs(card.querySelector('.tab-head').getBoundingClientRect().top-head.top)<1&&Math.abs(scrollY-pageY)<1,'internal scroll moved header/page: '+tab);
              assert(document.getElementById('addBlock').getBoundingClientRect().bottom<=s.top+1,'Add line scrolls with content');
              assert(![...document.querySelector('.tab-content.active').querySelectorAll('.block-list,.edit-block-list')].some(el=>['auto','scroll'].includes(getComputedStyle(el).overflowY)),'nested list scroller remains');
            }
            qa.setActiveTab('selected');scroller.scrollTop=0;document.getElementById('deleteSelected').focus();await nextFrame();
            assert(scroller.scrollTop>0||document.getElementById('deleteSelected').getBoundingClientRect().bottom<=scroller.getBoundingClientRect().bottom,'focus did not reveal offscreen control');
            qa.setActiveTab('edit');scroller.scrollTop=0;await nextFrame();
            const grip=document.querySelector('.move-grip'),r=grip.getBoundingClientRect(),edge=scroller.getBoundingClientRect(),beforeDrag=JSON.stringify(qa.state().blocks);
            grip.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,buttons:1,pointerId:123,clientX:r.x+r.width/2,clientY:r.y+r.height/2}));
            grip.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,buttons:1,pointerId:123,clientX:r.x+r.width/2,clientY:edge.bottom-5}));
            for(let i=0;i<8;i++)await nextFrame();
            assert(scroller.scrollTop>0&&Math.abs(scrollY-pageY)<1,'reorder scrolled the page instead of editor content');
            grip.dispatchEvent(new PointerEvent('pointercancel',{bubbles:true,pointerId:123}));assert(JSON.stringify(qa.state().blocks)===beforeDrag,'cancelling reorder changed lines');
            qa.setActiveTab('selected');
            scroller.scrollTop=0;document.getElementById('tab-selected').focus();
          };
          await window.qaCheckEditorLayout();
        ''')
        request('POST',f'/session/{session}/goog/cdp/execute',{'cmd':'Emulation.setDeviceMetricsOverride','params':{'width':390,'height':950,'deviceScaleFactor':1,'mobile':False}})
        test('6F narrow editor stacks and keeps its controls reachable', '''
          const next=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));await next();
          const card=document.querySelector('.right-panel'),preview=document.getElementById('previewCard'),scroller=document.querySelector('.tab-panel-body');
          assert(card.getBoundingClientRect().top>=preview.getBoundingClientRect().bottom,'narrow cards remain side by side');
          for(const tab of ['selected','style','edit','list']){
            document.getElementById('tab-'+tab).click();card.scrollIntoView({block:'start'});await next();
            assert(card.getBoundingClientRect().right<=innerWidth,'narrow editor overflows');
            const strip=document.querySelector('.tab-strip');assert(strip.scrollWidth<=strip.clientWidth+1,'narrow tabs overflow');
            scroller.scrollTop=scroller.scrollHeight;await next();assert(scroller.scrollHeight<=scroller.scrollTop+scroller.clientHeight+2,'narrow last row unreachable');
          }
        ''')
        request('POST',f'/session/{session}/goog/cdp/execute',{'cmd':'Emulation.clearDeviceMetricsOverride','params':{}})
        test('LS-18 export locks source changes and cancels during converter loading', '''
          qa.reset([{text:'Safe caption',start:0,end:1}],{style:{size:20,y:50}});
          const originalName=qa.state().savedMediaName;
          const restore=qa.deferConverter();const button=document.getElementById('exportVideo');
          const job=button.onclick({preventDefault(){},stopPropagation(){}});
          const limit=performance.now()+10000;
          while(!document.getElementById('status').textContent.includes('Loading the MP4 converter')){
            if(performance.now()>limit)throw Error('recording did not finish');await new Promise(r=>setTimeout(r,100));
          }
          assert(document.getElementById('media').disabled,'source picker is unlocked');
          await qa.loadMedia(new File(['bad'],'replacement.mp4',{type:'video/mp4'}));
          assert(qa.state().savedMediaName===originalName,'source changed during export');
          document.getElementById('cancelExport').click();await job;restore();
          assert(!button.disabled && !document.getElementById('media').disabled,'cancel did not unlock');
        ''')
        request('POST',f'/session/{session}/goog/cdp/execute',{'cmd':'Emulation.setDeviceMetricsOverride','params':{'width':1363,'height':640,'deviceScaleFactor':1,'mobile':False}})
        test('55-LS19 short desktop menu separation, icon states and internal trailing scroll', '''
          const next=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
          qa.reset(Array.from({length:30},(_,i)=>({text:'Caption '+i,start:0,end:2})));qa.setActiveTab('style');await next();
          document.getElementById('previewShell').scrollIntoView({block:'center'});await next();
          const timeline=document.querySelector('.timeline-panel'),top=timeline.getBoundingClientRect().top+scrollY,seek=document.getElementById('previewSeek').getBoundingClientRect();
          document.getElementById('previewMore').click();const menu=document.getElementById('previewMenu').getBoundingClientRect();
          assert(menu.top>=seek.bottom&&menu.top>=document.getElementById('videoWrap').getBoundingClientRect().bottom,'speed menu overlaps seek or picture');
          for(const item of document.querySelectorAll('#previewMenu button')){const r=item.getBoundingClientRect();assert(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===item,'short-screen menu option unreachable');}
          document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));assert(document.activeElement.id==='previewMore','menu lost return focus');
          assert(Math.abs(timeline.getBoundingClientRect().top+scrollY-top)<1,'menu moved timeline');
          const mute=document.getElementById('previewMute'),r=mute.getBoundingClientRect();mute.click();assert(mute.getBoundingClientRect().width===r.width&&mute.getBoundingClientRect().height===r.height,'mute changed size');
          assert(getComputedStyle(mute.querySelector(mute.getAttribute('aria-pressed')==='true'?'.volume-off':'.volume-on')).display!=='none','wrong volume icon');mute.click();
          const full=document.getElementById('fullscreen');await full.onclick();await next();assert(full.title==='Exit fullscreen'&&getComputedStyle(full.querySelector('.fullscreen-exit')).display!=='none','missing exit fullscreen icon');
          if(document.fullscreenElement)await document.exitFullscreen();else window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));await next();
          assert(full.title==='Enter fullscreen'&&getComputedStyle(full.querySelector('.fullscreen-enter')).display!=='none','external fullscreen exit left stale icon');
          const scroller=document.querySelector('.tab-panel-body'),card=document.querySelector('.right-panel');card.scrollIntoView({block:'start'});await next();
          for(const tab of ['selected','style','edit','list']){
            qa.setActiveTab(tab);await next();scroller.scrollTop=scroller.scrollHeight;await next();
            const controls=[...document.querySelector('.tab-content.active').querySelectorAll('button,input,select,textarea,summary')];const last=controls.reverse().find(el=>!el.disabled&&el.getClientRects().length);last.focus({preventScroll:true});await next();
            assert(scroller.dataset.overflow!=='true'||scroller.getBoundingClientRect().bottom-last.getBoundingClientRect().bottom>=48,'last control pinned to bottom '+tab);
          }
          qa.reset([{text:'Short',start:0,end:2}]);qa.setActiveTab('list');await next();assert(scroller.dataset.overflow==='false','short tab has unnecessary trailing space');
        ''')
        screenshot=request('GET', f'/session/{session}/screenshot');(ARTIFACTS/'report55-short-desktop.png').write_bytes(base64.b64decode(screenshot))
        request('POST',f'/session/{session}/goog/cdp/execute',{'cmd':'Emulation.clearDeviceMetricsOverride','params':{}})
        test('910-LS20 background does not change wrapping and grapheme clusters stay whole', '''
          const {captionLayouts}=await import('/caption-layout.js'),ctx=document.createElement('canvas').getContext('2d');await qa.waitForFonts();
          const style={...qa.state().style,font:'webstart',weight:800,italic:false,size:36,width:40};
          for(const [width,height] of [[790,444],[790,1404]]){
            const cue={id:'phrase',text:'Բարև · TEST 123',start:0,end:2,x:50,y:50};
            const off=captionLayouts(ctx,[cue],{...style,box:false},width,height)[0],on=captionLayouts(ctx,[cue],{...style,box:true},width,height)[0];
            assert(off.lines.length===1&&off.lines.join('|')===on.lines.join('|')&&on.padX===0&&on.boxWidth===width*.4&&on.size===36,'background changed wrapping or outer width');
          }
          const cluster='ա\u0301',emoji='👩‍👩‍👧‍👦',cue={id:'unicode',text:cluster+cluster+emoji,width:1,start:0,end:2};
          const a=captionLayouts(ctx,[cue],style,790,444)[0];assert(a.glyphOverflow&&a.tooTall===false&&a.lines.join('|')===[cluster,cluster,emoji].join('|'),'grapheme cluster split or wrong narrow-width warning');
          const tall=captionLayouts(ctx,[{...cue,text:cluster.repeat(80)}],style,790,444)[0];assert(tall.tooTall&&tall.glyphOverflow&&tall.requiredWidth>1&&tall.size===36,'overflow reasons not distinct');
        ''')
        test('910 global width inheritance, property isolation, add/undo, Save/Open and recovery', '''
          const video=document.getElementById('video');video.pause();video.currentTime=.1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          qa.reset([{text:'A',start:0,end:1,width:30,size:30,x:50,y:50,font:'kelvinch'},{text:'B',start:0,end:1,width:65,size:43,x:50,y:50,italic:true}],{manualDraft:[{text:'Draft',start:0,end:1,width:25}],style:{font:'webstart',width:80}});
          const before=qa.state();qa.setActiveTab('style');const input=document.getElementById('styleWidth');input.value=100;input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));
          const after=qa.state();assert(after.style.width===100&&after.blocks.every(b=>b.width===undefined)&&after.manualDraft[0].width===undefined,'global width did not replace local/draft widths');
          for(let i=0;i<2;i++){const strip=b=>{const copy={...b};delete copy.width;return JSON.stringify(copy);};assert(strip(before.blocks[i])===strip(after.blocks[i]),'global width changed unrelated property');}
          assert(qa.editingLayouts().every(l=>Math.abs(l.boxWidth-qa.getMediaBounds().width)<.01&&l.size===(l.cue.size??qa.state().style.size)),'inherited global width geometry or size wrong');
          document.getElementById('addBlock').click();assert(qa.state().blocks.length===3&&qa.state().blocks[2].width===undefined&&qa.editingLayouts().every(l=>Math.abs(l.boxWidth-qa.getMediaBounds().width)<.01),'new line did not inherit global width');
          qa.undo();qa.undo();assert(qa.state().style.width===80&&qa.state().blocks[0].width===30&&qa.state().blocks[1].width===65&&qa.state().manualDraft[0].width===25,'one-action width undo lost local values');qa.redo();
          qa.setActiveTab('selected');qa.selectBlock(1,false);const local=document.getElementById('editWidth');local.value=42;local.dispatchEvent(new Event('input',{bubbles:true}));assert(qa.state().blocks[1].width===42&&qa.state().style.width===100,'later local width changed global');
          const saved=qa.state();await document.getElementById('projectFile').onchange({target:{files:[{text:async()=>JSON.stringify(saved)}],value:''}});assert(qa.state().style.width===100&&qa.state().blocks[1].width===42,'project width round trip failed');
          const storeKey='qa.width.'+crypto.randomUUID(),{SessionStore}=await import('/session-store.js'),store=new SessionStore(storeKey);store.preserve(JSON.stringify(saved));assert(store.recoveries()[0].data.style.width===100&&store.recoveries()[0].data.blocks[1].width===42,'recovery lost widths');for(const copy of store.recoveries())localStorage.removeItem(copy.key);localStorage.removeItem(storeKey);
          await document.getElementById('projectFile').onchange({target:{files:[{text:async()=>JSON.stringify({blocks:before.blocks,style:{font:'webstart',size:36}})}],value:''}});assert(qa.state().style.width===80&&qa.state().blocks[0].width===30&&qa.state().blocks[1].width===65,'legacy width migration changed appearance');
        ''')
        test('LS23 explicit width actions isolate properties, include drafts and undo independently', '''
          qa.reset([{text:'Local',start:0,end:1,width:40,size:43,font:'kelvinch',x:45,y:55},{text:'Inherited',start:0,end:1,italic:true}],{style:{width:80},manualDraft:[{text:'Draft',start:0,end:1,width:25,size:30}]});
          const before=qa.state();qa.setActiveTab('style');const field=document.getElementById('styleWidth');field.focus();field.dispatchEvent(new Event('focus'));field.dispatchEvent(new Event('blur'));field.dispatchEvent(new Event('change',{bubbles:true}));assert(JSON.stringify(qa.state())===JSON.stringify(before),'untouched field replaced overrides');
          document.getElementById('applyWidthAll').click();const after=qa.state();assert(after.style.width===80&&after.blocks.every(b=>b.width===undefined)&&after.manualDraft[0].width===undefined,'same-value apply did not include cues and drafts');
          const strip=state=>JSON.stringify({...state,blocks:state.blocks.map(({width,...rest})=>rest),manualDraft:state.manualDraft.map(({width,...rest})=>rest)});assert(strip(before)===strip(after),'width apply changed unrelated values');
          qa.undo();assert(JSON.stringify(qa.state())===JSON.stringify(before),'global width action not independently undoable');qa.redo();assert(JSON.stringify(qa.state())===JSON.stringify(after),'global width redo failed');qa.undo();
          qa.setActiveTab('selected');qa.selectBlock(0,false);document.getElementById('resetCueWidth').click();const local=qa.state();assert(local.blocks[0].width===undefined&&local.style.width===80&&JSON.stringify(local.blocks[1])===JSON.stringify(before.blocks[1])&&JSON.stringify(local.manualDraft)===JSON.stringify(before.manualDraft),'local width reset affected other cues or drafts');assert(strip(local)===strip(before),'local width reset changed unrelated properties');assert(document.getElementById('resetCueWidth').disabled,'inherited width reset should be disabled');
          qa.undo();assert(qa.state().blocks[0].width===40,'local width reset not undoable');qa.redo();assert(qa.state().blocks[0].width===undefined,'local width redo failed');
        ''')
        test('910-LS21/22 Fit and Widen are local, undoable and identify unfixable overflow', '''
          const text=['Բարև, ո՞նց ես։','Ե՛կ երգենք','միասին այս','երկար տողը ·','High quality','video test'].join(String.fromCharCode(10));
          qa.reset([{text,start:0,end:1,width:100},{text:'Untouched',start:0,end:1,width:55,x:35,y:40,lane:2}],{style:{font:'webstart',size:36,y:86,box:true}});qa.setActiveTab('selected');qa.selectBlock(0,false);await qa.waitForFonts();
          const before=qa.state(),layout=qa.editingLayouts([before.blocks[0]])[0];assert(layout.offFrame&&!layout.tooTall,'fixture does not reproduce default clipping');
          assert(document.getElementById('captionOverflowInfo').textContent.includes('Line 1')&&!document.getElementById('fitCaption').disabled,'missing identified fit action');document.getElementById('fitCaption').click();
          const after=qa.state();assert(!qa.editingLayouts([after.blocks[0]])[0].overflow&&after.style.y===86&&after.blocks[0].size===undefined&&JSON.stringify(after.blocks[1])===JSON.stringify(before.blocks[1]),'fit resized text, moved other cue or changed global');
          qa.undo();assert(qa.state().blocks[0].y===undefined,'fit undo lost inheritance');qa.redo();
          const input=document.getElementById('editWidth');input.value=1;input.dispatchEvent(new Event('input',{bubbles:true}));assert(document.getElementById('captionOverflowInfo').textContent.includes('whole character')&&document.getElementById('captionOverflowInfo').textContent.includes('taller than')&&document.getElementById('fitCaption').disabled,'narrow and position warnings conflated');
          document.getElementById('widenCaption').click();assert(!qa.editingLayouts([qa.state().blocks[0]])[0].glyphOverflow&&qa.state().blocks[0].size===undefined,'widen did not fit one grapheme at the saved size');
          qa.undo();assert(qa.state().blocks[0].width===1,'widen is not undoable');
        ''')
        test('910 export clipping summary appears before rendering and returns to the chosen line', '''
          qa.reset([{text:'Off frame',start:0,end:1,width:100,x:90,y:95},{text:'Narrow',start:0,end:1,width:1}],{style:{font:'webstart',size:36}});
          const job=document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});for(let i=0;i<100&&!document.getElementById('exportReview').open;i++)await new Promise(r=>setTimeout(r,20));
          assert(document.getElementById('exportReview').open&&document.getElementById('exportClippingList').children.length===2,'missing complete clipping summary');
          assert(document.getElementById('exportClippingList').textContent.includes('Line 1')&&document.getElementById('exportClippingList').textContent.includes('whole character'),'summary lacks per-caption reasons');
          document.querySelector('#exportClippingList li:nth-child(2) button').click();await job;
          assert(!document.getElementById('exportReview').open&&!document.getElementById('exportVideo').disabled&&qa.state().selected===1&&document.getElementById('tab-selected').getAttribute('aria-selected')==='true','review did not unlock and select clipped line');
          const second=document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});for(let i=0;i<100&&!document.getElementById('exportReview').open;i++)await new Promise(r=>setTimeout(r,20));document.getElementById('cancelExportReview').click();await second;assert(!document.body.classList.contains('exporting'),'cancel review left export locked');
        ''')
        test('55-LS16 literal box widths, fixed sizes, overflow and scaled geometry', '''
          const {captionLayouts}=await import('/caption-layout.js'),ctx=document.createElement('canvas').getContext('2d');
          for(const [width,height] of [[790,790*9/16],[318,318*16/9]])for(const box of [false,true])for(const text of ['Hi','Բարև English long caption '.repeat(15)])for(const percent of [1,5,20,100]){
            const cues=[{id:'a',text,width:percent,size:36,x:50,y:50,start:0,end:2},{id:'b',text:'Foreground',width:percent,size:36,x:50,y:50,start:0,end:2}];
            const style={...qa.state().style,box},[a,b]=captionLayouts(ctx,cues,style,width,height);
            assert(Math.abs(a.boxWidth-width*percent/100)<.001&&a.size===36,'width or fixed size drift');
            assert(a.x===b.x&&a.y===b.y&&a.x===width/2&&a.y===height/2,'overlap moved');
            if(percent===100)assert(Math.abs(a.x-a.boxWidth/2)<.001&&Math.abs(a.x+a.boxWidth/2-width)<.001,'100% does not reach picture edges');
            if(percent===1)assert(a.overflow,'tiny glyph overflow not reported');
            const scaled=captionLayouts(ctx,cues,style,width*2,height*2,2);assert(scaled[0].size===72&&scaled[0].lines.join('|')===a.lines.join('|')&&Math.abs(scaled[0].boxWidth-a.boxWidth*2)<.001,'fullscreen/export reflowed text');
          }
          assert(qa.sanitizeBlocks([{text:'narrow',start:0,end:2,width:1}])[0].width===1,'small width not persisted');
        ''')
        if args.mp4:
            js("window.alert = message => console.log('Export alert:',message)")
            test('full MP4 conversion with original audio and sampled caption boundary', '''
              document.getElementById('exportFps').value='30';
              qa.reset([{text:'OPEN',start:0,end:.1,font:'typewriter',weight:600,size:57,italic:false,x:25,y:20},{text:'BETA',start:.5,end:1.4,font:'handjet'},{text:'ALPHA',start:.55,end:1.45,font:'mardoto'}]);
              for(const [id,value] of [['styleFont','kelvinch'],['styleWeight','400'],['styleSize','45'],['styleY','70']]){const input=document.getElementById(id);input.value=value;input.dispatchEvent(new Event(['styleFont','styleWeight'].includes(id)?'change':'input',{bubbles:true}));}const italic=document.getElementById('styleItalic');italic.checked=true;italic.dispatchEvent(new Event('change',{bubbles:true}));await qa.waitForFonts();
              assert(qa.state().blocks.every(cue=>['font','weight','size','italic','y'].every(key=>cue[key]===undefined))&&qa.state().blocks[0].x===25,'global export style did not replace exactly requested overrides');
              const captured=qa.captureExport();
              await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});
              const result=captured.get();captured.restore();
              assert(result,'MP4 was not produced: '+document.getElementById('status').textContent);
              await fetch('/full-export.mp4',{method:'POST',body:result.blob});
              const output=document.createElement('video');output.src=URL.createObjectURL(result.blob);output.muted=true;
              await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);
              assert(output.videoWidth===320 && output.videoHeight===180,'MP4 dimensions');
              assert(Math.abs(output.duration-document.getElementById('video').duration)<.1,'MP4 duration drift');
              for(const [time,caption] of [[.03,true],[.3,false],[.6,true]]) {
                output.currentTime=time;await qa.waitForMedia(output,'seeked',()=>!output.seeking);
                await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                const c=document.createElement('canvas');c.width=320;c.height=180;const ctx=c.getContext('2d');ctx.drawImage(output,0,0);
                const pixels=ctx.getImageData(0,0,320,180).data;let white=0;
                for(let i=0;i<pixels.length;i+=4)if(pixels[i]>180&&pixels[i+1]>180&&pixels[i+2]>180)white++;
                assert(caption ? white>10 : white<5,'wrong MP4 caption at '+time+'s: '+white);
                if(time===.6){const expected=document.createElement('canvas');expected.width=320;expected.height=180;const ectx=expected.getContext('2d');qa.drawCaptions(ectx,qa.state().blocks.filter(cue=>cue.start<=time&&cue.end>time),320,180,qa.captionReferenceHeight());const raster=ectx.getImageData(0,0,320,180).data;let intersection=0,union=0;for(let i=0;i<raster.length;i+=4){const a=raster[i]>180&&raster[i+1]>180&&raster[i+2]>180&&raster[i+3]>180,b=pixels[i]>180&&pixels[i+1]>180&&pixels[i+2]>180;if(a&&b)intersection++;if(a||b)union++;}assert(intersection/union>.6,'MP4 glyphs/geometry differ from globally styled preview');}

              }
              const decoded=await new AudioContext().decodeAudioData(await result.blob.arrayBuffer());
              assert(decoded.length>1000 && decoded.getChannelData(0).some(v=>Math.abs(v)>.01),'original audio missing');
            ''')
        if args.mp4:
            test('Native Armenian font choices all appear in the encoded MP4', '''
              const {ARMENIAN_FONT_IDS:fonts,FONT_SAMPLE}=await import('/caption-layout.js');const video=document.getElementById('video'),step=video.duration/fonts.length;
              qa.reset(fonts.map((font,i)=>({text:FONT_SAMPLE,font,start:i*step,end:(i+1)*step})),{style:{weight:600,size:24,y:60}});
              const captured=qa.captureExport();await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});
              const result=captured.get();captured.restore();assert(result,'native Armenian font export failed');
              await fetch('/armenian-fonts-export.mp4',{method:'POST',body:result.blob});
              const output=document.createElement('video');output.muted=true;output.src=URL.createObjectURL(result.blob);await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);
              const canvas=document.createElement('canvas');canvas.width=320;canvas.height=180;const ctx=canvas.getContext('2d');
              for(let i=0;i<fonts.length;i++){
                output.currentTime=(i+.5)*step;await qa.waitForMedia(output,'seeked',()=>!output.seeking);ctx.drawImage(output,0,0);
                const expected=document.createElement('canvas');expected.width=320;expected.height=180;const ectx=expected.getContext('2d');qa.drawCaptions(ectx,[qa.state().blocks[i]],320,180,qa.captionReferenceHeight());
                const pixels=ctx.getImageData(0,0,320,180).data,raster=ectx.getImageData(0,0,320,180).data;let intersection=0,union=0;
                for(let p=0;p<raster.length;p+=4){const a=raster[p]>180&&raster[p+1]>180&&raster[p+2]>180&&raster[p+3]>180,b=pixels[p]>180&&pixels[p+1]>180&&pixels[p+2]>180;if(a&&b)intersection++;if(a||b)union++;}
                assert(intersection/union>.5,'wrong or missing encoded Armenian face: '+fonts[i]);
              }
              URL.revokeObjectURL(output.src);output.remove();
            ''')
            test('55-LS18 30/60 fps motion codes, frame counts, captions and audio sync in actual MP4', '''
              const {encodeFrames}=await import('/frame-encoder.js'),enc=await qa.loadFFmpeg(),video=document.getElementById('video');
              const wav=new Uint8Array(44+48000*2*2),header=new DataView(wav.buffer);const chars=(pos,text)=>{for(let i=0;i<text.length;i++)wav[pos+i]=text.charCodeAt(i);};
              chars(0,'RIFF');header.setUint32(4,wav.length-8,true);chars(8,'WAVEfmt ');header.setUint32(16,16,true);header.setUint16(20,1,true);header.setUint16(22,1,true);header.setUint32(24,48000,true);header.setUint32(28,96000,true);header.setUint16(32,2,true);header.setUint16(34,16,true);chars(36,'data');header.setUint32(40,wav.length-44,true);
              for(let i=0;i<96000;i++){const t=i/48000;header.setInt16(44+i*2,((t>=.25&&t<.35)||(t>=1.25&&t<1.35))?Math.round(Math.sin(t*880*2*Math.PI)*10000):0,true);}await enc.writeFile('motion-tone.wav',wav);
              const canvas=document.createElement('canvas');canvas.width=320;canvas.height=180;const ctx=canvas.getContext('2d');
              for(const fps of [30,60]){
                const frames=await encodeFrames({width:320,height:180,duration:2,frameRate:{num:fps,den:1},signal:new AbortController().signal,progress:()=>{},draw:async time=>{
                  const index=Math.round(time*fps);ctx.fillStyle='#203040';ctx.fillRect(0,0,320,180);
                  for(let bit=0;bit<7;bit++){ctx.fillStyle=(index>>bit)&1?'#fff':'#000';ctx.fillRect(16+bit*30,12,22,40);}
                  ctx.fillStyle='#e020b0';ctx.fillRect(index*2%280,70,24,22);ctx.fillStyle='#fff';ctx.font='14px monospace';ctx.fillText(time.toFixed(3)+' / '+index,16,110);return canvas;
                }});
                await enc.writeFile('motion.ivf',new Uint8Array(await frames.blob.arrayBuffer()));
                assert(await enc.exec(['-y','-i','motion.ivf','-i','motion-tone.wav','-c:v','libx264','-preset','ultrafast','-crf','18','-pix_fmt','yuv420p','-c:a','aac','-t','2','motion-source.mp4'])===0,'motion fixture mux failed');
                const source=await enc.readFile('motion-source.mp4');await fetch('/motion-'+fps+'-source.mp4',{method:'POST',body:source});
                await qa.loadMedia(new File([source],'motion-'+fps+'.mp4',{type:'video/mp4'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
                qa.reset([{text:'Opening',start:0,end:.2},{text:'Later',start:1,end:1.5}],{style:{size:24,y:80}});
                document.getElementById('exportFps').value='source';document.getElementById('exportFps').dispatchEvent(new Event('change'));
                const captured=qa.captureExport();await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});const result=captured.get();captured.restore();assert(result,'motion export failed: '+document.getElementById('status').textContent);
                await fetch('/motion-'+fps+'-export.mp4',{method:'POST',body:result.blob});await enc.writeFile('motion-result.mp4',new Uint8Array(await result.blob.arrayBuffer()));
                assert([0,-1].includes(await enc.ffprobe(['-v','error','-count_frames','-show_entries','stream=codec_type,width,height,avg_frame_rate,nb_read_frames,duration','-of','json','motion-result.mp4','-o','motion-info.json'])),'output probe failed');
                const info=JSON.parse(await enc.readFile('motion-info.json','utf8')),picture=info.streams.find(s=>s.codec_type==='video');
                assert(picture.width===320&&picture.height===180&&Number(picture.nb_read_frames)===fps*2&&Math.abs(Number(picture.duration)-2)<.02&&picture.avg_frame_rate===fps+'/1'&&info.streams.some(s=>s.codec_type==='audio'),'MP4 frame rate/duration/audio mismatch '+JSON.stringify(info));
                assert(document.getElementById('exportDetails').textContent.includes(fps+' fps'),'chosen output FPS not shown');
                assert(await enc.exec(['-y','-i','motion-result.mp4','-vf','crop=224:2:16:30,format=rgb24','-f','rawvideo','motion-codes.rgb'])===0,'motion decode failed');
                const raw=await enc.readFile('motion-codes.rgb');assert(raw.length===fps*2*224*2*3,'decoded frame count mismatch');
                for(let frame=0;frame<fps*2;frame++){let actual=0;for(let bit=0;bit<7;bit++)if(raw[frame*224*2*3+(bit*30+10)*3]>128)actual|=1<<bit;assert(actual===frame,'motion frame repeated or sampled incorrectly at '+fps+' fps frame '+frame+': '+actual);}
                const audio=await new AudioContext().decodeAudioData(await result.blob.arrayBuffer()),samples=audio.getChannelData(0),rate=audio.sampleRate;
                for(const onset of [.25,1.25]){let first=-1;for(let i=Math.floor((onset-.1)*rate);i<(onset+.1)*rate;i++)if(Math.abs(samples[i])>.05){first=i/rate;break;}assert(Math.abs(first-onset)<.03,'audio onset drift: '+first);}
                const output=document.createElement('video');output.muted=true;output.src=URL.createObjectURL(result.blob);await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);
                for(const [time,caption] of [[.05,true],[.5,false],[1.1,true],[1.7,false]]){output.currentTime=time;await qa.waitForMedia(output,'seeked',()=>!output.seeking);ctx.drawImage(output,0,0);const pixels=ctx.getImageData(0,120,320,60).data;let white=0;for(let i=0;i<pixels.length;i+=4)if(pixels[i]>180&&pixels[i+1]>180&&pixels[i+2]>180)white++;assert(caption?white>5:white===0,'caption timing wrong at '+fps+' fps '+time);}
                URL.revokeObjectURL(output.src);
                for(const name of ['motion.ivf','motion-source.mp4','motion-result.mp4','motion-info.json','motion-codes.rgb'])await enc.deleteFile(name);
              }
              await enc.deleteFile('motion-tone.wav');
            ''')
            test('55-LS16 actual preview/fullscreen/MP4 full-width edges for portrait and landscape', '''
              const enc=await qa.loadFFmpeg(),video=document.getElementById('video');document.getElementById('exportFps').value='30';
              const widthLogs=[];enc.on('log',({message})=>widthLogs.push(message));
              await enc.writeFile('width-source.webm',new Uint8Array(await window.qaFixture.arrayBuffer()));
              for(const [width,height] of [[320,180],[180,320]]){
                assert(await enc.exec(['-y','-i','width-source.webm','-vf','scale='+width+':'+height+',setsar=1','-t','0.8','-an','-c:v','libx264','-preset','ultrafast','width-source.mp4'])===0,'width fixture failed: '+widthLogs.slice(-15).join(' '));
                const source=await enc.readFile('width-source.mp4');await qa.loadMedia(new File([source],'width-source.mp4',{type:'video/mp4'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
                for(const box of [false,true]){
                  qa.reset([{text:'Hi',start:0,end:.4,width:100},{text:'Բարև English caption wrapping across the entire picture frame',start:.4,end:.8,width:100}],{style:{size:24,x:50,y:50,box,boxColor:'#ff0000',boxOpacity:1}});
                  await qa.waitForFonts();
                  for(const time of [.1,.6]){
                    video.currentTime=time;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
                    const check=()=>{const a=document.querySelector('#overlay .subtitle-overlay').getBoundingClientRect(),b=qa.getMediaBounds();assert(Math.abs(a.left-b.left)<.6&&Math.abs(a.right-b.left-b.width)<.6,'DOM 100% width misses picture edges');};check();
                    await document.getElementById('fullscreen').onclick();await new Promise(r=>setTimeout(r,70));qa.renderPreview();check();await document.getElementById('fullscreen').onclick();
                  }
                  const captured=qa.captureExport();await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});const result=captured.get();captured.restore();assert(result,'width export failed');
                  await fetch('/width-'+width+'-'+box+'-export.mp4',{method:'POST',body:result.blob});
                  const output=document.createElement('video');output.muted=true;output.src=URL.createObjectURL(result.blob);await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);
                  const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;const ctx=canvas.getContext('2d');
                  for(const time of [.1,.6]){output.currentTime=time;await qa.waitForMedia(output,'seeked',()=>!output.seeking);ctx.drawImage(output,0,0);
                    if(box){const pixels=ctx.getImageData(0,Math.floor(height/2)-2,width,4).data;for(const x of [0,1,width-2,width-1]){let red=false;for(let y=0;y<4;y++){const i=(y*width+x)*4;if(pixels[i]>150&&pixels[i+1]<100&&pixels[i+2]<100)red=true;}assert(red,'MP4 background misses picture edge '+width+' '+x);}}
                  }
                  URL.revokeObjectURL(output.src);
                }
              }
              await enc.deleteFile('width-source.webm');await enc.deleteFile('width-source.mp4');
            ''')
            test('910 portrait Fit retains every row and Global Width reaches MP4 image edges', '''
              const enc=await qa.loadFFmpeg(),video=document.getElementById('video');document.getElementById('exportFps').value='30';
              await enc.writeFile('fit-source.webm',new Uint8Array(await window.qaFixture.arrayBuffer()));
              for(const [width,height] of [[640,360],[360,640]]){
                assert(await enc.exec(['-y','-i','fit-source.webm','-vf','scale='+width+':'+height+',setsar=1','-t','0.8','-an','-c:v','libx264','-preset','ultrafast','fit-source.mp4'])===0,'fit fixture failed');
                await qa.loadMedia(new File([await enc.readFile('fit-source.mp4')],'fit-source.mp4',{type:'video/mp4'}));await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
                qa.reset([{text:'Բարև · TEST 123',start:0,end:.8,width:40}],{style:{font:'webstart',weight:800,italic:false,size:36,y:50}});await qa.waitForFonts();qa.renderPreview();
                const plain=document.querySelector('.subtitle-overlay').textContent;qa.setActiveTab('style');document.getElementById('styleBox').checked=true;document.getElementById('styleBox').dispatchEvent(new Event('change',{bubbles:true}));
                assert(document.querySelector('.subtitle-overlay').textContent===plain,'background changed actual '+width+' preview wrapping');
                const text='Բարև, ո՞նց ես։ Ե՛կ երգենք միասին այս երկար տողը · High quality video test';
                qa.reset([{text,start:0,end:.4,width:30},{text:'Second line',start:0,end:.8,width:65,size:43,font:'kelvinch',x:50,y:30}],{style:{font:'webstart',weight:800,size:36,y:86,box:true,boxColor:'#ff0000',boxOpacity:1}});
                qa.setActiveTab('style');const input=document.getElementById('styleWidth');input.value=100;input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));await qa.waitForFonts();
                qa.setActiveTab('selected');qa.selectBlock(0,false);const before=qa.state(),initial=qa.editingLayouts([before.blocks[0]])[0];
                if(height>width)assert(initial.offFrame&&!initial.tooTall&&initial.lines.length>=4,'portrait default did not reproduce clipping');
                if(initial.offFrame)document.getElementById('fitCaption').click();
                const state=qa.state(),fitted=qa.editingLayouts([state.blocks[0]])[0];assert(!fitted.overflow&&state.style.y===86&&state.blocks[0].size===undefined&&JSON.stringify(state.blocks[1])===JSON.stringify(before.blocks[1]),'fit changed unrelated values or did not fit');
                assert(qa.editingLayouts().every(l=>Math.abs(l.boxWidth-qa.getMediaBounds().width)<.01),'global width not inherited');
                const captured=qa.captureExport();await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});const result=captured.get();captured.restore();assert(result,'fitted export failed');
                await fetch('/fit-'+width+'-export.mp4',{method:'POST',body:result.blob});const output=document.createElement('video');output.muted=true;output.src=URL.createObjectURL(result.blob);await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);
                const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;const ctx=canvas.getContext('2d'),{captionLayouts}=await import('/caption-layout.js');
                for(const [time,index] of [[.1,0],[.6,1]]){
                  output.currentTime=time;await qa.waitForMedia(output,'seeked',()=>!output.seeking);ctx.drawImage(output,0,0);
                  const l=captionLayouts(ctx,[state.blocks[index]],state.style,width,height,height/qa.captionReferenceHeight())[0];assert(!l.overflow,'export geometry clipped');
                  for(let row=0;row<l.lines.length;row++){
                    const y=Math.max(0,Math.floor(l.y-(l.boxHeight-2*l.padY)/2+row*l.size*1.2)),h=Math.min(height-y,Math.ceil(l.size*1.2));const pixels=ctx.getImageData(0,y,width,h).data;let white=0;for(let p=0;p<pixels.length;p+=4)if(pixels[p]>180&&pixels[p+1]>180&&pixels[p+2]>180)white++;assert(white>3,'MP4 lost row '+(row+1)+' '+l.lines[row]+' in '+width+' picture');
                  }
                  const pixels=ctx.getImageData(0,Math.floor(l.y),width,1).data;for(const x of [0,1,width-2,width-1]){const p=x*4;assert(pixels[p]>150&&pixels[p+1]<110&&pixels[p+2]<110,'global MP4 width misses image edge '+x);}
                }
                URL.revokeObjectURL(output.src);
              }
              await enc.deleteFile('fit-source.webm');await enc.deleteFile('fit-source.mp4');
            ''')
            test('LS26 explicit Export anyway preserves intentional short output and saved timings', '''
              const enc=await qa.loadFFmpeg(),source=await(await fetch('/tests/fixtures/clock.webm')).arrayBuffer();await enc.writeFile('ls26-source.webm',new Uint8Array(source));assert(await enc.exec(['-y','-i','ls26-source.webm','-t','0.2','-r','30','-c:v','libx264','-preset','ultrafast','-an','ls26-short.mp4'])===0,'short video fixture failed');await qa.loadMedia(new File([await enc.readFile('ls26-short.mp4')],'short.mp4',{type:'video/mp4'}));document.getElementById('exportFps').value='30';const video=document.getElementById('video');await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
              qa.reset([{text:'Cut',start:0,end:1},{text:'Omitted',start:1,end:2},{text:'Boundary',start:0,end:.2}],{style:{size:20,y:50}});const before=qa.state().blocks,captured=qa.captureExport();await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});const result=captured.get();captured.restore();assert(result,'explicit short export failed');const output=document.createElement('video');output.src=URL.createObjectURL(result.blob);await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);assert(Math.abs(output.duration-.2)<.03&&JSON.stringify(qa.state().blocks)===JSON.stringify(before),'export padded output or altered cues');await fetch('/ls26-short-export.mp4',{method:'POST',body:result.blob});URL.revokeObjectURL(output.src);
              const fixture=await(await fetch('/tests/fixtures/clock.webm')).arrayBuffer();window.qaFixture=new File([fixture],'clock.webm',{type:'video/webm'});await qa.loadMedia(window.qaFixture);await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
            ''')
            test('QAV2-01/02 MP4 tails, silent/long audio and odd portrait dimensions', '''
              const encoder=await qa.loadFFmpeg();document.getElementById('exportFps').value='30';
              await encoder.writeFile('qa-clock.webm',new Uint8Array(await window.qaFixture.arrayBuffer()));
              const variants=[
                {name:'short-audio',args:['-filter_complex','[0:a]atrim=duration=0.4[a]','-map','0:v','-map','[a]'],audio:true},
                {name:'silent',args:['-an'],audio:false},
                {name:'long-audio',args:['-af','apad=whole_dur=2.2','-t','2.2'],audio:true},
                {name:'odd-portrait',args:['-vf','scale=180:320,setsar=136/135:max=1000'],audio:true,portrait:true}
              ];
              window.alert=()=>{};
              for(const variant of variants){
                const filename=variant.name+'.mp4';
                const code=await encoder.exec(['-y','-i','qa-clock.webm',...variant.args,'-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac',filename]);
                assert(code===0,'fixture failed '+variant.name);
                const bytes=await encoder.readFile(filename);const file=new File([bytes],filename,{type:'video/mp4'});
                await qa.loadMedia(file);const video=document.getElementById('video');
                await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
                const total=video.duration;
                if(variant.portrait)assert(video.videoWidth%2===1,'portrait fixture did not reproduce odd display width: '+video.videoWidth);
                if(variant.portrait)await window.qaCheckEditorLayout();
                qa.reset([{text:'Opening',start:0,end:.3},{text:'TAIL Հայերեն',start:1,end:total}],{style:{font:'montserrat',weight:600,italic:true}});
                if(variant.portrait){
                  video.currentTime=1.1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.renderPreview();
                  const before=document.querySelector('#overlay .subtitle-overlay'),text=before.textContent,ratio=parseFloat(getComputedStyle(before).fontSize)/qa.getMediaBounds().height;
                  await document.getElementById('fullscreen').onclick();await new Promise(r=>setTimeout(r,100));qa.renderPreview();
                  const after=document.querySelector('#overlay .subtitle-overlay');assert(after.textContent===text&&Math.abs(parseFloat(getComputedStyle(after).fontSize)/qa.getMediaBounds().height-ratio)<.001,'portrait fullscreen changed typography');
                  await document.getElementById('fullscreen').onclick();qa.renderPreview();
                }
                const captured=qa.captureExport();await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});
                const result=captured.get();captured.restore();assert(result,'export failed '+variant.name+': '+document.getElementById('status').textContent);
                await fetch('/'+variant.name+'-export.mp4',{method:'POST',body:result.blob});
                const output=document.createElement('video');output.muted=true;output.src=URL.createObjectURL(result.blob);
                await qa.waitForMedia(output,'loadeddata',()=>output.readyState>=2);
                assert(Math.abs(output.duration-total)<.09,'tail lost '+variant.name+': '+output.duration+' vs '+total);
                assert(output.videoWidth%2===0&&output.videoHeight%2===0,'odd output dimensions');
                if(variant.portrait)assert(output.videoWidth===182&&output.videoHeight===320,'portrait dimensions');
                output.currentTime=total-.15;await qa.waitForMedia(output,'seeked',()=>!output.seeking);
                await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                const c=document.createElement('canvas');c.width=output.videoWidth;c.height=output.videoHeight;const ctx=c.getContext('2d');ctx.drawImage(output,0,0);
                const pixels=ctx.getImageData(0,0,c.width,c.height).data;let white=0;
                for(let i=0;i<pixels.length;i+=4)if(pixels[i]>180&&pixels[i+1]>180&&pixels[i+2]>180)white++;
                assert(white>10,'tail caption missing '+variant.name);
                URL.revokeObjectURL(output.src);output.remove();await encoder.deleteFile(filename);
              }
              await encoder.deleteFile('qa-clock.webm');
            ''')
        test('LS-02 unreadable media releases export lock', '''
          qa.unloadMedia();
          await qa.loadMedia(new File(['unreadable'],'bad.mp4',{type:'video/mp4'}));
          await new Promise(r=>setTimeout(r,500));
          // Disable modal alert in this automated failure-path test.
          window.alert=()=>{};
          await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});
          assert(!document.getElementById('exportVideo').disabled && !document.getElementById('clearAll').disabled,'export stayed locked');
          assert(document.getElementById('status').textContent.includes('Choose a video or song first'),'missing media error');
        ''')
        test('602-LS11 recovery times survive unchanged autosaves, legacy data and new writers', '''
          const {SessionStore}=await import('/session-store.js');const key='qa.recovery-time.'+crypto.randomUUID(),stamp='2001-01-01T01:02:03.000Z';
          const data={lyrics:'One box',blocks:[{text:'One box',start:0,end:4}],manualSelected:0};
          const shared={lyrics:'Other tab',blocks:[],_save:{savedAt:stamp}};
          localStorage.setItem(key,JSON.stringify(shared));
          const store=new SessionStore(key);store.writer='old-writer';store.conflict=true;
          const copyKey=key+'.recovery.old-writer',raw=JSON.stringify({data,savedAt:stamp,kind:'conflict'});localStorage.setItem(copyKey,raw);
          await store.save(JSON.stringify(data));await store.save(JSON.stringify(data));
          assert(localStorage.getItem(copyKey)===raw,'unchanged autosaves rewrote the original copy/time');
          store.preserve(JSON.stringify({manualSelected:-1,blocks:[{end:4,start:0,text:'One box'}],lyrics:'One box'}));
          assert(localStorage.getItem(copyKey)===raw,'selection/key-order changes refreshed a recovery time');
          const reloaded=new SessionStore(key);assert(reloaded.restore().lyrics==='One box'&&reloaded.conflict,'reload lost local conflict');
          assert(reloaded.recoveries().length===1&&reloaded.recoveries()[0].key===copyKey&&reloaded.recoveries()[0].savedAt===stamp,'reload made an unchanged draft look newly saved');
          await reloaded.save(JSON.stringify(data));assert(reloaded.recoveries().length===1,'new writer duplicated an unchanged recovery');
          const edited={...data,lyrics:'Actually edited',blocks:[{text:'Actually edited',start:0,end:4}]};await reloaded.save(JSON.stringify(edited));
          assert(reloaded.recoveries().length===2&&reloaded.recoveries().some(item=>item.data.lyrics==='Actually edited'&&item.savedAt!==stamp),'real edit did not receive its own saved time');
          assert(JSON.parse(localStorage.getItem(copyKey)).savedAt===stamp,'real edit changed the older copy');
          await reloaded.save(JSON.stringify(edited),true);
          assert(reloaded.recoveries().some(item=>item.kind==='previous'&&item.data.lyrics==='Other tab'&&item.savedAt===stamp),'takeover replaced the shared project original saved time');
          const immutable=localStorage.getItem(copyKey),normalized={...data,style:{weight:800}};
          store.preserve(JSON.stringify(normalized));const normalizedCopy=store.recoveries().find(item=>item.data.style?.weight===800);
          assert(localStorage.getItem(copyKey)===immutable&&normalizedCopy&&normalizedCopy.key!==copyKey,'same-writer normalization rewrote a saved identifier/time');
          const count=store.recoveries().length;store.preserve(JSON.stringify(normalized));assert(store.recoveries().length===count,'normalization created repeated versions');
          store.preserve(JSON.stringify({...normalized,blocks:[{text:'A real later edit',start:0,end:4}]}));
          assert(localStorage.getItem(copyKey)===immutable&&JSON.parse(localStorage.getItem(normalizedCopy.key)).data.blocks[0].text==='One box','later edit mutated an older recovery copy');
          for(const bad of [undefined,'not a date']){
            const legacyKey=key+'.recovery.legacy-'+String(bad),legacyData={lyrics:'Legacy '+String(bad),blocks:[]};
            localStorage.setItem(legacyKey,JSON.stringify({data:legacyData,savedAt:bad}));
            const before=localStorage.getItem(legacyKey);reloaded.preserve(JSON.stringify(legacyData));
            assert(localStorage.getItem(legacyKey)===before&&reloaded.recoveries().find(item=>item.key===legacyKey)?.savedAt===null,'legacy unknown time was invented or copy hidden');
          }
          localStorage.setItem(key,'damaged legacy shared save');const damaged=new SessionStore(key);const repaired=await damaged.save(JSON.stringify(edited),true);
          assert(repaired.ok&&JSON.parse(localStorage.getItem(key)).lyrics==='Actually edited','explicit takeover could not replace a damaged legacy shared save');
          for(const storage of [localStorage,sessionStorage])for(const name of Object.keys(storage))if(name.startsWith(key))storage.removeItem(name);
        ''')
        test('QAV2-06 preview storage scopes and legacy migration', '''
          const {SessionStore,sessionKey}=await import('/session-store.js');
          assert(sessionKey('/preview/one/')!==sessionKey('/preview/two/'),'preview paths share drafts');
          assert(sessionKey('/preview/one/index.html')===sessionKey('/preview/one/'),'index alias storage mismatch');
          const legacy='qa.migration.'+crypto.randomUUID(),fresh=legacy+'.new';
          localStorage.setItem(legacy,JSON.stringify({lyrics:'Legacy saved text',blocks:[]}));
          const store=new SessionStore(fresh,legacy);assert(store.restore().lyrics==='Legacy saved text','legacy preview not migrated');
          assert(localStorage.getItem(legacy),'legacy copy removed');localStorage.removeItem(legacy);localStorage.removeItem(fresh);
          qa.pauseAutosaveTimer();qa.reset([{text:'Tab A',start:0,end:1}],{lyrics:'Tab A'});await qa.autosave(true);
        ''')
        first_window=request('GET',f'/session/{session}/window')
        js("window.open('about:blank','_blank'); return null;")
        second_window=next(handle for handle in request('GET',f'/session/{session}/window/handles') if handle!=first_window)
        request('POST',f'/session/{session}/window',{'handle':second_window})
        request('POST',f'/session/{session}/url',{'url':f'http://127.0.0.1:{server.server_port}/'})
        test('QAV2-06 second tab restores initial shared project', '''
          qa.pauseAutosaveTimer();assert(qa.state().blocks[0].text==='Tab A','second tab did not restore shared project');
        ''')
        request('POST',f'/session/{session}/window',{'handle':first_window})
        test('QAV2-06 first tab edits independently', '''
          const input=document.getElementById('lyrics');input.value='A unsaved';input.dispatchEvent(new Event('input',{bubbles:true}));
        ''')
        request('POST',f'/session/{session}/window',{'handle':second_window})
        test('QAV2-06 second tab respects prior saves and explicitly takes over', '''
          qa.reset([{text:'Tab B',start:0,end:1}],{lyrics:'Tab B'});await qa.autosave();
          if(JSON.parse(localStorage.getItem(qa.STORAGE_KEY)).blocks[0].text!=='Tab B') {
            assert(qa.sessionStore.conflict,'second tab silently ignored a writer');await qa.autosave(true);
          }
          assert(JSON.parse(localStorage.getItem(qa.STORAGE_KEY)).blocks[0].text==='Tab B','second tab save failed');
        ''')
        request('POST',f'/session/{session}/window',{'handle':first_window})
        test('QAV2-06 conflicting tab preserves local draft without overwriting', '''
          await new Promise(r=>setTimeout(r,100));assert(qa.sessionStore.conflict,'other writer not detected');
          assert(!document.getElementById('storageNotice').classList.contains('hidden'),'conflict warning missing');
          await qa.autosave();assert(JSON.parse(localStorage.getItem(qa.STORAGE_KEY)).blocks[0].text==='Tab B','conflict overwrote shared save');
          assert(qa.state().lyrics==='A unsaved'&&qa.sessionStore.recoveries().length,'local recovery missing');
          const copy=qa.sessionStore.recoveries().find(item=>item.data.lyrics==='A unsaved');assert(copy,'conflict copy missing before reload');
          const value=JSON.parse(localStorage.getItem(copy.key));value.savedAt='2002-02-02T02:02:02.000Z';localStorage.setItem(copy.key,JSON.stringify(value));
          sessionStorage.setItem('qa.expectedRecoveryTime',JSON.stringify({key:copy.key,savedAt:value.savedAt,count:qa.sessionStore.recoveries().length}));
        ''')
        request('POST',f'/session/{session}/refresh',{})
        test('QAV2-06 local conflict survives reload and explicit takeover preserves both versions', '''
          qa.pauseAutosaveTimer();assert(qa.state().lyrics==='A unsaved','reload discarded conflicting tab');
          assert(qa.sessionStore.conflict&&!document.getElementById('storageNotice').classList.contains('hidden'),'reload lost conflict warning');
          const expected=JSON.parse(sessionStorage.getItem('qa.expectedRecoveryTime')),copy=qa.sessionStore.recoveries().find(item=>item.key===expected.key);
          assert(copy?.savedAt===expected.savedAt&&qa.sessionStore.recoveries().length===expected.count,'actual reload refreshed or duplicated an unchanged conflict copy');
          const label=[...document.getElementById('recoveryDraft').options].find(option=>option.value===expected.key);assert(label?.textContent.includes(new Date(expected.savedAt).toLocaleString()),'reload picker replaced the saved time');sessionStorage.removeItem('qa.expectedRecoveryTime');
          await document.getElementById('takeOverAutosave').onclick();
          assert(JSON.parse(localStorage.getItem(qa.STORAGE_KEY)).lyrics==='A unsaved','explicit takeover did not save');
          assert(qa.sessionStore.recoveries().some(item=>item.data.blocks[0]?.text==='Tab B'),'other saved version not preserved');
        ''')
        request('POST',f'/session/{session}/window',{'handle':second_window})
        test('QAV2-06 other tab remains protected after takeover', '''
          await new Promise(r=>setTimeout(r,100));assert(qa.sessionStore.conflict,'takeover not detected');
          await qa.autosave();assert(JSON.parse(localStorage.getItem(qa.STORAGE_KEY)).lyrics==='A unsaved','old tab overwrote takeover');
        ''')
        request('DELETE',f'/session/{session}/window')
        request('POST',f'/session/{session}/window',{'handle':first_window})
        test('104-LS08 recovery labels distinguish same-time drafts and preview safely before opening', '''
          qa.pauseAutosaveTimer();const before=qa.state();
          const stamp='2026-11-28T01:54:20.000Z';
          const copies=[{id:'qa-label-a',kind:'conflict',text:'TAB A CAPTION <img src=x>'},{id:'qa-label-b',kind:'previous',text:'TAB B CAPTION'},{id:'qa-label-legacy',text:'LEGACY CAPTION'},{id:'qa-label-unknown',text:'UNKNOWN TIME',unknown:true}];
          for(const copy of copies){const value={savedAt:copy.unknown?'invalid old time':stamp,data:{mediaName:'qa-12-second.wav',lyrics:copy.text,blocks:[{text:copy.text,start:0,end:4},{text:'Second',start:4,end:8}],manualDraft:[{text:'Draft '+copy.text,start:8,end:12}]}};if(copy.kind)value.kind=copy.kind;localStorage.setItem(qa.STORAGE_KEY+'.recovery.'+copy.id,JSON.stringify(value));}
          await qa.autosave(true);const picker=document.getElementById('recoveryDraft');
          const options=copies.map(copy=>[...picker.options].find(option=>option.value.endsWith(copy.id)));
          assert(options.every(Boolean)&&new Set(options.map(option=>option.textContent)).size===4,'same-time recovery labels are ambiguous');
          assert(options[0].textContent.includes('Conflict copy')&&options[0].textContent.includes('TAB A CAPTION')&&options[1].textContent.includes('Previous version')&&options[2].textContent.includes('Saved copy'),'source markers or snippets missing');
          document.getElementById('browserRecovery').open=true;
          picker.value=options[3].value;picker.dispatchEvent(new Event('change',{bubbles:true}));assert(options[3].textContent.includes('Original time unknown')&&document.getElementById('recoveryPreview').textContent.includes('Saved: Original time unknown'),'unknown time is not explained in picker/preview');
          picker.value=options[0].value;picker.dispatchEvent(new Event('change',{bubbles:true}));
          const preview=document.getElementById('recoveryPreview');assert(preview.textContent.includes('TAB A CAPTION <img src=x>')&&preview.textContent.includes('00:00.00')&&preview.textContent.includes('qa-label-a')&&!preview.querySelector('img'),'draft preview missing, unsafe or unidentifiable');
          assert(JSON.stringify(qa.state())===JSON.stringify(before),'preview altered current project');
          picker.value=options[1].value;picker.dispatchEvent(new Event('change',{bubbles:true}));assert(preview.textContent.includes('TAB B CAPTION')&&preview.textContent.includes('Draft TAB B CAPTION'),'preview does not follow selection');
          await qa.autosave(true);assert(picker.value===options[1].value,'autosave reset the chosen recovery');
          document.getElementById('restoreRecovery').click();assert(qa.state().blocks[0].text==='TAB B CAPTION','opened the wrong recovery');
          qa.undo();assert(JSON.stringify(qa.state())===JSON.stringify(before),'opening recovery is not undoable');
          assert(qa.sessionStore.recoveries().some(item=>item.kind==='previous'&&item.data.lyrics===before.lyrics),'opening recovery did not preserve prior project marker');
        ''')
        test('104 clear current project explains and retains recovery copies', '''
          qa.reset([{text:'Keep timed line',start:0,end:2}],{lyrics:'Keep lyrics',manualDraft:[{text:'Keep draft',start:2,end:4}]});
          document.querySelector('[data-manual-row="0"]').click();
          const before=qa.state(),count=qa.sessionStore.recoveries().length;let message='';const original=window.confirm;window.confirm=text=>{message=text;return true;};
          try{document.getElementById('clearAll').click();}finally{window.confirm=original;}
          assert(message.includes('recovery copies are kept')&&document.getElementById('clearProjectHint').textContent.includes('recovery copies are kept'),'clear scope is unclear');
          assert(!qa.state().blocks.length&&!qa.state().lyrics&&qa.sessionStore.recoveries().length>=count,'clear removed recovery copies');
          assert(document.getElementById('status').textContent.includes('recovery copies are kept'),'clear status implies all data erased');
          qa.undo();assert(JSON.stringify(qa.state())===JSON.stringify(before),'clear Undo did not restore project');
        ''')
        errors=request('POST', f'/session/{session}/log', {'type':'browser'})
        runtime=[entry for entry in errors if entry['level']=='SEVERE' and ('Uncaught' in entry['message'] or 'SyntaxError' in entry['message'])]
        assert not runtime, runtime
        screenshot=request('GET', f'/session/{session}/screenshot')
        (ARTIFACTS/'regression.png').write_bytes(base64.b64decode(screenshot))
        print('All browser regressions passed.',flush=True)
    finally:
        if session:
            try: request('DELETE', f'/session/{session}')
            except Exception: pass
        driver.terminate(); server.shutdown()

if __name__ == '__main__': main()
