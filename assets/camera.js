/* ============================================================================
   IN-APP CAMERA (Android).

   On Android, a photo input hands the page over to the phone's camera app. On a
   phone short of memory, Android then closes the browser page in the background.
   When the person comes back the page has to load again: they see the sign-in
   screen for a few seconds, and the photo they just took is gone, because the
   page that asked for it no longer exists. That is the "logged out every time I
   take the bin photo" and the "first checklist photo never saves" report.

   So on Android the camera opens INSIDE the page (getUserMedia): the page never
   leaves the screen, nothing is closed, and the photo goes straight to the same
   input and the same handler as before. No photo handler in the app changes:
   the picture is put into the original <input type="file"> and its normal
   `change` event fires.

   Which inputs: those with a `capture` attribute (they opened the camera before)
   and those marked `data-cam` (photo evidence slots). Bulk pickers (`multiple`
   without capture, e.g. "Add photos") keep the gallery.

   Always a way out: Gallery and "Phone camera" buttons use the phone's own
   picker for that one photo; if the camera cannot start (no permission, busy,
   unsupported) the overlay says so and offers the same. A person can also turn
   the in-app camera off for their device.
   ============================================================================ */
(function(){
  'use strict';
  var OPT_OUT_KEY = 'mcq_native_camera';
  var ua = (navigator.userAgent || '');
  var supported = /Android/i.test(ua) && !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)
                  && (window.isSecureContext !== false) && typeof DataTransfer === 'function';

  function optedOut(){ try{ return localStorage.getItem(OPT_OUT_KEY) === '1'; }catch(e){ return false; } }
  function wants(input){
    if(!input || input.tagName !== 'INPUT' || input.type !== 'file' || input.disabled) return false;
    if(input.__mcqNative) return false;                       // this one click goes to the phone's picker
    if(!/image/i.test(input.getAttribute('accept') || '')) return false;
    return input.hasAttribute('capture') || input.hasAttribute('data-cam');
  }

  var cam = null;   // the open session: {input, el, video, stream, facing, blob, url}

  function el(html){ var d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstChild; }

  function open(input){
    close();
    var facing = /user/i.test(input.getAttribute('capture') || '') ? 'user' : 'environment';
    var root = el(
      '<div id="mcq-cam" class="mcqcam lb-overlay" role="dialog" aria-modal="true" aria-label="Camera" style="display:flex">' +
        '<video class="mcqcam-video" playsinline muted autoplay></video>' +
        '<img class="mcqcam-shot" alt="Photo just taken" hidden>' +
        '<div class="mcqcam-msg" hidden></div>' +
        '<div class="mcqcam-top">' +
          '<button type="button" class="mcqcam-x" data-a="close" aria-label="Close camera">✕</button>' +
          '<span class="mcqcam-hint">Point at the item and tap the button</span>' +
          '<button type="button" class="mcqcam-flip" data-a="flip" aria-label="Switch camera">⇄</button>' +
        '</div>' +
        '<div class="mcqcam-bar mcqcam-live">' +
          '<button type="button" class="mcqcam-side" data-a="gallery"><span>🖼️</span>Gallery</button>' +
          '<button type="button" class="mcqcam-shutter" data-a="shoot" aria-label="Take photo"><i></i></button>' +
          '<button type="button" class="mcqcam-side" data-a="native"><span>📷</span>Phone camera</button>' +
        '</div>' +
        '<div class="mcqcam-bar mcqcam-review" hidden>' +
          '<button type="button" class="mcqcam-btn" data-a="retake">↺ Retake</button>' +
          '<button type="button" class="mcqcam-btn mcqcam-use" data-a="use">✓ Use photo</button>' +
        '</div>' +
        '<button type="button" class="mcqcam-optout" data-a="optout">Always use the phone camera on this device</button>' +
      '</div>');
    document.body.appendChild(root);
    try{ document.body.classList.add('mcqcam-open'); }catch(e){}
    cam = { input: input, el: root, video: root.querySelector('video'), stream: null, facing: facing, blob: null, url: '' };
    root.addEventListener('click', onAction);
    start();
  }

  function start(){
    var s = cam; if(!s) return;
    stopStream();
    message('');
    var want = { audio: false, video: { facingMode: { ideal: s.facing }, width: { ideal: 1920 }, height: { ideal: 1080 } } };
    navigator.mediaDevices.getUserMedia(want).then(function(stream){
      if(cam !== s){ stream.getTracks().forEach(function(t){ t.stop(); }); return; }   // closed meanwhile
      s.stream = stream;
      s.video.srcObject = stream;
      var p = s.video.play(); if(p && p.catch) p.catch(function(){});
    }).catch(function(err){
      if(cam !== s) return;
      var name = (err && err.name) || '';
      message(name === 'NotAllowedError' || name === 'SecurityError'
        ? 'Camera access is blocked for this site. Use the phone camera below, or allow the camera in the browser settings.'
        : 'The camera could not start (' + (name || 'busy') + '). Use the phone camera below.');
    });
  }

  function message(text){
    if(!cam) return;
    var m = cam.el.querySelector('.mcqcam-msg');
    m.textContent = text || ''; m.hidden = !text;
    cam.el.querySelector('.mcqcam-shutter').disabled = !!text;
  }

  function stopStream(){
    if(cam && cam.stream){ try{ cam.stream.getTracks().forEach(function(t){ t.stop(); }); }catch(e){} cam.stream = null; }
    if(cam && cam.video){ try{ cam.video.srcObject = null; }catch(e){} }
  }

  function close(){
    if(!cam) return;
    stopStream();
    if(cam.url){ try{ URL.revokeObjectURL(cam.url); }catch(e){} }
    try{ cam.el.remove(); }catch(e){}
    cam = null;
    try{ document.body.classList.remove('mcqcam-open'); }catch(e){}
  }

  /* the picture is exactly what was on screen: the video frame, drawn upright */
  function grab(){
    var v = cam.video, w = v.videoWidth, h = v.videoHeight;
    if(!w || !h) return Promise.resolve(null);
    var c = document.createElement('canvas'); c.width = w; c.height = h;
    c.getContext('2d').drawImage(v, 0, 0, w, h);
    return new Promise(function(res){ c.toBlob(function(b){ res(b); }, 'image/jpeg', 0.92); });
  }

  function review(on){
    var e = cam.el;
    e.querySelector('.mcqcam-live').hidden = on;
    e.querySelector('.mcqcam-review').hidden = !on;
    e.querySelector('.mcqcam-video').hidden = on;
    e.querySelector('.mcqcam-shot').hidden = !on;
    e.querySelector('.mcqcam-flip').hidden = on;
    e.querySelector('.mcqcam-optout').hidden = on;
    e.querySelector('.mcqcam-hint').textContent = on ? 'Is the photo clear?' : 'Point at the item and tap the button';
  }

  /* hand the photo to the ORIGINAL input and fire its normal change event */
  function deliver(blob){
    var input = cam.input;
    var file = new File([blob], 'photo-' + Date.now() + '.jpg', { type: 'image/jpeg', lastModified: Date.now() });
    close();
    try{
      var dt = new DataTransfer(); dt.items.add(file);
      input.files = dt.files;
    }catch(e){ if(window.toast) toast('Could not attach the photo — try Phone camera'); return; }
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  /* the phone's own picker, for this one photo */
  function native(withCapture){
    var input = cam.input;
    close();
    var cap = input.getAttribute('capture');
    if(!withCapture && cap != null) input.removeAttribute('capture');     // gallery: show the chooser
    input.__mcqNative = true;
    try{ input.click(); }catch(e){}
    setTimeout(function(){ input.__mcqNative = false; if(cap != null && !input.hasAttribute('capture')) input.setAttribute('capture', cap); }, 0);
  }

  function onAction(ev){
    var b = ev.target.closest('[data-a]'); if(!b || !cam) return;
    var a = b.getAttribute('data-a');
    if(a === 'close') return close();
    if(a === 'gallery') return native(false);
    if(a === 'native') return native(true);
    if(a === 'optout'){
      if(!confirm('Use the phone’s own camera app from now on, on this device?\n\nOn some Android phones that app closes this page while you take the photo, and the photo is lost.')) return;
      try{ localStorage.setItem(OPT_OUT_KEY, '1'); }catch(e){}
      return native(true);
    }
    if(a === 'flip'){ cam.facing = cam.facing === 'user' ? 'environment' : 'user'; return start(); }
    if(a === 'retake'){ if(cam.url){ try{ URL.revokeObjectURL(cam.url); }catch(e){} } cam.blob = null; cam.url = ''; return review(false); }
    if(a === 'use'){ if(cam.blob) deliver(cam.blob); return; }
    if(a === 'shoot'){
      b.disabled = true;
      var s = cam;
      grab().then(function(blob){
        if(cam !== s) return;
        b.disabled = false;
        if(!blob){ message('The camera is still starting — try again in a moment.'); setTimeout(function(){ if(cam === s) message(''); }, 1800); return; }
        s.blob = blob; s.url = URL.createObjectURL(blob);
        s.el.querySelector('.mcqcam-shot').src = s.url;
        review(true);
      });
    }
  }

  if(supported){
    // capture phase, before the browser opens its own picker
    document.addEventListener('click', function(ev){
      var t = ev.target;
      if(!wants(t) || optedOut()) return;
      ev.preventDefault();
      ev.stopPropagation();
      open(t);
    }, true);
    // hand the camera back while the app is in the background, take it again on return
    document.addEventListener('visibilitychange', function(){
      if(!cam) return;
      if(document.visibilityState === 'hidden') stopStream();
      else if(!cam.blob) start();
    });
    window.addEventListener('pagehide', close);
  }

  window.mcqCamera = {
    supported: supported,
    isOn: function(){ return supported && !optedOut(); },
    setNative: function(on){ try{ if(on) localStorage.setItem(OPT_OUT_KEY, '1'); else localStorage.removeItem(OPT_OUT_KEY); }catch(e){} },
    close: close
  };
})();
