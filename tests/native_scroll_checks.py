"""Native input checks, called by browser_regressions.py (no app wheel hooks)."""
import time


def run(request, js, test, session):
    test('native scroll setup', '''
      qa.reset(Array.from({length:30},(_,i)=>({text:'Caption '+i,start:0,end:12})));
      window.scrollReference=document.createElement('div');
      scrollReference.style.cssText='position:fixed;left:20px;top:200px;width:200px;height:200px;overflow:auto;z-index:9999;background:#15171d';
      scrollReference.innerHTML='<div style="height:1200px">Native scroll reference</div>';
      document.body.append(scrollReference);
      window.scrollStateBefore=JSON.stringify(qa.state());
      window.wheelSamples=[];
      window.recordWheel=e=>wheelSamples.push({delta:e.deltaY,prevented:e.defaultPrevented});
      document.addEventListener('wheel',recordWheel,{passive:true});
    ''')

    def setup(tab, direction, remaining=0, reference=False):
        js('''document.getElementById('tab-'''+tab+'''').click();
          for(const el of document.querySelectorAll('.tab-content.active .more-style'))el.open=true;
          if('''+str(tab == 'style').lower()+''')document.getElementById('armenianFontSamples').open=true;
          document.querySelector('.right-panel').scrollIntoView({block:'center',behavior:'instant'});''')
        time.sleep(.15)  # Let the trailing inset and scroll tree settle before input.
        js('''const s='''+('scrollReference' if reference else "document.querySelector('.tab-panel-body')")+''';
          s.scrollTop='''+('s.scrollHeight' if direction > 0 and remaining == 0 else ('s.scrollHeight-s.clientHeight-' if direction > 0 else '')+str(remaining))+''';wheelSamples.length=0;''')
        time.sleep(.6)  # End the preceding input transaction and commit the new edge.
        point = js('''const s='''+('scrollReference' if reference else "document.querySelector('.tab-panel-body')")+''',r=s.getBoundingClientRect(),c=document.querySelector('.right-panel').getBoundingClientRect();
          return {x:r.left+8,y:r.top+80,page:scrollY,top:s.scrollTop,max:s.scrollHeight-s.clientHeight,
            card:[c.x,c.y+scrollY,c.width,c.height]};''')
        if remaining == 0 and point['max'] > 0:
            # Reach the edge through native input, as a user does. Programmatic
            # scrollTop alone can leave a fractional compositor offset pending.
            wheel(point,direction*20)
            point.update(read(reference))
            js('wheelSamples.length=0')
        return point

    def read(reference=False):
        return js('''const s='''+('scrollReference' if reference else "document.querySelector('.tab-panel-body')")+''',c=document.querySelector('.right-panel').getBoundingClientRect();
          return {page:scrollY,top:s.scrollTop,card:[c.x,c.y+scrollY,c.width,c.height],events:wheelSamples};''')

    def wheel(point, delta):
        request('POST', f'/session/{session}/actions', {'actions': [{'type': 'wheel', 'id': 'native-wheel', 'actions': [
            {'type': 'scroll', 'x': round(point['x']), 'y': round(point['y']), 'deltaX': 0, 'deltaY': delta, 'duration': 80}]}]})
        time.sleep(.2)

    def continuous(point, direction):
        # CDP synthesizes a continuous stream of trusted, high frequency wheel
        # input through Chrome's compositor, rather than JS WheelEvent dispatch.
        request('POST', f'/session/{session}/goog/cdp/execute', {'cmd': 'Input.synthesizeScrollGesture', 'params': {
            'x': point['x'], 'y': point['y'], 'yDistance': -direction * 240,
            'gestureSourceType': 'mouse', 'speed': 300, 'preventFling': True}})
        time.sleep(.2)

    def unchanged(before, after):
        assert all(abs(a-b) < 1 for a,b in zip(before['card'],after['card'])), 'Panel geometry changed'
        assert after['events'] and not any(e['prevented'] for e in after['events']), 'Wheel input was cancelled'

    for tab in ['selected', 'style', 'edit', 'list']:
        for direction in [1, -1]:
            before = setup(tab, direction)
            for _ in range(4):
                wheel(before, direction * 20)
            after = read()
            assert abs(after['page']-before['page']-direction*80) < 2, (tab,direction,before,after)
            assert abs(after['top']-before['top']) < 1, 'Edge wheel moved panel content'
            unchanged(before, after)
        print('PASS native small wheel steps hand off at both edges: '+tab, flush=True)

    for direction in [1, -1]:
        before = setup('style', direction, remaining=100)
        wheel(before, direction*20)
        after = read()
        assert abs(after['page']-before['page']) < 1, 'Page moved before panel edge'
        assert abs(after['top']-before['top']-direction*20) < 2, 'Panel no longer scrolls normally'
        unchanged(before,after)
        for remaining in [0,25]:
            reference_before=setup('style',direction,remaining,reference=True)
            continuous(reference_before,direction)
            reference_after=read(reference=True)
            before=setup('style',direction,remaining)
            continuous(before,direction)
            after=read()
            unchanged(before,after)
            page_delta=after['page']-before['page']
            reference_delta=reference_after['page']-reference_before['page']
            assert abs(page_delta-reference_delta)<5, ('Continuous gesture differs from native reference',direction,remaining,page_delta,reference_delta)
            if not remaining:
                assert page_delta*direction>200, 'Continuous gesture started at edge was trapped'
            else:
                assert abs(after['top']-before['top']-direction*25)<2, 'Gesture did not reach panel edge'
                if abs(page_delta)<1:
                    print('NOTE Chrome latches a continuous gesture begun inside the scroller until it ends; same result in plain native reference. Direction: '+str(direction),flush=True)
        print('PASS native continuous input matches reference: '+str(direction),flush=True)

    test('native scrolling preserves style state and short tabs hand off', '''
      assert(JSON.stringify(qa.state())===scrollStateBefore,'Scrolling changed project or global style');
      qa.reset([{text:'Short',start:0,end:12}]);qa.setActiveTab('list');
    ''')
    for direction in [1,-1]:
        before=setup('list',direction)
        assert before['max']==0,'Expected a tab with no internal overflow'
        wheel(before,direction*20)
        after=read()
        assert abs(after['page']-before['page']-direction*20)<2,'Fitting tab trapped wheel input'
        unchanged(before,after)
    js("scrollReference.remove();document.removeEventListener('wheel',recordWheel)")
    print('PASS native fitting tab scrolls page in both directions',flush=True)
