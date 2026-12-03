/* Incoming calls have their own wake path; the lock underneath stays locked. */
'use strict';
window.T551MCalls = (() => {
    const live = new Set(['dialing','ringing-out','ringing-in','waiting','active','held']);
    let showing=false, ringing=new Set(), guardUntil=0, booted=false;
    const guarded=new WeakSet();
    const listeners=new Set();
    let latest=null, stream=null, streaming=false, pollTimer=null, polling=false, stopped=false;
    // Incoming calls that end before anyone answers. The modem reports a
    // distinct StateReason for a local decline, but snapshots discard ended
    // calls, so the phone frame marks its own decline here instead.
    const MISSED_MAX=10, REJECT_TTL=120000;
    let candidates=new Map(), missed=[];
    const rejected=new Map();
    try {
        const saved=JSON.parse(sessionStorage.getItem('e5.missed.calls')||'[]');
        if(Array.isArray(saved))
            missed=saved.filter(e=>e&&e.id!=null&&Number.isFinite(e.at)).slice(0,MISSED_MAX);
    } catch(_) {}
    function announceMissed() {
        try { sessionStorage.setItem('e5.missed.calls', JSON.stringify(missed)); } catch(_) {}
        try { window.dispatchEvent(new CustomEvent('e5-missed-calls',{detail:{missed:missed.slice()}})); } catch(_) {}
    }
    function noteRejected(id) {
        if(id!=null) rejected.set(String(id),Date.now());
    }
    function clearMissed() {
        if(!missed.length)return;
        missed=[];announceMissed();
    }
    function track(calls,incoming,now) {
        for(const c of incoming) {
            const id=String(c.id);
            if(!candidates.has(id))
                candidates.set(id,{id,number:c.number||'',sim:c.sim||'',at:now});
        }
        let changed=false;
        for(const [id,item] of candidates) {
            const call=calls.find(c=>String(c.id)===id);
            if(call&&(call.state==='active'||call.state==='held')) {
                candidates.delete(id);rejected.delete(id);
            } else if(!call) {
                if(!rejected.has(id)) {
                    missed=[item,...missed.filter(e=>e.id!==id)].slice(0,MISSED_MAX);
                    changed=true;
                }
                candidates.delete(id);rejected.delete(id);
            }
        }
        for(const [id,at] of rejected)
            if(now-at>REJECT_TTL)rejected.delete(id);
        if(changed)announceMissed();
    }
    const active=()=>showing;
    function attach(frame) {
        const doc=frame.contentDocument;
        if(!doc||guarded.has(doc))return;
        guarded.add(doc);
        for(const type of ['touchstart','touchend','pointerdown','pointerup','mousedown','mouseup','click'])
            frame.contentWindow.addEventListener(type,event=>{
                if(showing && (blank || performance.now()<guardUntil || last?.screen?.touch===false)) {
                    event.preventDefault();event.stopImmediatePropagation();
                }
            },{capture:true,passive:false});
    }
    function update(data) {
        if(data.error || !Array.isArray(data.calls))return;
        const calls=data.calls.filter(c=>live.has(c.state));
        const incoming=calls.filter(c=>c.state==='ringing-in'||c.state==='waiting');
        const fresh=incoming.some(c=>!ringing.has(String(c.id)));
        ringing=new Set(incoming.map(c=>String(c.id)));
        track(calls,incoming,Date.now());
        if(incoming.length && (fresh || (!showing && !blank))) {
            if(blank && data.wake===false)return;
            if(blank)setBlank(false);
            if(T551MPower.isOpen())T551MPower.close();
            if(!showing){
                showing=true;
                guardUntil=performance.now()+600;
                document.body.classList.add('phone-overlay');
                clearTimeout(idleTimer);
                if(appOpen)closeApp();
                openApp({id:'phone',name:{zh:'电话',en:'Phone'},entry:'index.html',callOverlay:true});
                applyTouch();
            }
        }
        if(showing && !calls.length){
            showing=false;
            document.body.classList.remove('phone-overlay');
            if(appOpen?.id==='phone')closeApp();
            applyTouch();resetIdle();
        }
    }
    function deliver(data) {
        latest=data;update(data);
        for(const listener of listeners) { try {listener(data);} catch(e) {console.log('call listener: '+e);} }
    }
    function subscribe(listener) {
        listeners.add(listener);
        if(latest)listener(latest);
        return ()=>listeners.delete(listener);
    }
    function screenWake() {
        // An incoming call with wake=false is still retained by the stream.
        // Manual/external wake must show it even if no new call event arrives.
        if (!stopped && !blank && latest) update(latest);
    }
    function forwardKey(event) {
        // A keypad event can land on the shell after focus moves away from
        // the call frame. Send it through the same SDK/phone key handler;
        // never issue another call action or unlock the underlying screen.
        if (event.currentTarget !== window || blank || appOpen?.id !== 'phone' || T551MPower.isOpen()) return false;
        const kind = keyKind(event);
        if (kind !== 'call' && kind !== 'power' && event.key !== 'HangupPhone') return false;
        if (!appCapturePower && (kind !== 'call' || locked || T551M.isLocked())) return false;
        event.preventDefault();event.stopImmediatePropagation();resetIdle();
        if (event.type === 'keydown') toApp({e5:'hardware-key',kind,key:event.key,code:event.code,repeat:event.repeat});
        return true;
    }
    async function pollCalls() {
        clearTimeout(pollTimer);pollTimer=null;
        if(stopped || streaming || polling)return;
        polling=true;
        const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),2500);
        try {
            const response=await fetch('/api/plugins/phone/live',{cache:'no-store',signal:controller.signal});
            const data=await response.json();
            if(response.ok && !streaming && !stopped)deliver(data);
        } catch(_) {} finally {
            clearTimeout(timeout);polling=false;
            if(!stopped && !streaming)pollTimer=setTimeout(pollCalls,350);
        }
    }
    function boot(){
        if(booted)return;booted=true;
        // One stream for both the shell and the phone frame. The existing
        // observer pushes only changes; idle UI no longer wakes every 350ms.
        if(typeof EventSource==='function' && location.hostname==='127.0.0.1') {
            stream=new EventSource('http://127.0.0.1:8089/events');
            stream.onmessage=event=>{
                try {
                    const data=JSON.parse(event.data);
                    if(data.error || !Array.isArray(data.calls)) {streaming=false;pollCalls();return;}
                    streaming=true;clearTimeout(pollTimer);pollTimer=null;deliver(data);
                }catch(_) {streaming=false;pollCalls();}
            };
            stream.onerror=()=>{streaming=false;pollCalls();};
            pollTimer=setTimeout(pollCalls,1500);
        } else pollCalls();
    }
    window.addEventListener('pagehide',()=>{stopped=true;stream?.close();clearTimeout(pollTimer);listeners.clear();});
    window.addEventListener('pageshow',event=>{if(event.persisted){stopped=false;booted=false;boot();}});
    return {active,update,attach,boot,subscribe,screenWake,forwardKey,
        missed:()=>missed.slice(),clearMissed,noteRejected};
})();
