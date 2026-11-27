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
    blocks = sanitizeBlocks(cues); selected = blocks.length ? 0 : -1;
    lyrics.value = options.lyrics ?? cues.map(b => b.text).join('\\n');
    manualDraft = []; savedMediaName = options.mediaName ?? ''; undoStack.length = 0; redoStack.length = 0;
    applyStyle(options.style || DEFAULT_STYLE); selectionOverride = -1; renderManualDraft(); renderAll();
  },
  fmt, loadMedia, sanitizeBlocks, renderAll, renderPreview, setZoom, setActiveTab, moveLine,
  snapshot, undo, redo, autosave, startTapAlong, finishTapAlong,
  simulateTap: () => { const b = blocks[0]; b.start = 1; b.end = 4.9; tap.pending.delete(0); tap.position = 1; },
  deferAI: () => { const original = loadAligner; let resolve; loadAligner = () => new Promise(r => resolve=r); return () => { loadAligner=original; resolve(); }; },
  deferConverter: () => { const original = loadFFmpeg; loadFFmpeg = () => new Promise(() => {}); return () => {loadFFmpeg=original;}; },
  captureExport: () => { const original = downloadFile; let result; downloadFile = (blob,name,type) => { if(type==='video/mp4')result={blob,name}; else original(blob,name,type); }; return {get:()=>result,restore:()=>{downloadFile=original;}}; },
  recordCanvasVideo, drawCaptions, waitForMedia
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
          qa.loadMedia(new File([bytes], 'fixture.wav', {type:'audio/wav'}));
          await qa.waitForMedia(video, 'loadedmetadata', () => video.readyState >= 1);
          assert(video.duration === 12, 'fixture duration');
          assert(document.getElementById('styleX'), 'global controls exist');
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
          assert(nodes[0].style.top!==nodes[1].style.top,'captions not stacked');
          const {captionLayouts}=await import('/caption-layout.js');
          const canvas=document.createElement('canvas'); const ctx=canvas.getContext('2d');
          const bounds=document.getElementById('videoWrap').getBoundingClientRect();
          const layouts=captionLayouts(ctx,qa.state().blocks,qa.state().style,bounds.width,bounds.height);
          assert(layouts.length===2 && layouts[0].y!==layouts[1].y,'canvas overlap');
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
          field.value='QA DRAFT ONLY';field.dispatchEvent(new Event('input',{bubbles:true}));qa.autosave();
          const saved=JSON.parse(localStorage.getItem('lyricsStudio.session.v1'));
          assert(saved.manualDraft[0].text==='QA DRAFT ONLY','autosave dropped draft');
          document.getElementById('saveProject').click();
        ''')
        # A real navigation verifies restoration, not just serialization.
        request('POST', f'/session/{session}/refresh', {})
        test('LS-15 draft restored after reload', '''
          assert(qa.state().manualDraft[0].text==='QA DRAFT ONLY','reload dropped draft');
          assert(document.querySelector('[data-manual-text="0"]').value==='QA DRAFT ONLY','draft editor not restored');
          const bytes=await(await fetch('/fixture.wav')).arrayBuffer();qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));
          await qa.waitForMedia(document.getElementById('video'),'loadedmetadata',()=>document.getElementById('video').readyState>=1);
        ''')
        test('R3 global inheritance, cue override, drag and undo', '''
          qa.reset([{text:'One',start:0,end:4},{text:'Override',start:0,end:4,x:75,y:30}]);
          const video=document.getElementById('video');video.currentTime=1;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);qa.setActiveTab('style');qa.renderPreview();
          const input=document.getElementById('styleX');input.value=35;input.dispatchEvent(new Event('input',{bubbles:true}));
          assert(qa.state().style.x===35 && qa.state().blocks[0].x===undefined && qa.state().blocks[1].x===75,'inheritance or override');
          const layer=document.getElementById('overlay'), node=layer.querySelector('[data-cue-id]'), r=node.getBoundingClientRect();
          node.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,clientX:r.left+5,clientY:r.top+5,pointerId:6}));
          layer.dispatchEvent(new PointerEvent('pointermove',{clientX:r.left+35,clientY:r.top+20,pointerId:6}));
          layer.dispatchEvent(new PointerEvent('pointerup',{pointerId:6}));
          assert(qa.state().style.x>35 && qa.state().blocks[1].x===75,'global drag changed cue');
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
        test('LS-17 adding at EOF creates visible positive span', '''
          const video=document.getElementById('video');video.currentTime=12;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);document.getElementById('addBlock').click();
          const b=qa.state().blocks.at(-1);assert(b.start<12 && b.end>b.start && b.end<=12,'zero length cue at EOF');
        ''')
        test('LS-08 focused button retains native Space activation', '''
          const button=document.getElementById('undo');button.focus();
          const event=new KeyboardEvent('keydown',{bubbles:true,cancelable:true,code:'Space',key:' '});button.dispatchEvent(event);
          assert(!event.defaultPrevented && document.activeElement===button,'Space hijacked');
        ''')
        test('LS-11 Play line stops at cue end', '''
          qa.reset([{text:'One',start:0,end:.25},{text:'Two',start:.25,end:4}]);
          document.querySelector('[data-play]').click(); await new Promise(r=>setTimeout(r,700));
          const video=document.getElementById('video');assert(video.paused && Math.abs(video.currentTime-.25)<.02,'Play line ran into next caption');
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
        test('LS-03 actual canvas recording retains opening and overlap captions', '''
          // A short, real video fixture generated inside the browser.
          const source=document.createElement('canvas');source.width=320;source.height=180;
          const sourceCtx=source.getContext('2d'), stream=source.captureStream(30), chunks=[];
          sourceCtx.fillStyle='#103050';sourceCtx.fillRect(0,0,320,180);
          const audioContext=new AudioContext(), destination=audioContext.createMediaStreamDestination(), oscillator=audioContext.createOscillator();
          oscillator.connect(destination);oscillator.start();stream.addTrack(destination.stream.getAudioTracks()[0]);
          const recorder=new MediaRecorder(stream,{mimeType:'video/webm'});
          recorder.ondataavailable=e=>chunks.push(e.data);
          const stopped=new Promise(r=>recorder.onstop=r);
          recorder.start(); const start=performance.now();
          await new Promise(resolve=>{
            const tick=()=>{const t=(performance.now()-start)/1000;sourceCtx.fillStyle=t<.5?'#103050':t<1?'#502010':'#105020';sourceCtx.fillRect(0,0,320,180);if(t<1.6)requestAnimationFrame(tick);else resolve()};tick();
          });recorder.stop();await stopped;stream.getTracks().forEach(t=>t.stop());oscillator.stop();await audioContext.close();
          const file=new File(chunks,'clock.webm',{type:'video/webm'});window.qaFixture=file;
          qa.loadMedia(file);const video=document.getElementById('video');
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
        test('LS-18 export locks source changes and cancels during converter loading', '''
          const originalName=qa.state().savedMediaName;
          const restore=qa.deferConverter();const button=document.getElementById('exportVideo');
          const job=button.onclick({preventDefault(){},stopPropagation(){}});
          const limit=performance.now()+10000;
          while(!document.getElementById('status').textContent.includes('Loading the MP4 converter')){
            if(performance.now()>limit)throw Error('recording did not finish');await new Promise(r=>setTimeout(r,100));
          }
          assert(document.getElementById('media').disabled,'source picker is unlocked');
          qa.loadMedia(new File(['bad'],'replacement.mp4',{type:'video/mp4'}));
          assert(qa.state().savedMediaName===originalName,'source changed during export');
          document.getElementById('cancelExport').click();await job;restore();
          assert(!button.disabled && !document.getElementById('media').disabled,'cancel did not unlock');
        ''')
        if args.mp4:
            test('full MP4 conversion with original audio and sampled caption boundary', '''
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
              }
              const decoded=await new AudioContext().decodeAudioData(await result.blob.arrayBuffer());
              assert(decoded.length>1000 && decoded.getChannelData(0).some(v=>Math.abs(v)>.01),'original audio missing');
            ''')
        test('LS-02 unreadable media releases export lock', '''
          qa.loadMedia(new File(['unreadable'],'bad.mp4',{type:'video/mp4'}));
          await new Promise(r=>setTimeout(r,500));
          // Disable modal alert in this automated failure-path test.
          window.alert=()=>{};
          await document.getElementById('exportVideo').onclick({preventDefault(){},stopPropagation(){}});
          assert(!document.getElementById('exportVideo').disabled && !document.getElementById('clearAll').disabled,'export stayed locked');
          assert(document.getElementById('status').textContent.includes('Export error'),'missing media error');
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
