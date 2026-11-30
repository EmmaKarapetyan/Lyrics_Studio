"""Real keyboard, mouse and touch checks for width history and preview playback."""
import time


def run(request, js, test, keys, session, width_checks=True):
    def shortcut(key, shift=False):
        modifiers=['\ue009']+(['\ue008'] if shift else [])
        actions=[{'type':'keyDown','value':value} for value in modifiers]
        actions += [{'type':'keyDown','value':key},{'type':'keyUp','value':key}]
        actions += [{'type':'keyUp','value':value} for value in reversed(modifiers)]
        request('POST',f'/session/{session}/actions',{'actions':[{'type':'key','id':'history-keys','actions':actions}]})

    def click(selector):
        el=request('POST',f'/session/{session}/element',{'using':'css selector','value':selector})['element-6066-11e4-a52e-4f735466cecf']
        request('POST',f'/session/{session}/element/{el}/click',{})

    def width(label, field, value, preview):
        test(label, f'''
          assert(document.getElementById('{field}').value==='{value}','Width field did not restore: '+document.getElementById('{field}').value);
          const node=document.querySelector('.subtitle-overlay');assert(node,'Caption missing');
          const width=parseFloat(node.style.width)/qa.getMediaBounds().width*100;
          assert(Math.abs(width-{preview})<.05,'Preview width is '+width+' instead of {preview}');
        ''')

    for tab,field,original,preview_before in ([('selected','editWidth',65,65),('style','styleWidth',80,65)] if width_checks else []):
        for outside in [False,True]:
            test('width history setup '+tab+str(outside), '''
              document.activeElement?.blur();document.getElementById('video').pause();
              qa.reset([{text:'Width test',start:0,end:12,width:65}],{style:{width:80,size:36,x:50,y:50}});
              document.getElementById('video').currentTime=.1;qa.renderPreview();
              qa.setActiveTab('''+repr(tab)+''');
            ''')
            keys('#'+field,'\ue009a\ue00040\ue007')
            width('width committed '+tab+str(outside),field,40,40)
            if outside: click('#clock')
            shortcut('z')
            width('width Ctrl+Z '+tab+str(outside),field,original,preview_before)
            shortcut('z',shift=True)
            width('width Ctrl+Shift+Z '+tab+str(outside),field,40,40)
            keys('#'+field,'\ue009a\ue00050\ue007')
            shortcut('z')
            width('width fresh history after Redo '+tab+str(outside),field,40,40)
            shortcut('y')
            width('width Ctrl+Y '+tab+str(outside),field,50,50)

    test('preview input setup', '''
      document.activeElement?.blur();
      const bytes=await(await fetch('/tests/fixtures/clock.webm')).arrayBuffer();
      await qa.loadMedia(new File([bytes],'clock.webm',{type:'video/webm'}));
      const video=document.getElementById('video');await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
      // Loop this short fixture so browser-driver latency cannot turn a play
      // assertion into an unrelated end-of-media pause.
      video.loop=true;video.pause();video.currentTime=.1;await qa.waitForMedia(video,'seeked',()=>!video.seeking);
      qa.reset([{text:'Drag or tap',start:0,end:video.duration}],{style:{x:50,y:50,size:24}});qa.setActiveTab('selected');
      window.playbackEvents=[];video.addEventListener('play',()=>playbackEvents.push('play'));video.addEventListener('pause',()=>playbackEvents.push('pause'));
    ''')

    def image_point(caption=False):
        js("document.getElementById('videoWrap').scrollIntoView({block:'center',behavior:'instant'})")
        return js("const r=document.querySelector("+repr('.subtitle-overlay' if caption else '#videoWrap')+").getBoundingClientRect();return {x:r.left+r.width*"+('.5' if caption else '.15')+",y:r.top+r.height*"+('.5' if caption else '.15')+"}")

    def pointer(point, kind='mouse', move=0):
        actions=[{'type':'pointerMove','x':round(point['x']),'y':round(point['y'])},
                 {'type':'pointerDown','button':0},{'type':'pause','duration':30}]
        if move: actions.append({'type':'pointerMove','x':round(point['x']+move),'y':round(point['y']+10),'duration':180})
        actions.append({'type':'pointerUp','button':0})
        request('POST',f'/session/{session}/actions',{'actions':[{'type':'pointer','id':'preview-'+kind,'parameters':{'pointerType':kind},'actions':actions}]})

    def check_playback(label, action, toggle, playing=False):
        test('prepare '+label, '''
          const video=document.getElementById('video');video.pause();video.currentTime=.1;
          await qa.waitForMedia(video,'seeked',()=>!video.seeking);
          '''+('await video.play();' if playing else '')+'''
          await new Promise(r=>setTimeout(r,100));playbackEvents.length=0;
        ''')
        action()
        time.sleep(.1)
        result=js("const v=document.getElementById('video');return {paused:v.paused,time:v.currentTime,duration:v.duration,ended:v.ended,events:playbackEvents}")
        assert result['paused'] == (playing if toggle else not playing),(label,result)
        assert len(result['events']) == (1 if toggle else 0),(label,'Extra playback toggle',result)
        print('PASS '+label,flush=True)

    check_playback('preview play button',lambda:click('#previewPlay'),True)
    check_playback('mouse image click toggles once',lambda:pointer(image_point()),True)
    check_playback('caption click toggles once',lambda:pointer(image_point(True)),True)
    check_playback('touch image tap toggles once',lambda:pointer(image_point(),kind='touch'),True)
    check_playback('mouse image click pauses once',lambda:pointer(image_point()),True,playing=True)
    check_playback('touch image tap pauses once',lambda:pointer(image_point(),kind='touch'),True,playing=True)
    check_playback('caption drag never toggles',lambda:pointer(image_point(True),move=35),False)
    check_playback('blank image drag never toggles',lambda:pointer(image_point(),move=35),False)
    check_playback('touch drag never toggles',lambda:pointer(image_point(),kind='touch',move=35),False)
    check_playback('caption drag preserves playing state',lambda:pointer(image_point(True),move=35),False,playing=True)
    check_playback('mute does not toggle playback',lambda:click('#previewMute'),False)
    check_playback('seek does not toggle playback',lambda:click('#previewSeek'),False)
    check_playback('fullscreen control does not toggle playback',lambda:click('#fullscreen'),False)
    check_playback('exit fullscreen does not toggle playback',lambda:click('#fullscreen'),False)
    check_playback('speed menu does not toggle playback',lambda:(click('#previewMore'),click('#previewMenu [data-rate="1.5"]')),False)
    js("document.getElementById('video').playbackRate=1;document.getElementById('video').pause();document.getElementById('video').currentTime=.1")
    test('prepare video keyboard focus', "document.getElementById('video').tabIndex=0;document.getElementById('video').focus()")
    check_playback('Space on focused video toggles once',lambda:keys('#video',' '),True)
    js("document.activeElement.blur()")
    check_playback('Space on page toggles once',lambda:keys('body',' '),True)
    check_playback('Space in lyrics keeps typing',lambda:keys('#lyrics',' '),False)
    check_playback('Space on play button activates it once',lambda:keys('#previewPlay',' '),True)
    js("document.getElementById('video').pause();document.getElementById('video').currentTime=.1")
    test('prepare global handle drag', "qa.reset([{text:'Global drag',start:0,end:12}],{style:{x:50,y:50}});qa.setActiveTab('style')")
    check_playback('global position handle never toggles playback',lambda:pointer(js("document.getElementById('videoWrap').scrollIntoView({block:'center',behavior:'instant'});const r=document.getElementById('globalPositionHandle').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}"),move=30),False)
    js("document.getElementById('video').pause();document.activeElement.blur()")
    test('restore media fixture after interaction checks', '''
      const bytes=await(await fetch('/fixture.wav')).arrayBuffer();
      await qa.loadMedia(new File([bytes],'fixture.wav',{type:'audio/wav'}));
      const video=document.getElementById('video');await qa.waitForMedia(video,'loadeddata',()=>video.readyState>=2);
      video.loop=false;video.removeAttribute('tabindex');qa.reset([]);
    ''')
