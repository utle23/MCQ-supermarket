/* ============================================================
   MCQ Supermarket — HR pages copied 1:1 from the restaurant app
   (Violation, Training, Rewards, Raise, Birthday, Staff Structure)
   Loaded after pages.js; uses globals from app.js.
   ============================================================ */

const SEV_COLOR={Minor:'#90A4AE',Low:'#90A4AE',Moderate:'#FBC02D',Medium:'#FBC02D',Major:'#D32F2F',High:'#FB8C00',Critical:'#7B1B1B'};
const sevColor=s=>SEV_COLOR[s]||'#90A4AE';
const cap=s=>String(s||'').replace(/\b\w/g,c=>c.toUpperCase());
const STEP_COLOR={'Verbal Discussion':'#FBC02D','Written Warning':'#FB8C00','Final Warning':'#D32F2F','Termination Referral':'#7B1B1B'};

/* ============================================================ VIOLATION RULES */
// Violations are confidential: Dept Leads (role 'staff') may only REPORT a new case —
// records & stats stay with the Manager (own store) and Super (all stores).
// Staff see their own record in My Violations.
function vioReportOnly(){ return !!(State.account && State.account.role==='staff'); }
/* People hidden from violations (Super's list, kept on the server). The server already leaves
   their records out of everything it sends; here we stop a new one being recorded and emailed.
   Until the list arrives the server's default applies. Names match however they are written. */
const VIO_HIDDEN_FALLBACK=['Le Tan Khoi Nguyen'];
function vioNameKey(n){ return String(n||'').normalize('NFKD').replace(/[\u0300-\u036f]/g,'').replace(/[\u0111\u0110]/g,'d')
  .toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).sort().join(' '); }
function vioHiddenNames(){ return (State._vioHidden&&Array.isArray(State._vioHidden.names))?State._vioHidden.names:VIO_HIDDEN_FALLBACK; }
function vioIsHiddenName(n){ const k=vioNameKey(n); return !!k && vioHiddenNames().some(x=>vioNameKey(x)===k); }
function vioHiddenLoad(force){
  if(typeof mcqVioHidden!=='function' || (State._vioHidden && !force)) return Promise.resolve();
  State._vioHidden=State._vioHidden||{names:null,canEdit:false};
  return mcqVioHidden().then(r=>{ if(r&&r.ok){ State._vioHidden={names:r.names||[],canEdit:!!r.canEdit};
    if(State.route&&State.route.mod==='violation'&&!document.getElementById('mcq-modal')) renderViolation(); } }).catch(()=>{});
}
function vioHiddenOpen(){
  const names=vioHiddenNames();
  mcqModal('Hidden from violations', `
    <p style="margin:0 0 12px;color:var(--muted);font-size:13.5px">People on this list never appear in Violations — records, standings, exports or the nightly report — and the attendance monitor records nothing against them. Their old records are kept: take a name off the list and they show again.</p>
    <div id="vio-hid-list">${names.length?names.map(n=>`<div class="vio-hid-row"><b>${esc(n)}</b><button class="btn sm" onclick="vioHiddenSet(${esc(JSON.stringify(n))},false)">Show again</button></div>`).join(''):'<div class="muted">Nobody is hidden.</div>'}</div>
    <div class="vio-hid-add">${staffPick('vio-hid-in','','','Staff name…')}<button class="btn primary" onclick="vioHiddenSet(document.getElementById('vio-hid-in').value,true)">Hide</button></div>`);
}
function vioHiddenSet(name,hide){
  name=String(name||'').trim(); if(!name) return;
  const k=vioNameKey(name); let names=vioHiddenNames().slice();
  if(hide){ if(names.some(x=>vioNameKey(x)===k)){ toast(name+' is already hidden'); return; } names.push(name); }
  else names=names.filter(x=>vioNameKey(x)!==k);
  mcqVioHiddenSave(names).then(r=>{
    if(!r||r.ok===false){ toast('Could not save'); return; }
    State._vioHidden={names:r.names||[],canEdit:true};
    toast(hide?('🙈 '+name+' hidden from violations'):('👁 '+name+' shown in violations again'));
    vioHiddenOpen();
    try{ if(window.MCQDB&&MCQDB.loadForAccount) MCQDB.loadForAccount(State.account).then(()=>{ if(State.route&&State.route.mod==='violation'&&!document.getElementById('mcq-modal')) renderViolation(); }); }catch(e){}
  });
}
window.vioHiddenOpen=vioHiddenOpen; window.vioHiddenSet=vioHiddenSet; window.vioIsHiddenName=vioIsHiddenName;
function renderViolation(){
  if(!State.vio) State.vio={rule:'',sev:'Minor',step:'Verbal Discussion',tab:'stats'};
  setAccent('#c62828');
  vioHiddenLoad();
  if(vioReportOnly()){ State.vio.tab='new'; return vioNew(); }
  const tab=State.vio.tab||'stats';
  if(tab==='new') return vioNew();
  if(tab==='records') return vioRecords();
  return vioStats();
}
function vioSeg(a){ if(vioReportOnly()) return `<div class="seg seg-light"><button class="seg-btn active">➕ Report violation</button></div>`;
  return `<div class="seg seg-light"><button class="seg-btn ${a==='stats'?'active':''}" onclick="vioTab('stats')">📊 Stats</button><button class="seg-btn ${a==='records'?'active':''}" onclick="vioTab('records')">📋 Records</button><button class="seg-btn ${a==='new'?'active':''}" onclick="vioTab('new')">➕ New Case</button></div>`; }
function vioTab(t){ State.vio.tab=t; renderViolation(); }
function vioDrill(cat){ State.vio.drillCat = State.vio.drillCat===cat?null:cat; vioStats(); }
function vioHead(a){ const hid=(isSuper()&&State._vioHidden&&Array.isArray(State._vioHidden.names))?State._vioHidden.names.length:null;
  return `<div class="page-head"><div class="ph-ic" style="background:#fdeaea">⚠️</div><div><h2>Violation Rules</h2><p>Log staff rule breaches and manage the Verbal → Written → Final escalation.</p></div><div class="ph-actions">${hid!=null?`<button class="btn sm" onclick="vioHiddenOpen()" title="People left out of violations">🙈 Hidden (${hid})</button>`:''}${vioSeg(a)}</div></div>`; }

function vioStats(){
  setCrumb('⚠️','Violation Rules','Stats & escalation');
  const allRecs=scopedRecords('violation');
  const recsAll=allRecs.filter(r=>!vioIsInfo(r));      // every real violation, incl. removed
  const removedRecs=recsAll.filter(vioIsRemoved);      // removed/cancelled/waived — own bucket ONLY
  const recs=recsAll.filter(r=>!vioIsRemoved(r));      // strike / KPIs / charts exclude removed
  const infos=allRecs.filter(vioIsInfo);               // Late clock-out — tracked, never a violation
  const active=recs.filter(r=>!['Resolved','Cancelled'].includes(r.status));
  const byStaff={}; active.forEach(r=>{(byStaff[r.staffName]=byStaff[r.staffName]||[]).push(r);});
  const TH=3, watch=Object.entries(byStaff).filter(([n,v])=>v.length>=2).sort((a,b)=>b[1].length-a[1].length);
  const total=recs.length, open=active.length, serious=recs.filter(r=>['Major','Critical'].includes(r.severity)).length, resolved=recs.filter(r=>r.status==='Resolved').length, rate=total?Math.round(resolved/total*100):0;
  const strikeHtml = watch.length?`<div class="card"><div class="card-head"><h3><i class="fas fa-user-shield" style="color:#b71c1c"></i>&nbsp; Staff Strike Standings</h3><span class="ch-sub">click a card for the full record</span></div>
    <div class="card-pad"><div class="strike-grid">${watch.map(([name,vs])=>{const stn=vioStandingFromRecords(vs); const crit=stn.idx>=2; return `<div class="strike-card ${crit?'crit':'warn'}" style="cursor:pointer" onclick="vioPerson('${ckJS(name)}')">
      <div class="strike-top"><b>${esc(name)}</b><span class="badge ${crit?'bad':'warn'}" style="background:${stn.color};color:#fff">${esc(stn.step||'')}</span></div>
      <div class="strike-dots">${Array.from({length:Math.max(TH,stn.count)}).map((_,i)=>`<span class="sdot ${i<stn.count?'on':''}">${i+1}</span>`).join('')}<b style="margin-left:6px">${stn.count} active</b></div>
      <div class="strike-sev"><span class="btn xs">View record →</span></div></div>`;}).join('')}</div></div></div>`:'';
  const catCount={}; recs.forEach(r=>{const c=r.category||'Other';catCount[c]=(catCount[c]||0)+1;});
  const catEnt=Object.entries(catCount).sort((a,b)=>b[1]-a[1]);
  const dc=State.vio.drillCat||null;
  const catChips=catEnt.map(([lbl,n])=>`<button class="drill-chip ${dc===lbl?'on':''}" onclick="vioDrill('${String(lbl).replace(/'/g,'’')}')">${esc(lbl)} <b>${n}</b></button>`).join('')||'<span style="color:var(--muted)">No data.</span>';
  const stores=isSuper()?DB.stores:[State.branch];
  let drillHtml='';
  if(dc){ const dRecs=recs.filter(r=>(r.category||'Other')===dc), dOpen=dRecs.filter(r=>!['Resolved','Cancelled'].includes(r.status)).length;
    drillHtml=`<div class="card drill-card"><div class="card-head"><h3>🔎 ${esc(dc)}</h3><span class="ch-sub">${dRecs.length} cases · ${dOpen} active</span><button class="btn sm" style="margin-left:auto" onclick="vioDrill('${String(dc).replace(/'/g,'’')}')">✕ Close</button></div>
      <div class="card-pad"><div class="chart-grid cols-2"><div><div class="mini-h">${isSuper()?'By store':'This store'}</div><div class="chart-box"><canvas id="vd-store"></canvas></div></div><div><div class="mini-h">By warning step</div><div class="chart-box"><canvas id="vd-step"></canvas></div></div></div></div></div>`; }
  const superCmp = isSuper()?`<div class="card"><div class="card-head"><h3>Store comparison</h3><span class="ch-sub">stacked by step</span></div><div class="card-pad"><div class="chart-box"><canvas id="vio-bystore"></canvas></div></div></div>`:'';
  $('#content').innerHTML=`${vioHead('stats')}
    <div class="section-title" style="margin-top:0">Filter by type — click to see records</div>
    <div class="vio-typebar" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:16px">
      ${vioTypeTile('clockin','🕐','#c62828','Clock-in late','counts as a strike',recs.filter(r=>vioTypeOf(r)==='clockin').length)}
      ${vioTypeTile('clockout','🚪','#0891b2','Clock-out late','tracked · not a violation',infos.length)}
      ${vioTypeTile('manual','⚠️','#b45309','Other violations','manual cases',recs.filter(r=>vioTypeOf(r)==='manual').length)}
      ${vioTypeTile('removed','🚫','#64748b','Removed','removed with a reason',removedRecs.length)}
    </div>
    <div class="card" style="margin-bottom:14px"><div class="card-pad vio-lookup-bar">
      <span class="vio-lookup-lbl">🔎 Look up a staff member — see all their violations &amp; current standing:</span>
      ${staffPick('vio-lookup','','','Search staff…',{onchange:'vioLookup()'})}
      <button class="btn sm primary" onclick="vioLookup()">View record</button></div></div>
    ${strikeHtml}
    <div class="kpi-grid" style="margin-top:${strikeHtml?'16px':'0'}">
      <div class="kpi tone-info"><div class="k-top"><div class="k-ic">📋</div></div><div class="k-val">${total}</div><div class="k-lbl">Total violations</div></div>
      <div class="kpi tone-bad"><div class="k-top"><div class="k-ic">🔴</div></div><div class="k-val">${open}</div><div class="k-lbl">Open / active</div></div>
      <div class="kpi tone-warn"><div class="k-top"><div class="k-ic">⚠️</div></div><div class="k-val">${serious}</div><div class="k-lbl">Serious / Major</div></div>
      <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">✅</div></div><div class="k-val">${rate}%</div><div class="k-lbl">Resolved rate</div></div></div>
    <div class="chart-grid ${isSuper()?'cols-3':'cols-2'}">
      <div class="card"><div class="card-head"><h3>By warning step</h3></div><div class="card-pad"><div class="chart-box"><canvas id="vio-step"></canvas></div></div></div>
      <div class="card"><div class="card-head"><h3>By severity</h3></div><div class="card-pad"><div class="chart-box"><canvas id="vio-sev"></canvas></div></div></div>
      ${superCmp}</div>
    <div class="section-title">Per-rule analytics — click a rule to drill in</div>
    <div class="drill-chips">${catChips}</div>
    ${drillHtml}`;
  const stepG=groupCount(recs,'step'), sevG=groupCount(recs,'severity');
  mkChart('vio-step',{type:'doughnut',data:{labels:stepG.labels,datasets:[{data:stepG.data,backgroundColor:stepG.labels.map(l=>STEP_COLOR[l]||'#90A4AE'),borderColor:'#fff',borderWidth:3}]},options:baseOpts({legend:true,donut:true})});
  mkChart('vio-sev',{type:'doughnut',data:{labels:sevG.labels,datasets:[{data:sevG.data,backgroundColor:sevG.labels.map(sevColor),borderColor:'#fff',borderWidth:3}]},options:baseOpts({legend:true,donut:true})});
  if(isSuper()){ const ds=DB.warningSteps.map(st=>({label:st,data:stores.map(s=>recs.filter(r=>r.store===s&&r.step===st).length),backgroundColor:STEP_COLOR[st]||'#90A4AE',borderRadius:4}));
    mkChart('vio-bystore',{type:'bar',data:{labels:stores,datasets:ds},options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:true,position:'bottom',labels:{boxWidth:9,boxHeight:9,usePointStyle:true,pointStyle:'circle',padding:8,font:{family:'Inter',size:10,weight:'600'},color:'#475569'}}},scales:{x:{stacked:true,grid:{display:false},ticks:{font:{size:10},color:'#64748b'},border:{display:false}},y:{stacked:true,grid:{color:'#eef2f7'},ticks:{precision:0,color:'#64748b'},border:{display:false}}}}}); }
  if(dc){ const dRecs=recs.filter(r=>(r.category||'Other')===dc);
    mkChart('vd-store',{type:'bar',data:{labels:stores,datasets:[{data:stores.map(s=>dRecs.filter(r=>r.store===s).length),backgroundColor:'#c62828',borderRadius:6,maxBarThickness:30}]},options:baseOpts({legend:false})});
    const sg=groupCount(dRecs,'step'); mkChart('vd-step',{type:'doughnut',data:{labels:sg.labels,datasets:[{data:sg.data,backgroundColor:sg.labels.map(l=>STEP_COLOR[l]||'#90A4AE'),borderColor:'#fff',borderWidth:3}]},options:baseOpts({legend:true,donut:true})}); }
}

function vioDate(which,val){ State.vio=State.vio||{}; State.vio[which]=val; renderViolation(); }
function vioFilteredRecs(){
  const from=State.vio&&State.vio.from||'', to=State.vio&&State.vio.to||'';
  const recStore=isSuper()?((State.vio&&State.vio.recStore)||'ALL'):null;
  const type=(State.vio&&State.vio.type)||'all';
  return scopedRecords('violation').slice()
    .filter(v=>recStore&&recStore!=='ALL'?v.store===recStore:true)   // per-page store filter (Super)
    .filter(v=>type==='all'?true:(type==='removed'?vioIsRemoved(v):(vioTypeOf(v)===type&&!vioIsRemoved(v))))   // removed lives ONLY in its own bucket
    .filter(v=>{ const d=String(v.created||'').slice(0,10); if(from&&(!d||d<from))return false; if(to&&(!d||d>to))return false; return true; })
    .sort((a,b)=>String(b.created||'').localeCompare(String(a.created||'')));
}
function vioExport(fmt){ const TYPE={clockin:'Clock-in late',clockout:'Clock-out late',manual:'Violation',removed:'Removed violation'};
  const cols=[{label:'Ref',get:v=>v.id},{label:'Date',get:v=>(v.created||'').slice(0,16)},{label:'Staff',get:v=>v.staffName},{label:'Store',get:v=>v.store},
    {label:'Type',get:v=>TYPE[vioTypeOf(v)]||'Violation'},{label:'Category',get:v=>v.category},
    {label:'Severity',get:v=>vioIsInfo(v)?'—':v.severity},{label:'Step',get:v=>vioIsInfo(v)?'—':v.step},{label:'Status',get:v=>v.status},
    {label:'Description',get:v=>v.description},{label:'Reason / Note',get:v=>v.reasonNote||v.removeReason||''}];
  const T=(State.vio&&State.vio.type)||'all';
  expRecords(T==='all'?'Violation & Lateness Records':(TYPE[T]+' Records'),cols,vioFilteredRecs(),fmt); }
function vioRecords(){
  setCrumb('⚠️','Violation Rules','All records');
  const from=State.vio&&State.vio.from||'', to=State.vio&&State.vio.to||'';
  const recs=vioFilteredRecs();
  const list=recs.map(v=>{ const info=vioIsInfo(v), removed=vioIsRemoved(v), col=info?'#0891b2':(removed?'#94a3b8':sevColor(v.severity));
    return `<div class="card vcard${info?' vcard-info':''}${removed?' vcard-removed':''}" style="--rc:${col}${removed?';opacity:.72':''}" ${info?'':`onclick='openDetail("violation","${esc(v.id)}","${ckJS(v.store||'')}")'`}>
      <div class="vcard-h"><i class="fas ${info?'fa-door-open':(removed?'fa-ban':'fa-triangle-exclamation')}" style="color:${col}"></i><b style="${removed?'text-decoration:line-through;text-decoration-color:#cbd5e1':''}">${esc(v.category)}</b>
        ${info?`<span class="badge" style="background:#e0f2fe;color:#0369a1">ℹ️ Not a violation</span>`:(removed?`<span class="badge" style="background:#e2e8f0;color:#475569;font-weight:800">🚫 ${esc(String(v.status||'Removed'))}</span>`:`<span class="badge ${toneOf(v.severity)}">${esc(v.severity)}</span><span class="badge ${toneOf(v.step)}">${esc(v.step||'')}</span><span class="badge ${toneOf(v.status)}">${esc(v.status)}</span>`)}
        <span class="vcard-meta">👤 ${esc(v.staffName)} · 🏪 ${esc(v.store||'')} · ${esc((v.created||'').slice(0,16))}</span></div>
      <div class="vcard-b">${esc(v.description||'')}${v.photo?`<div style="margin-top:8px"><img src="${imgSrc(v.photo)}" data-pref="${esc(v.photo)}" alt="" style="max-height:120px;border-radius:10px;border:1px solid var(--line);cursor:zoom-in" onclick="event.stopPropagation();openLightbox('${ckJS(imgSrc(v.photo))}')"></div>`:''}${vioSmsLine(v)}${info&&v.reasonNote?`<div style="margin-top:6px;color:#0369a1">📝 Reason: ${esc(v.reasonNote)}</div>`:''}${removed&&v.removeReason?`<div style="margin-top:6px;color:#64748b">🚫 Removed reason: ${esc(v.removeReason)}${v.removedBy?' · by '+esc(v.removedBy):''}</div>`:''}</div>
      ${info&&vioCanManage()?`<div style="padding:0 14px 12px"><button class="btn xs" onclick="vioNotePrompt('${ckJS(v.id)}','${ckJS(v.store||'')}','${ckJS(v.staffName||'')}')"><i class="fas fa-pen"></i>&nbsp; ${v.reasonNote?'Edit reason':'Note reason'}</button></div>`:''}
    </div>`; }).join('');
  const vRecStore=isSuper()?((State.vio&&State.vio.recStore)||'ALL'):State.branch;
  const storeFilter=isSuper()?`<div class="filter"><label>Store</label><select onchange="vioDate('recStore',this.value)">${['ALL'].concat(DB.stores||[]).map(s=>`<option value="${esc(s)}" ${vRecStore===s?'selected':''}>${s==='ALL'?'All stores':esc(s)}</option>`).join('')}</select></div>`:'';
  $('#content').innerHTML=`${vioHead('records')}
    <div style="margin-bottom:12px">${vioTypeSeg()}</div>
    <div class="toolbar"><span class="count-chip">📋 ${recs.length} record${recs.length!==1?'s':''}</span>
      ${storeFilter}
      <div class="filter f-daterange"><label>Date</label><input type="date" value="${esc(from)}" onchange="vioDate('from',this.value)"><span>→</span><input type="date" value="${esc(to)}" onchange="vioDate('to',this.value)"></div>
      ${from||to?`<button class="btn sm" onclick="State.vio.from='';vioDate('to','')">✕ Clear</button>`:''}
      <div class="tb-spacer"></div>${expMenu('vioExport')}</div>
    ${list||'<div class="empty">No violations in this range.</div>'}`;
}

function vioNew(){
  setCrumb('⚠️','Violation Rules','Record a violation');
  const staff=DB.staff.filter(x=>isSuper()||x.store===State.branch).map(x=>x.name);
  const ruleCards=DB.violationRules.map(rl=>`<button type="button" class="vrule ${State.vio.rule===rl.code?'active':''}" style="--rc:${sevColor(rl.severity)}" onclick="vioPick('${rl.code}')">
    <div class="vrule-h"><span class="vrule-ic" style="background:${sevColor(rl.severity)}"><i class="fas fa-triangle-exclamation"></i></span>
      <div><div class="vrule-t">${esc(rl.title)}</div><div class="vrule-tags"><span class="chip">${esc(rl.category)}</span><span class="badge ${toneOf(rl.severity)}">${esc(rl.severity)}</span></div></div></div>
    <div class="vrule-d">${esc(rl.action)}</div></button>`).join('');
  $('#content').innerHTML=`${vioHead('new')}
    <div class="vio-grid">
      <div class="card"><div class="card-head"><h3><i class="fas fa-pen-to-square"></i>&nbsp; Record violation</h3></div><div class="card-pad">
        <div class="rail-tip" style="margin-bottom:14px">💡 Click a rule card to auto-fill the rule, severity &amp; suggested action. Picking a staff member auto-suggests the next warning step.</div>
        <div class="grid2">
          <div class="field"><label>Staff member <span class="req">*</span></label>${staffPick('vio-staff','','','Search staff…',{onchange:'vioStaffChange()'})}</div>
          <div class="field"><label>Store</label><select id="vio-store">${(isSuper()?DB.stores:[State.branch]).map(s=>`<option ${s===State.branch?'selected':''}>${esc(s)}</option>`).join('')}</select></div>
          <div class="field"><label>Severity</label><select id="vio-sev2">${['Minor','Moderate','Major','Critical'].map(s=>`<option ${s===State.vio.sev?'selected':''}>${esc(s)}</option>`).join('')}</select></div>
          <div class="field"><label>Warning step <span class="auto-tag" id="vio-step-auto" style="display:none">auto</span></label><select id="vio-step" onchange="State.vio.step=this.value">${DB.warningSteps.map(s=>`<option ${s===State.vio.step?'selected':''}>${esc(s)}</option>`).join('')}</select></div>
          <div class="field full" id="vio-suggest-wrap" style="display:none"><div class="vio-suggest" id="vio-suggest"></div></div>
          <div class="field"><label>Incident date</label><input type="date" id="vio-date" value="${todayISO()}"></div>
          <div class="field"><label>Follow-up date</label><input type="date" id="vio-follow"></div>
          <div class="field full"><label>Rule</label><input id="vio-rule" placeholder="Pick a rule card →" value="${esc(State.vio.ruleTitle||'')}" readonly></div>
          <div class="field full"><label>Description <span class="req">*</span></label><textarea id="vio-desc" placeholder="Describe the exact violation…"></textarea></div>
          <div class="field full"><label>Suggested / taken action</label><textarea id="vio-action" placeholder="Action, reminder, retraining…"></textarea></div>
          <div class="field full"><label>CC the email to <span class="muted" style="font-weight:500">(optional — as many as you like)</span></label>
            <div class="vio-cc" onclick="if(event.target===this)document.getElementById('vio-cc-in').focus()">
              <span id="vio-cc-chips">${vioCcChips()}</span>
              <input id="vio-cc-in" list="vio-cc-dl" autocomplete="off" inputmode="email" placeholder="Name or email, then Enter"
                     onkeydown="vioCcKey(event)" oninput="vioCcInput(this)" onblur="vioCcAdd(this.value,true)">
              <datalist id="vio-cc-dl">${vioCcOptions()}</datalist>
            </div>
            <div class="vio-cc-hint">Each person here gets a copy of the email sent to the staff member.</div></div>
          <div class="field full">
            <label class="check-row vio-sms-on"><input type="checkbox" id="vio-sms-on" onchange="vioSmsToggle(this.checked)"> 📱 Also text the staff member (SMS)</label>
            <div class="vio-sms" id="vio-sms-box" hidden>
              <div class="grid2">
                <div class="field"><label for="vio-sms-from">From: store or your mobile</label>
                  <input id="vio-sms-from" inputmode="tel" autocomplete="off" placeholder="04xx xxx xxx" value="${esc(vioSmsFromSaved())}"></div>
                <div class="field"><label for="vio-sms-to">To: staff mobile</label>
                  <input id="vio-sms-to" inputmode="tel" autocomplete="off" placeholder="04xx xxx xxx" oninput="this.dataset.auto=''">
                  <div class="vio-cc-hint" id="vio-sms-tohint"></div></div>
              </div>
              <div class="vio-cc-hint">The text gives the rule, the warning step and the date, and asks them to speak with their manager. Replies go to the sender number, so use a number your store owns. Each text uses Brevo SMS credit.</div>
            </div></div>
        </div>
        <button class="btn block" style="margin-top:14px" onclick="vioPreview()"><i class="fas fa-eye"></i>&nbsp; Preview email</button>
        <button class="btn block lg" style="margin-top:8px;background:linear-gradient(135deg,#e53935,#c62828);color:#fff;border:0" onclick="vioSubmit()"><i class="fas fa-save"></i>&nbsp; Submit Violation</button>
      </div></div>
      <div><div class="section-title" style="margin-top:0">Rule catalog</div><div class="vrule-grid">${ruleCards}</div></div>
    </div>`;
}
/* ---- Text the staff member (SMS via the server's Brevo): the sender number is remembered on
   this device; the staff mobile comes from their profile and can be typed over ---- */
const VIO_SMS_FROM='mcq_vio_sms_from';
function vioSmsFromSaved(){ try{ return localStorage.getItem(VIO_SMS_FROM)||''; }catch(e){ return ''; } }
function vioPhoneOk(p){ p=String(p||'').trim(); const n=p.replace(/\D/g,'').length; return /^[+\d\s().-]+$/.test(p) && n>=8 && n<=15; }
function vioSenderOk(s){ s=String(s||'').trim(); const t=s.replace(/\s+/g,''); return vioPhoneOk(s) || (/^[A-Za-z0-9]{1,11}$/.test(t) && /[A-Za-z]/.test(t)); }
function vioSmsToggle(on){ State.vio.sms=!!on; const b=$('#vio-sms-box'); if(b) b.hidden=!on; if(on){ vioSmsFill(); const f=$('#vio-sms-from'); if(f&&!f.value) f.focus(); } }
function vioSmsFill(){
  const inp=$('#vio-sms-to'); if(!inp) return;
  if(inp.value.trim() && inp.dataset.auto!=='1') return;               // typed by hand: keep it
  const name=($('#vio-staff')&&$('#vio-staff').value)||'';
  const sm=name&&(typeof staffByName==='function')&&staffByName(name); const ph=String((sm&&sm.phone)||'').trim();
  inp.value=ph; inp.dataset.auto=ph?'1':'';
  const h=$('#vio-sms-tohint');
  if(h) h.textContent=!sm?'':(ph?('From '+sm.name+'’s staff profile'):('No mobile on '+sm.name+'’s profile. Type it here.'));
}
function vioSmsText(rec){
  // one SMS (160 characters) where it can be: a long rule name is shortened, never the rest
  const d=String(rec.created||'').slice(0,10).split('-'), when=d.length===3?(d[2]+'/'+d[1]):'';
  const head='MCQ '+rec.store+': '+rec.staffName+', a violation was recorded'+(when?(' on '+when):'')+': ';
  const tail=' ('+rec.step+'). Please see your manager.';
  let rule=String(rec.category||'');
  const room=160-head.length-tail.length;
  if(rule.length>room) rule=room>12?(rule.slice(0,room-3).trim()+'...'):rule;
  return head+rule+tail;
}
function vioSmsSend(rec,sms){
  if(!window.mcqSendSms) return;
  rec.sms={to:sms.to,from:sms.from,at:perthDT(),status:'sending'};
  mcqSendSms({to:sms.to,from:sms.from,text:vioSmsText(rec),store:rec.store,tag:'violation'}).then(r=>{
    r=r||{};
    const res=Object.assign({},rec.sms,{status:r.ok?'sent':'failed'});
    if(!r.ok) res.error=String(r.error||'No answer from the server').slice(0,200);
    rec.sms=res;
    // the store may have reloaded meanwhile: put the result on the record the app holds now
    const live=((DB.modules.violation&&DB.modules.violation.records)||[]).find(x=>x&&x.id===rec.id);
    if(live) live.sms=res;
    if(window.persist) window.persist();
    vioSmsRepaint(rec);
    toast(r.ok?('📱 Text sent to '+sms.to):('📱 Text NOT sent: '+rec.sms.error));
  });
}
function vioSmsLine(v){ const s=v&&v.sms; if(!s||!s.to) return '';
  const txt=s.status==='failed'?('Text to '+esc(s.to)+' not sent: '+esc(s.error||''))
          :s.status==='sending'?('Sending a text to '+esc(s.to)+'…'):('Texted to '+esc(s.to)+(s.at?' · '+esc(s.at):''));
  return `<div class="vio-sms-line" data-sms="${esc(v.id)}" style="margin-top:6px;color:${s.status==='failed'?'#b91c1c':'#475569'}">📱 ${txt}</div>`; }
function vioSmsRepaint(rec){ document.querySelectorAll('.vio-sms-line').forEach(el=>{ if(el.getAttribute('data-sms')===rec.id) el.outerHTML=vioSmsLine(rec); }); }
/* ---- CC on the violation email: pick people or type any address, as many as needed ---- */
const VIO_CC_RECENT='mcq_vio_cc_recent';
function vioEmailOk(e){ return /^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$/.test(String(e||'').trim()); }
function vioCcPeople(){
  const out=[], seen={};
  const add=(email,name,where)=>{ email=String(email||'').trim(); const k=email.toLowerCase(); if(!vioEmailOk(email)||seen[k]) return; seen[k]=1; out.push({email,name:name||'',where:where||''}); };
  try{ JSON.parse(localStorage.getItem(VIO_CC_RECENT)||'[]').forEach(r=>add(r.email,r.name,'recent')); }catch(e){}
  (DB.emailRecipients||[]).forEach(r=>add(r.email,r.name,'office'));
  (((DB.notifyAll||{}).recipients)||[]).forEach(r=>add(r.email,r.name,'head office'));
  (DB.staff||[]).filter(x=>!x.archived&&x.active!==0&&(isSuper()||x.store===State.branch)).forEach(x=>add(x.email,x.name,x.store));
  return out;
}
function vioCcOptions(){ return vioCcPeople().map(p=>`<option value="${esc(p.email)}">${esc(p.name?(p.name+(p.where?' · '+p.where:'')):p.where)}</option>`).join(''); }
function vioCcChips(){ return ((State.vio&&State.vio.cc)||[]).map((r,i)=>`<span class="vio-cc-chip" title="${esc(r.email)}">${esc(r.name&&r.name!==r.email?r.name:r.email)}<button type="button" onclick="vioCcRemove(${i})" aria-label="Remove ${esc(r.email)}">✕</button></span>`).join(''); }
function vioCcPaint(){ const el=document.getElementById('vio-cc-chips'); if(el) el.innerHTML=vioCcChips(); }
function vioCcAdd(text,quiet){
  State.vio=State.vio||{}; State.vio.cc=State.vio.cc||[];
  const parts=String(text||'').split(/[,;\s]+/).map(x=>x.trim()).filter(Boolean); if(!parts.length) return;
  const people=vioCcPeople(), bad=[];
  parts.forEach(t=>{
    let p=vioEmailOk(t)?(people.find(x=>x.email.toLowerCase()===t.toLowerCase())||{email:t,name:''})
                      :people.find(x=>x.name&&x.name.toLowerCase()===t.toLowerCase());
    if(!p){ bad.push(t); return; }
    if(!State.vio.cc.some(r=>r.email.toLowerCase()===p.email.toLowerCase())) State.vio.cc.push({email:p.email,name:p.name||p.email});
  });
  const inp=document.getElementById('vio-cc-in');
  if(inp) inp.value=bad.length?bad.join(' '):'';
  vioCcPaint();
  if(bad.length && !quiet) toast('Not an email address: '+bad.join(', '));
}
function vioCcInput(inp){   // picked from the suggestions → add straight away
  const v=String(inp.value||'').trim(); if(v && vioCcPeople().some(p=>p.email.toLowerCase()===v.toLowerCase())) vioCcAdd(v);
}
function vioCcKey(e){
  const inp=e.target;
  if(['Enter',',',';'].includes(e.key) || (e.key==='Tab'&&inp.value.trim())){ e.preventDefault(); vioCcAdd(inp.value); return; }
  if(e.key==='Backspace' && !inp.value && State.vio&&(State.vio.cc||[]).length){ State.vio.cc.pop(); vioCcPaint(); }
}
function vioCcRemove(i){ if(State.vio&&State.vio.cc){ State.vio.cc.splice(i,1); vioCcPaint(); } }
function vioCcRemember(list){
  try{ const old=JSON.parse(localStorage.getItem(VIO_CC_RECENT)||'[]');
    const merged=list.concat(old).filter((r,i,a)=>a.findIndex(x=>x.email.toLowerCase()===r.email.toLowerCase())===i).slice(0,10);
    localStorage.setItem(VIO_CC_RECENT, JSON.stringify(merged)); }catch(e){}
}
window.vioCcAdd=vioCcAdd; window.vioCcInput=vioCcInput; window.vioCcKey=vioCcKey; window.vioCcRemove=vioCcRemove;
function vioPick(code){ const r=DB.violationRules.find(x=>x.code===code); if(!r) return; State.vio.rule=code; State.vio.ruleTitle=r.title; State.vio.sev=r.severity;
  document.querySelectorAll('.vrule').forEach(c=>c.classList.remove('active')); event.currentTarget.classList.add('active');
  const ri=$('#vio-rule'); if(ri) ri.value=r.title; const sv=$('#vio-sev2'); if(sv) sv.value=r.severity; const ac=$('#vio-action'); if(ac&&!ac.value) ac.value=r.action; }
// The violation email, word for word — the one place it is written, so Preview shows exactly what is sent.
function vioEmailParts(p){
  const {staff,store,ruleTitle,severity,step,created,desc,action,followUp}=p;
  const body=`Dear ${staff},\n\nA violation has been recorded against you:\n\n• Store: ${store}\n• Rule: ${ruleTitle}\n• Severity: ${severity}\n• Warning step: ${step}\n• Date: ${created}\n\nDescription:\n${desc}\n${action?('\nAction taken: '+action):''}${followUp?('\nFollow-up date: '+followUp):''}\n\nPlease speak with your manager — if they accept your reason they will remove the violation. This is a formal record.\n\n— MCQ Management`;
  const subject=`MCQ ${store} · Violation notice — ${ruleTitle} (${step})`;
  return {subject,body};
}
/* Preview: the email (and the text, if ticked) as the staff member will get it, from what is
   on the form now. Nothing is saved or sent from here. */
function vioPreview(){
  const val=id=>{ const e=document.getElementById(id); return e?String(e.value||'').trim():''; };
  let staff=val('vio-staff'); if(staff.startsWith('—')) staff='';
  const store=val('vio-store')||State.branch, step=val('vio-step')||'Verbal Discussion';
  const p={staff:staff||'(staff member)', store, ruleTitle:(State.vio&&State.vio.ruleTitle)||'(pick a rule)',
    severity:val('vio-sev2')||'Minor', step, created:perthDT(), desc:val('vio-desc')||'(description)',
    action:val('vio-action'), followUp:val('vio-follow')};
  const {subject,body}=vioEmailParts(p);
  const cfg=(window.mcqEmail&&mcqEmail.cfg)?mcqEmail.cfg():{};
  const sm=staff&&(typeof staffByName==='function')&&staffByName(staff);
  const cc=((State.vio&&State.vio.cc)||[]).slice(); const typed=val('vio-cc-in');
  if(typed&&vioEmailOk(typed)&&!cc.some(r=>r.email.toLowerCase()===typed.toLowerCase())) cc.push({email:typed,name:typed});
  const office=(window.mcqEmail&&mcqEmail.recipients)?mcqEmail.recipients('violation'):[];
  const who=r=>esc(r.name&&r.name!==r.email?(r.name+' <'+r.email+'>'):r.email);
  const to=!staff?'<span class="muted">Pick a staff member</span>'
    :(sm&&sm.email)?who({name:sm.name,email:sm.email})
    :`<span class="vio-prev-warn">${esc(staff)} has no email on file${cc.length?': this email goes to the CC list instead':', so nobody gets this email'}</span>`;
  const missing=[!staff&&'staff member',!(State.vio&&State.vio.ruleTitle)&&'rule',!val('vio-desc')&&'description'].filter(Boolean);
  const html=(window.mcqEmail&&mcqEmail._html)?mcqEmail._html(subject,body):('<pre>'+esc(body)+'</pre>');
  let smsBox='';
  if(State.vio&&State.vio.sms){
    const t=vioSmsText({store,staffName:p.staff,created:p.created,category:p.ruleTitle,step});
    smsBox=`<div class="vio-prev-sec">📱 Text message</div>
      <div class="vio-prev-meta"><div><b>From</b><span>${esc(val('vio-sms-from')||'(sender number)')}</span></div><div><b>To</b><span>${esc(val('vio-sms-to')||'(staff mobile)')}</span></div></div>
      <div class="vio-prev-sms">${esc(t)}</div><div class="vio-cc-hint">${t.length} characters · ${t.length<=160?1:Math.ceil(t.length/153)} SMS</div>`;
  }
  mcqModal('👁 Preview', `
    ${missing.length?`<div class="vio-prev-warn" style="margin-bottom:10px">Still to fill in: ${missing.join(', ')}</div>`:''}
    <div class="vio-prev-sec">📧 Email</div>
    <div class="vio-prev-meta">
      <div><b>From</b><span>${esc((cfg.fromName||'MCQ Supermarket Notification')+(cfg.fromEmail?' <'+cfg.fromEmail+'>':''))}</span></div>
      <div><b>To</b><span>${to}</span></div>
      <div><b>CC</b><span>${cc.length?cc.map(who).join(', '):'<span class="muted">nobody</span>'}</span></div>
      <div><b>Subject</b><span>${esc(subject)}</span></div>
      ${office.length?`<div><b>Office copy</b><span>${office.map(who).join(', ')} <span class="muted">(separate email, from Email settings)</span></span></div>`:''}
    </div>
    <iframe class="vio-prev-frame" title="Email preview" sandbox="allow-same-origin" srcdoc="${esc(html)}"
      onload="try{this.style.height=(this.contentDocument.documentElement.scrollHeight+4)+'px'}catch(e){}"></iframe>
    ${smsBox}
    <div class="vio-prev-actions"><button class="btn" onclick="mcqModalClose()">Back to the form</button>
      <button class="btn" style="background:linear-gradient(135deg,#e53935,#c62828);color:#fff;border:0" onclick="mcqModalClose();vioSubmit()"><i class="fas fa-save"></i>&nbsp; Submit Violation</button></div>`, {wide:true});
}
// Shared violation-creation core — used by the manual form (vioSubmit) AND the AI Assistant,
// so both paths create identical records + side-effects (record, audit, save, email, inbox).
function mcqCreateViolation(o){
  o=o||{}; const staff=(o.staff||'').trim(); const store=o.store||State.branch;
  const ruleTitle=o.ruleTitle||o.rule||'Policy violation';
  const severity=o.severity||'Minor', step=o.step||'Verbal Discussion';
  const desc=(o.description||'').trim(), action=o.action||'', followUp=o.followUp||'';
  if(!staff||!desc) return null;
  if(vioIsHiddenName(staff)){ if(!o.quiet) toast(staff+' is hidden from violations — nothing was recorded'); return null; }
  // deterministic-id callers (e.g. the uniform check) pass o.id → if a record with that id
  // already exists, do NOTHING (no duplicate record, no second email) — makes a re-submit or a
  // second device idempotent.
  const id=o.id||makeRecordId('VIO',store);
  if(o.id && (DB.modules.violation.records||[]).some(r=>r.id===id)) return null;
  const rec={id,created:perthDT(),staffName:staff,store,
    category:ruleTitle,severity,step,status:step,description:desc,actionTaken:action,followUpDate:followUp};
  if(o.photo) rec.photo=o.photo;   // evidence photo (e.g. staff not in uniform) — shows in the record detail
  auditLog('create','violation',rec.id,rec.store,null,rec);
  DB.modules.violation.records.unshift(rec);
  if(window.persist) window.persist();
  // email the employee + office recipients
  try{
    const {subject,body}=vioEmailParts({staff,store,ruleTitle,severity,step,created:rec.created,desc,action,followUp});
    const sm=(typeof staffByName==='function')&&staffByName(staff);
    const cc=(o.cc||[]).filter(r=>r&&vioEmailOk(r.email));
    if(sm&&sm.email&&window.mcqEmail){ mcqEmail._brevo([{email:sm.email,name:sm.name}],subject,body,mcqEmail.cfg(),{cc}); toast('📧 Violation emailed to '+sm.name+(cc.length?(' · CC '+cc.length):'')); }
    else if(cc.length&&window.mcqEmail){ mcqEmail._brevo(cc,subject,body,mcqEmail.cfg()); toast('📧 '+staff+' has no email on file — the notice went to the CC list'); }
    if(window.mcqEmail&&mcqEmail.notify) mcqEmail.notify('violation',subject,body,{});
  }catch(e){}
  // a text to the staff member's mobile, when the form asked for one
  try{ if(o.sms&&o.sms.to&&o.sms.from) vioSmsSend(rec,o.sms); }catch(e){}
  // → the employee's own inbox (violation notice) + Superadmin inbox (all stores)
  try{ if(window.mcqMsgSend){ const smi=(typeof staffByName==='function')&&staffByName(staff);
    mcqMsgSend({kind:'violation', store, to_staff_id:(smi&&smi.id)||null,
      subject:`Violation notice — ${ruleTitle} (${step})`,
      body_html:`<p>A violation has been recorded against you.</p><ul><li><b>Rule:</b> ${esc(ruleTitle)}</li><li><b>Severity:</b> ${esc(severity)}</li><li><b>Step:</b> ${esc(step)}</li></ul><p>${esc(desc).replace(/\n/g,'<br>')}</p>${action?`<p><b>Action:</b> ${esc(action)}</p>`:''}`}); } }catch(e){}
  return rec;
}
window.mcqCreateViolation=mcqCreateViolation;
/* Uniform check → violation. ONE per staff per day (deterministic id), so re-submitting the
   checklist or another device syncing never double-records or re-emails. The warning step is
   the count-based next step, so the record label matches the standing the person moves to. */
function mcqCreateUniformViolation(o){
  o=o||{}; const staff=(o.staff||'').trim(); if(!staff) return null;
  const store=o.store||State.branch, date=String(o.date||todayISO());
  const sm=(typeof staffByName==='function')&&staffByName(staff);
  const slug=(sm&&sm.id)?('S'+String(sm.id)):(staff.replace(/[^A-Za-z0-9]+/g,'').slice(0,16).toUpperCase()||'X');
  const id='VIO-UNI-'+date.replace(/-/g,'')+'-'+slug;
  if((DB.modules.violation.records||[]).some(r=>r.id===id)) return null;   // already logged today
  const cur=(typeof vioStanding==='function')?vioStanding(staff,isSuper()?store:null):{count:0};
  const nextStep=(window.VIO_STEPS&&window.vioStepIdxForCount)?VIO_STEPS[vioStepIdxForCount((cur.count||0)+1)]:'Verbal Discussion';
  return mcqCreateViolation({ id, staff, store, photo:o.photo||null, quiet:true,
    ruleTitle:'Uniform & name badge', severity:'Minor', step:nextStep,
    description:'Not in proper uniform / name badge — flagged on the '+(o.session||'')+' checklist'+(o.taskLabel?(' · '+o.taskLabel):'')+'. Automatic reminder sent.' });
}
window.mcqCreateUniformViolation=mcqCreateUniformViolation;
function vioSubmit(){
  const staff=$('#vio-staff').value, desc=$('#vio-desc').value.trim();
  if(!staff||staff.startsWith('—')||!State.vio.ruleTitle||!desc){ toast('Pick a rule, staff and description'); return; }
  const step=$('#vio-step').value;
  const store=storeForWrite($('#vio-store')?.value);
  const pending=($('#vio-cc-in')&&$('#vio-cc-in').value||'').trim();
  if(pending){ vioCcAdd(pending); if(($('#vio-cc-in').value||'').trim()) return; }   // a typed address that is not valid: fix it first
  const cc=((State.vio&&State.vio.cc)||[]).slice();
  let sms=null;
  if(State.vio.sms){
    const to=(($('#vio-sms-to')&&$('#vio-sms-to').value)||'').trim(), from=(($('#vio-sms-from')&&$('#vio-sms-from').value)||'').trim();
    if(!vioPhoneOk(to)){ toast('Type the staff member’s mobile number, or untick “Also text the staff member”'); $('#vio-sms-to').focus(); return; }
    if(!vioSenderOk(from)){ toast('Type the sender number (your store’s or your own mobile)'); $('#vio-sms-from').focus(); return; }
    sms={to,from};
  }
  const rec=mcqCreateViolation({staff,store,ruleTitle:State.vio.ruleTitle,severity:$('#vio-sev2').value,step,
    description:desc,action:$('#vio-action').value,followUp:$('#vio-follow').value,cc,sms});
  if(!rec) return;
  if(sms){ try{ localStorage.setItem(VIO_SMS_FROM,sms.from); }catch(e){} }
  if(cc.length) vioCcRemember(cc);
  State.vio={rule:'',sev:'Minor',step:'Verbal Discussion',tab:'records'}; toast(`✓ Violation logged · ${step}`); buildSidebar(); renderViolation();
}
/* Auto-suggest the step from the staff's ACTIVE violation COUNT (count-based ladder):
   after this new one, standing = ladder(activeCount + 1). 1-3 Verbal, 4 Written, 5 Final, 6+ Termination. */
function vioStaffChange(){
  const staff=$('#vio-staff').value, wrap=$('#vio-suggest-wrap'), hint=$('#vio-suggest'), tag=$('#vio-step-auto');
  if(State.vio&&State.vio.sms) vioSmsFill();
  if(!staff){ if(wrap)wrap.style.display='none'; if(tag)tag.style.display='none'; return; }
  const cur=vioStanding(staff), afterIdx=vioStepIdxForCount(cur.count+1), next=VIO_STEPS[afterIdx];
  const sel=$('#vio-step'); if(sel) sel.value=next; State.vio.step=next;
  if(tag) tag.style.display='';
  const tone=afterIdx>=2?'bad':afterIdx===1?'warn':'info';
  if(wrap&&hint){ wrap.style.display=''; hint.className='vio-suggest tone-'+tone;
    hint.innerHTML = cur.count
      ? `🔁 <b>${esc(staff)}</b> currently has <b>${cur.count}</b> active violation(s) → <b>${esc(cur.step)}</b>. Logging this one makes it <b>${cur.count+1}</b> → new standing: <b>${esc(next)}</b>${afterIdx>=2?' ⚠️':''}`
      : `🟢 <b>${esc(staff)}</b> has a clean record — this will be their <b>1st</b> → <b>${esc(next)}</b>.`;
  }
}
/* ---- per-employee violation card: everyone's full record + current (count-based) standing,
   with Remove/Restore for Manager & Super (removing lowers the standing automatically) ---- */
function vioCanManage(){ return State.account && (State.account.role==='admin' || State.account.role==='super'); }
function vioPerson(name){
  if(!name) return;
  const store=isSuper()?null:State.branch;
  const recs=vioRecordsFor(name,store).slice().sort((a,b)=>String(b.created||'').localeCompare(String(a.created||'')));
  const st=vioStandingFromRecords(recs);
  const head=st.step
    ? `<div class="vio-standing" style="--sc:${st.color}"><div class="vio-standing-h"><span class="vio-standing-badge">${esc(st.step)}</span>
         <div class="vio-standing-txt"><b>${esc(name)}</b><small>${st.count} active${st.total>st.count?` · ${st.total-st.count} removed`:''} · ${st.total} total</small></div></div>${vioLadderHTML(st.idx)}</div>`
    : `<div class="vio-standing good"><div class="vio-standing-h"><span class="vio-standing-badge ok">✓ Good standing</span><div class="vio-standing-txt"><b>${esc(name)}</b><small>No active violations</small></div></div></div>`;
  const rows=recs.length?recs.map(r=>{
    const act=vioIsActive(r), info=vioIsInfo(r);
    return `<div class="vp-row ${act&&!info?'':'off'}">
      <span class="badge ${info?'':toneOf(r.severity)}"${info?' style="background:#e0f2fe;color:#0369a1"':''}>${info?'info':esc(r.severity||'')}</span>
      <div class="vp-main"><b>${esc(r.category||'Violation')}</b><small>${esc((r.created||'').slice(0,16))}${info?' · not a violation':` · logged as ${esc(r.step||'—')}${act?'':` · <i>${esc(r.status)}</i>`}`}${!info&&!act&&r.removeReason?` · <span style="color:#64748b">reason: ${esc(r.removeReason)}</span>`:''}${info&&r.reasonNote?` · <span style="color:#0369a1">note: ${esc(r.reasonNote)}</span>`:''}</small>
        ${r.description?`<div class="vp-desc">${esc(r.description)}</div>`:''}</div>
      ${vioCanManage()?(info
        ? `<button class="btn xs" onclick="vioNotePrompt('${ckJS(r.id)}','${ckJS(r.store||'')}','${ckJS(name)}')">${r.reasonNote?'Edit reason':'📝 Note reason'}</button>`
        : (act
          ? `<button class="btn xs" style="color:var(--bad);border-color:#f3c9c9" onclick="vioRemovePrompt('${ckJS(r.id)}','${ckJS(r.store||'')}','${ckJS(name)}')">Remove</button>`
          : `<button class="btn xs" onclick="vioSetStatus('${ckJS(r.id)}','${ckJS(r.store||'')}','restore','${ckJS(name)}')">Restore</button>`)):''}
    </div>`; }).join(''):'<div class="empty">No records.</div>';
  mcqModal(`⚖️ ${esc(name)} — violation record`, `${head}
    <div class="vp-note fhint" style="margin:10px 0">Standing is based on <b>active</b> violations. Removing one (reason accepted) lowers the level automatically.</div>
    <div class="vp-list">${rows}</div>`, {wide:true});
}
/* Removing a violation needs a written REASON (mandatory) — captured on the record + audit.
   This especially matters for the Deputy auto "Late clock-in" violations so a manager can't
   silently wipe a lateness record. The Remove button opens vioRemovePrompt → vioConfirmRemove. */
function vioRemovePrompt(id,store,name){
  const recs=(((DB.modules||{}).violation||{}).records||[]);
  const r=recs.find(x=>x.id===id&&(!store||x.store===store)); if(!r) return;
  const isLate = r.category==='Late clock-in' || String(r.id||'').startsWith('VIO-ATT') || r.auto===true;
  mcqModal(isLate?'⏰ Remove late clock-in violation':'🗑 Remove violation', `
    <div class="rail-tip" style="margin-bottom:12px">Removing this lowers <b>${esc(name)}</b>'s standing. A written <b>reason is required</b>${isLate?' to remove a late clock-in':''} — it is kept on the record and in the audit log.</div>
    <div class="vp-desc" style="margin:0 0 12px;background:#f8fafc;border:1px solid var(--line);border-radius:10px;padding:10px">
      <b>${esc(r.category||'Violation')}</b> · ${esc(r.step||'')} · ${esc((r.created||'').slice(0,16))}${r.description?`<div style="margin-top:4px;color:#64748b">${esc(r.description)}</div>`:''}</div>
    <label class="field"><span style="font-weight:800">Reason for removing <span class="req">*</span></span>
      <textarea id="vio-remove-reason" rows="3" placeholder="${isLate?'e.g. Approved late start · traffic accident · clocked in by mistake · roster error':'e.g. Accepted explanation · logged in error'}" oninput="var b=document.getElementById('vio-remove-go'); if(b){ b.disabled=!this.value.trim(); b.style.opacity=this.value.trim()?'1':'.5'; }" style="width:100%;margin-top:5px"></textarea></label>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="mcqModalClose()">Cancel</button>
      <button class="btn" id="vio-remove-go" disabled style="background:linear-gradient(135deg,#e53935,#c62828);color:#fff;border:0;opacity:.5" onclick="vioConfirmRemove('${ckJS(id)}','${ckJS(store||'')}','${ckJS(name)}')"><i class="fas fa-trash"></i>&nbsp; Remove violation</button>
    </div>`, {});
  setTimeout(()=>{ var t=document.getElementById('vio-remove-reason'); if(t) t.focus(); }, 60);
}
function vioConfirmRemove(id,store,name){
  var el=document.getElementById('vio-remove-reason'); var reason=(el&&el.value||'').trim();
  if(!reason){ toast('Please enter a reason to remove this violation'); if(el) el.focus(); return; }
  vioSetStatus(id,store,'Removed',name,reason);
}
function vioSetStatus(id,store,status,name,reason){
  const recs=(((DB.modules||{}).violation||{}).records||[]);
  const r=recs.find(x=>x.id===id&&(!store||x.store===store)); if(!r) return;
  if(status!=='restore' && !String(reason||'').trim()){ toast('A reason is required to remove a violation'); return; }   // safety net: never remove without a reason
  const before=JSON.parse(JSON.stringify(r));
  if(status==='restore'){ r.status=r.step||'Verbal Discussion'; delete r.removeReason; delete r.removedBy; delete r.removedAt; }
  else { r.status=status; r.removeReason=String(reason).trim();
    r.removedBy=(State.account&&(State.account.name||State.account.staffName))||'Manager';
    r.removedAt=(typeof perthDT==='function')?perthDT():''; }
  auditLog('update','violation',r.id,r.store,before,r, status==='restore'?'restored':('removed · reason: '+r.removeReason));
  if(window.persist) window.persist();
  toast(status==='restore'?'↩ Violation restored':'🗑 Violation removed — standing updated');
  if(name) vioPerson(name);         // refresh the modal (standing recomputes live; also replaces the reason modal)
  if(State.route&&State.route.mod==='violation') renderViolation();   // refresh stats/records behind it
}
function vioLookup(){ const el=document.getElementById('vio-lookup'); const n=el&&el.value.trim(); if(n&&!n.startsWith('—')) vioPerson(n); else toast('Pick a staff member first'); }
window.vioPerson=vioPerson; window.vioSetStatus=vioSetStatus; window.vioLookup=vioLookup;
window.vioRemovePrompt=vioRemovePrompt; window.vioConfirmRemove=vioConfirmRemove;

/* ---- type filter (Clock-in late / Clock-out late / Other violations) ---- */
function vioSetType(t){ State.vio=State.vio||{}; State.vio.type=t; renderViolation(); }              // stay on current tab
function vioTypeGo(t){ State.vio=State.vio||{}; State.vio.type=t; State.vio.tab='records'; renderViolation(); }   // jump to Records filtered
function vioTypeSeg(){
  const t=(State.vio&&State.vio.type)||'all';
  const b=(k,lb)=>`<button class="seg-btn ${t===k?'active':''}" onclick="vioSetType('${k}')">${lb}</button>`;
  return `<div class="seg seg-light">${b('all','📋 All')}${b('clockin','🕐 Clock-in late')}${b('clockout','🚪 Clock-out late')}${b('manual','⚠️ Other')}${b('removed','🚫 Removed')}</div>`;
}
function vioTypeTile(type,ic,color,lbl,sub,n){
  return `<button class="vio-typetile" onclick="vioTypeGo('${type}')" style="text-align:left;background:var(--card,#fff);border:1.5px solid var(--line);border-left:5px solid ${color};border-radius:12px;padding:12px 14px;cursor:pointer;display:flex;flex-direction:column;gap:2px;box-shadow:var(--shadow)">
    <div style="display:flex;align-items:center;gap:8px"><span style="font-size:18px">${ic}</span><b style="font-size:22px;color:${color}">${n}</b></div>
    <div style="font-weight:800;font-size:12.5px">${esc(lbl)}</div><div style="font-size:11px;color:var(--muted)">${esc(sub)}</div></button>`;
}
window.vioSetType=vioSetType; window.vioTypeGo=vioTypeGo;

/* ---- Clock-out late is NOT a violation: no Remove, only a required "reason note" (kept for the report) ---- */
function vioNotePrompt(id,store,name){
  const recs=(((DB.modules||{}).violation||{}).records||[]);
  const r=recs.find(x=>x.id===id&&(!store||x.store===store)); if(!r) return;
  mcqModal('📝 Note reason — Late clock-out', `
    <div class="rail-tip" style="margin-bottom:12px">Clocking out late is <b>not a violation</b> and this record stays on file. Add <b>${esc(name)}</b>'s reason (why they clocked out late) — it is kept for the report.</div>
    <div class="vp-desc" style="margin:0 0 12px;background:#f0f9ff;border:1px solid #bae6fd;border-radius:10px;padding:10px">
      <b>${esc(r.category||'Late clock-out')}</b> · ${esc((r.created||'').slice(0,16))}${r.description?`<div style="margin-top:4px;color:#64748b">${esc(r.description)}</div>`:''}</div>
    <label class="field"><span style="font-weight:800">Employee's reason <span class="req">*</span></span>
      <textarea id="vio-note-reason" rows="3" placeholder="e.g. Served a late customer · helped close · manager asked to stay back" oninput="var b=document.getElementById('vio-note-go'); if(b){ b.disabled=!this.value.trim(); b.style.opacity=this.value.trim()?'1':'.5'; }" style="width:100%;margin-top:5px">${esc(r.reasonNote||'')}</textarea></label>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="mcqModalClose()">Cancel</button>
      <button class="btn primary" id="vio-note-go" ${r.reasonNote?'':'disabled'} style="background:#0891b2;border-color:#0891b2;color:#fff${r.reasonNote?'':';opacity:.5'}" onclick="vioConfirmNote('${ckJS(id)}','${ckJS(store||'')}','${ckJS(name)}')"><i class="fas fa-pen"></i>&nbsp; Save reason</button>
    </div>`, {});
  setTimeout(()=>{ var t=document.getElementById('vio-note-reason'); if(t) t.focus(); }, 60);
}
function vioConfirmNote(id,store,name){
  var el=document.getElementById('vio-note-reason'); var reason=(el&&el.value||'').trim();
  if(!reason){ toast('Please enter the reason'); if(el) el.focus(); return; }
  const recs=(((DB.modules||{}).violation||{}).records||[]);
  const r=recs.find(x=>x.id===id&&(!store||x.store===store)); if(!r) return;
  const before=JSON.parse(JSON.stringify(r));
  r.reasonNote=reason;
  r.notedBy=(State.account&&(State.account.name||State.account.staffName))||'Manager';
  r.notedAt=(typeof perthDT==='function')?perthDT():'';
  auditLog('update','violation',r.id,r.store,before,r,'clock-out reason noted: '+reason);
  if(window.persist) window.persist();
  toast('📝 Reason saved');
  if(name) vioPerson(name);
  if(State.route&&State.route.mod==='violation') renderViolation();
}
window.vioNotePrompt=vioNotePrompt; window.vioConfirmNote=vioConfirmNote;

/* ============================================================ TRAINING ASSESSMENT */
const TRN_RATINGS=[['Excellent','#2E7D32','#E8F5E9'],['Good','#1565C0','#E3F2FD'],['Satisfactory','#F57C00','#FFF3E0'],['Needs work','#C62828','#FDECEA']];
/* training topics are DERIVED from the live checklist: role = department, topics grouped by area */
function trnTopics(){ const t={}; ((DB.checklist&&DB.checklist.items)||[]).forEach(it=>{ const d=it[0],a=it[1],task=it[2]; (t[d]=t[d]||{}); (t[d][a]=t[d][a]||[]); if(!t[d][a].includes(task)) t[d][a].push(task); }); return t; }
function trnDate(which,val){ State.trn=State.trn||{}; State.trn[which]=val; renderTraining(); }
function trnFilteredRecs(){ const from=State.trn&&State.trn.from||'', to=State.trn&&State.trn.to||'';
  return scopedRecords('training').filter(r=>{ const d=String(r.sessionDate||'').slice(0,10); if(from&&(!d||d<from))return false; if(to&&(!d||d>to))return false; return true; }); }
function trnExport(fmt){ const cols=[{label:'Ref',get:r=>r.id},{label:'Trainee',get:r=>r.traineeName},{label:'Role',get:r=>r.traineeRole},{label:'Trainer',get:r=>r.trainerName},{label:'Date',get:r=>r.sessionDate},{label:'Rating',get:r=>r.overallRating},{label:'Status',get:r=>r.status}]; expRecords('Training Sessions',cols,trnFilteredRecs(),fmt); }
function renderTraining(){
  setAccent('#c0392b'); setCrumb('🎓','Training Assessment','Score staff training by role & checklist task');
  if(!State.trn) State.trn={mode:'list',role:'',rating:'',items:[]};
  if(State.trn.mode==='new') return trnForm();
  const recs=scopedRecords('training');
  const done=recs.filter(r=>r.status==='Completed').length;
  const roles=Object.keys(trnTopics()).length;
  const thisMonth=recs.filter(r=>(r.sessionDate||'').slice(0,7)===perthMonth()).length;
  const ratingColor=v=>(TRN_RATINGS.find(r=>r[0]===v)||['','#888','#eee']);
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#fdeaea">🎓</div><div><h2>Training Assessment</h2><p>Run and score staff training sessions; track who is achieving each skill.</p></div>
      <div class="ph-actions">${expMenu('trnExport')}<button class="btn primary" onclick="trnNew()"><i class="fas fa-plus"></i>&nbsp; New session</button></div></div>
    <div class="kpi-grid">
      <div class="kpi tone-info"><div class="k-top"><div class="k-ic">🎓</div></div><div class="k-val">${recs.length}</div><div class="k-lbl">Sessions</div></div>
      <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">✅</div></div><div class="k-val">${done}</div><div class="k-lbl">Completed</div></div>
      <div class="kpi tone-warn"><div class="k-top"><div class="k-ic">📅</div></div><div class="k-val">${thisMonth}</div><div class="k-lbl">This month</div></div>
      <div class="kpi tone-mute"><div class="k-top"><div class="k-ic">🧰</div></div><div class="k-val">${roles}</div><div class="k-lbl">Roles</div></div></div>
    <div class="section-title">Sessions</div>
    <div class="toolbar"><span class="count-chip">📋 ${trnFilteredRecs().length} session${trnFilteredRecs().length!==1?'s':''}</span>
      <div class="filter f-daterange"><label>Date</label><input type="date" value="${esc(State.trn.from||'')}" onchange="trnDate('from',this.value)"><span>→</span><input type="date" value="${esc(State.trn.to||'')}" onchange="trnDate('to',this.value)"></div>
      ${(State.trn.from||State.trn.to)?`<button class="btn sm" onclick="State.trn.from='';trnDate('to','')">✕ Clear</button>`:''}</div>
    <div class="card"><div class="table-wrap"><table class="grid" id="trn-table"><thead><tr><th>Ref</th><th>Trainee</th><th>Role</th><th>Trainer</th><th>Date</th><th>Rating</th><th>Status</th></tr></thead><tbody>
      ${(()=>{const lr=trnFilteredRecs();return lr.length?lr.map(r=>{const ri=ratingColor(r.overallRating);return `<tr onclick='openDetail("training","${esc(r.id)}","${ckJS(r.store||'')}")'><td class="cell-id">${esc(r.id)}</td><td><b>${esc(r.traineeName)}</b></td><td><span class="badge mute">${esc(r.traineeRole)}</span></td><td>${esc(r.trainerName||'')}</td><td>${esc(r.sessionDate||'')}</td><td>${r.overallRating?`<span class="rating-badge" style="background:${ri[2]};color:${ri[1]}">${esc(r.overallRating)}</span>`:'—'}</td><td>${badge(r.status)}</td></tr>`;}).join(''):'<tr><td colspan="7"><div class="empty">No sessions in this range.</div></td></tr>';})()}
    </tbody></table></div></div>`;
}
function trnNew(){ State.trn={mode:'new',role:'',rating:'',items:[]}; renderTraining(); }
function trnBack(){ State.trn.mode='list'; renderTraining(); }
function trnForm(){
  setCrumb('🎓','New Training Session','Score each topic by role');
  const staff=DB.staff.filter(x=>isSuper()||x.store===State.branch).map(x=>x.name);
  const roles=Object.keys(trnTopics());
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#fdeaea">🎓</div><div><h2>New Training Session</h2><p>Pick a role to load its topics, then mark each as Achieved / Needs practice / Not covered.</p></div>
      <div class="ph-actions"><button class="btn" onclick="trnBack()"><i class="fas fa-arrow-left"></i>&nbsp; Back</button></div></div>
    <div class="card trn-sec"><div class="trn-sec-h"><span class="sec-num">1</span> Session information</div><div class="card-pad">
      <div class="grid2">
        <div class="field"><label>Trainee <span class="req">*</span></label><input id="trn-name" list="trn-staff" placeholder="Select or type name"><datalist id="trn-staff">${staff.map(n=>`<option value="${esc(n)}">`).join('')}</datalist></div>
        <div class="field"><label>Role <span class="req">*</span></label><select id="trn-role" onchange="trnRole(this.value)"><option value="">— Select role —</option>${roles.map(r=>`<option>${esc(r)}</option>`).join('')}</select></div>
        <div class="field"><label>Trainer</label><input id="trn-trainer" list="trn-staff" placeholder="Who ran the training?"></div>
        <div class="field"><label>Date</label><input type="date" id="trn-date" value="${todayISO()}"></div>
      </div></div></div>
    <div class="card trn-sec"><div class="trn-sec-h"><span class="sec-num">2</span> Training topics <span class="trn-count" id="trn-count">0 achieved · 0 needs practice</span></div><div class="card-pad">
      <div class="trn-legend"><span><i class="dot" style="background:#43A047"></i>Achieved</span><span><i class="dot" style="background:#FB8C00"></i>Needs practice</span><span><i class="dot" style="background:#9E9E9E"></i>Not covered</span></div>
      <div id="trn-topics"><div class="topics-ph">Select a role above to load training topics</div></div></div></div>
    <div class="card trn-sec"><div class="trn-sec-h"><span class="sec-num">3</span> Summary &amp; rating</div><div class="card-pad">
      <label class="field-lbl">Overall rating</label>
      <div class="rating-opts" id="trn-rating">${TRN_RATINGS.map(r=>`<button type="button" class="ropt" style="--rc:${r[1]}" data-v="${r[0]}" onclick="trnRate(this)"><b style="color:${r[1]}">${r[0]}</b></button>`).join('')}</div>
      <div class="grid2" style="margin-top:14px">
        <div class="field"><label>⭐ Key achievements</label><textarea id="trn-ach"></textarea></div>
        <div class="field"><label>🔧 Needs more practice</label><textarea id="trn-imp"></textarea></div>
      </div></div></div>
    <button class="btn primary lg" style="margin:6px 0 16px" onclick="trnSave()"><i class="fas fa-save"></i>&nbsp; Submit Training Report</button>`;
}
function trnRole(role){ const c=$('#trn-topics'); const topics=trnTopics()[role]; if(!role||!topics){c.innerHTML='<div class="topics-ph">Select a role…</div>';return;}
  State.trn.role=role; let html='';
  Object.entries(topics).forEach(([cat,items])=>{ html+=`<div class="cat-h2">${esc(cat)}</div>`;
    items.forEach((it,i)=>{ const id=cat+'::'+it; html+=`<div class="trow s-not" data-id="${esc(id)}"><span class="tname">${esc(it)}</span><div class="sbtns">
      <button class="sbtn" data-s="achieved" onclick="trnStatus(this,'achieved')" title="Achieved"><i class="fas fa-check"></i></button>
      <button class="sbtn" data-s="needs" onclick="trnStatus(this,'needs')" title="Needs practice"><i class="fas fa-exclamation"></i></button>
      <button class="sbtn active-not" data-s="not" onclick="trnStatus(this,'not')" title="Not covered"><i class="fas fa-minus"></i></button></div></div>`; });
  });
  c.innerHTML=html; trnCount();
}
function trnStatus(btn,s){ const row=btn.closest('.trow'); row.querySelectorAll('.sbtn').forEach(b=>b.className='sbtn'); btn.className='sbtn active-'+(s==='achieved'?'ach':s==='needs'?'needs':'not'); row.className='trow s-'+(s==='achieved'?'ach':s==='needs'?'needs':'not'); trnCount(); }
function trnCount(){ const rows=[...document.querySelectorAll('#trn-topics .trow')]; const a=rows.filter(r=>r.classList.contains('s-ach')).length, n=rows.filter(r=>r.classList.contains('s-needs')).length;
  const el=$('#trn-count'); if(el) el.textContent=`${a} achieved · ${n} needs practice`; }
function trnRate(btn){ document.querySelectorAll('#trn-rating .ropt').forEach(b=>b.classList.remove('on')); btn.classList.add('on'); State.trn.rating=btn.dataset.v; }
function trnSave(){ const name=$('#trn-name').value.trim(), role=$('#trn-role').value;
  if(!name||!role){ toast('Enter trainee name and role'); return; }
  const rows=[...document.querySelectorAll('#trn-topics .trow')]; const ach=rows.filter(r=>r.classList.contains('s-ach')).length; const tot=rows.length||0;
  const id=makeRecordId('TRN',State.branch);
  const rec={id,created:perthDT(),traineeName:name,traineeRole:role,trainerName:$('#trn-trainer').value,
    sessionDate:$('#trn-date').value,status:'Completed',overallRating:State.trn.rating||'Good',score:`${ach}/${tot}`,keyAchievements:$('#trn-ach').value,needsImprovement:$('#trn-imp').value,store:State.branch};
  auditLog('create','training',rec.id,rec.store,null,rec);
  DB.modules.training.records.unshift(rec);
  if(window.persist) window.persist();
  State.trn={mode:'list'}; toast(`✓ Training saved · ${ach}/${tot} achieved`); buildSidebar(); renderTraining();
}

/* ============================================================ MONTHLY REWARDS */
function renderReward(){
  setAccent('#2e7d32'); setCrumb('🏆','Monthly Rewards','Recognise & reward your team');
  const recs=scopedRecords('reward');
  const months=[...new Set(recs.map(r=>r.rewardMonth))].sort().reverse();
  const month=State.rwdMonth||months[0]||perthMonth();
  const mRecs=recs.filter(r=>r.rewardMonth===month);
  const eom=mRecs.find(r=>r.awardType==='Employee of the Month');
  const staff=['— Select staff —',...DB.staff.filter(x=>isSuper()||x.store===State.branch).map(x=>x.name)];
  const awards=['Employee of the Month','Best Customer Service','Best Team Player','Perfect Attendance','Cleanliness Champion'];
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#e7f6ee">🏆</div><div><h2>Monthly Rewards</h2><p>Decide and track monthly staff awards and goodwill amounts.</p></div>
      <div class="ph-actions"><select class="login-input" style="width:auto" onchange="rwdMonth(this.value)">${months.concat(months.includes(month)?[]:[month]).map(m=>`<option ${m===month?'selected':''}>${esc(m)}</option>`).join('')}</select>${expMenu('rwdExport')}</div></div>
    ${eom?`<div class="winner"><div class="winner-medal">🏆</div><div><div class="winner-cap">Employee of the Month · ${esc(month)}</div><div class="winner-name">${esc(eom.staffName)}</div><div class="winner-sub">${esc(eom.store||'')} · $${eom.rewardAmount||0} reward · ${esc(eom.status)}</div></div></div>`:''}
    <div class="kpi-grid">
      <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">🏅</div></div><div class="k-val">${mRecs.length}</div><div class="k-lbl">Awards this month</div></div>
      <div class="kpi tone-info"><div class="k-top"><div class="k-ic">💵</div></div><div class="k-val">$${mRecs.reduce((s,r)=>s+(+r.rewardAmount||0),0)}</div><div class="k-lbl">Total reward $</div></div>
      <div class="kpi tone-warn"><div class="k-top"><div class="k-ic">⏳</div></div><div class="k-val">${mRecs.filter(r=>r.status==='Proposed').length}</div><div class="k-lbl">Pending</div></div>
      <div class="kpi tone-mute"><div class="k-top"><div class="k-ic">👥</div></div><div class="k-val">${new Set(recs.map(r=>r.staffName)).size}</div><div class="k-lbl">Staff recognised</div></div></div>
    <div class="vio-grid">
      <div class="card"><div class="card-head"><h3><i class="fas fa-award"></i>&nbsp; Give an award</h3></div><div class="card-pad"><div class="grid2">
        <div class="field"><label>Award</label><select id="rwd-type">${awards.map(a=>`<option>${esc(a)}</option>`).join('')}</select></div>
        <div class="field"><label>Staff</label>${staffPick('rwd-staff','','','Search staff…')}</div>
        <div class="field"><label>Store</label><select id="rwd-store">${(isSuper()?DB.stores:[State.branch]).map(s=>`<option>${esc(s)}</option>`).join('')}</select></div>
        <div class="field"><label>Amount ($)</label><input type="number" id="rwd-amt" placeholder="100"></div>
        <div class="field full"><label>Notes</label><textarea id="rwd-notes"></textarea></div>
      </div><button class="btn primary block" style="margin-top:12px" onclick="rwdSubmit()">🏆 Award staff</button></div></div>
      <div><div class="section-title" style="margin-top:0">Awards · ${esc(month)}</div>
        <div class="card"><div class="table-wrap"><table class="grid"><thead><tr><th>Award</th><th>Staff</th><th>$</th><th>Status</th></tr></thead><tbody>
        ${mRecs.length?mRecs.map(r=>`<tr onclick='openDetail("reward","${esc(r.id)}","${ckJS(r.store||'')}")'><td><span class="badge ok">${esc(r.awardType)}</span></td><td><b>${esc(r.staffName)}</b><div class="cell-sub">${esc(r.store||'')}</div></td><td class="num">${r.rewardAmount||0}</td><td>${badge(r.status)}</td></tr>`).join(''):'<tr><td colspan="4"><div class="empty">No awards yet this month.</div></td></tr>'}
        </tbody></table></div></div></div>
    </div>`;
}
function rwdMonth(m){ State.rwdMonth=m; renderReward(); }
function rwdExport(fmt){ const cols=[{label:'Month',get:r=>r.rewardMonth},{label:'Award',get:r=>r.awardType},{label:'Staff',get:r=>r.staffName},{label:'Store',get:r=>r.store},{label:'Amount ($)',get:r=>r.rewardAmount||0},{label:'Status',get:r=>r.status}]; expRecords('Monthly Rewards',cols,scopedRecords('reward'),fmt); }
function rwdSubmit(){ const staff=$('#rwd-staff').value.trim(); if(!staff||staff.startsWith('—')){toast('Select a staff member');return;}
  const month=State.rwdMonth||perthMonth();
  const store=storeForWrite($('#rwd-store')?.value);
  const rec={id:makeRecordId('RWD',store),rewardMonth:month,awardType:$('#rwd-type').value,staffName:staff,store,rewardAmount:+$('#rwd-amt').value||0,status:'Proposed',created:perthDT()};
  auditLog('create','reward',rec.id,rec.store,null,rec);
  DB.modules.reward.records.unshift(rec);
  if(window.persist) window.persist();
  toast('🏆 Award added'); buildSidebar(); renderReward();
}

/* ============================================================ RAISE SALARY REVIEW */
function renderRaise(){
  setAccent('#6a1b9a'); setCrumb('💸','Raise Salary Review','Review & approve pay-rate changes');
  const recs=scopedRecords('raise');
  const staff=['— Select staff —',...DB.staff.filter(x=>isSuper()||x.store===State.branch).map(x=>x.name)];
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#f3e8fb">💸</div><div><h2>Raise Salary Review</h2><p>Track current vs proposed pay rates and approval decisions.</p></div><div class="ph-actions">${expMenu('raiExport')}</div></div>
    <div class="kpi-grid">
      <div class="kpi tone-info"><div class="k-top"><div class="k-ic">📄</div></div><div class="k-val">${recs.length}</div><div class="k-lbl">Reviews</div></div>
      <div class="kpi tone-warn"><div class="k-top"><div class="k-ic">⏳</div></div><div class="k-val">${recs.filter(r=>r.status==='Submitted').length}</div><div class="k-lbl">Submitted</div></div>
      <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">✅</div></div><div class="k-val">${recs.filter(r=>r.status==='Approved').length}</div><div class="k-lbl">Approved</div></div>
      <div class="kpi tone-bad"><div class="k-top"><div class="k-ic">🚫</div></div><div class="k-val">${recs.filter(r=>r.status==='Declined').length}</div><div class="k-lbl">Declined</div></div></div>
    <div class="vio-grid">
      <div class="card"><div class="card-head"><h3><i class="fas fa-file-signature"></i>&nbsp; Create raise review</h3></div><div class="card-pad"><div class="grid2">
        <div class="field"><label>Staff</label>${staffPick('rai-staff','','','Search staff…',{onchange:'raiPerfHint()'})}</div>
        <div class="field"><label>Review month</label><input type="month" id="rai-month" value="${perthMonth()}"></div>
        <div class="field full" id="rai-perf-wrap" style="display:none"><div class="vio-suggest" id="rai-perf"></div></div>
        <div class="field"><label>Current rate ($/h)</label><input type="number" step="0.5" id="rai-cur" placeholder="27.50"></div>
        <div class="field"><label>Proposed rate ($/h)</label><input type="number" step="0.5" id="rai-prop" placeholder="29.00"></div>
        <div class="field"><label>Effective date</label><input type="date" id="rai-eff"></div>
        <div class="field full"><label>Manager notes</label><textarea id="rai-notes"></textarea></div>
      </div><button class="btn primary block" style="margin-top:12px" onclick="raiSubmit()">📤 Submit review</button></div></div>
      <div><div class="section-title" style="margin-top:0">Reviews</div>
        <div class="card"><div class="table-wrap"><table class="grid"><thead><tr><th>Staff</th><th>Current</th><th>Proposed</th><th>Change</th><th>Status</th></tr></thead><tbody>
        ${recs.length?recs.map(r=>{const up=(+r.proposedRate)-(+r.currentRate);return `<tr onclick='openDetail("raise","${esc(r.id)}","${ckJS(r.store||'')}")'><td><b>${esc(r.staffName)}</b><div class="cell-sub">${esc(r.store||'')}</div></td><td class="num">$${r.currentRate}</td><td class="num">$${r.proposedRate}</td><td class="num" style="color:${up>=0?'#0a8a5f':'#d13030'}">${up>=0?'+':''}$${up.toFixed(2)}</td><td>${badge(r.status)}</td></tr>`;}).join(''):'<tr><td colspan="5"><div class="empty">No reviews.</div></td></tr>'}
        </tbody></table></div></div></div>
    </div>`;
}
function raiPerfHint(){ const name=$('#rai-staff').value, wrap=$('#rai-perf-wrap'), hint=$('#rai-perf');
  if(!name||name.startsWith('—')){ if(wrap)wrap.style.display='none'; return; }
  const p=perfScore(name); const tone=p.band.tone==='ok'?'info':p.band.tone;
  if(wrap&&hint){ wrap.style.display=''; hint.className='vio-suggest tone-'+tone;
    hint.innerHTML=`📊 <b>${esc(name)}</b> performance score: <b>${p.total} pts</b> (base 100, this period) · <b>${esc(p.band.label)}</b> → <b>${esc(p.raise)}</b>. <a href="#/performance" onclick="setTimeout(()=>perfPick('${ckJS(name)}'),50)">Open full scorecard →</a>`; }
}
function raiExport(fmt){ const cols=[{label:'Staff',get:r=>r.staffName},{label:'Store',get:r=>r.store},{label:'Review month',get:r=>r.reviewMonth},{label:'Current ($/h)',get:r=>r.currentRate},{label:'Proposed ($/h)',get:r=>r.proposedRate},{label:'Change',get:r=>((+r.proposedRate)-(+r.currentRate)).toFixed(2)},{label:'Effective',get:r=>r.effectiveDate},{label:'Status',get:r=>r.status}]; expRecords('Raise Salary Reviews',cols,scopedRecords('raise'),fmt); }
function raiSubmit(){ const staff=$('#rai-staff').value.trim(); if(!staff||staff.startsWith('—')){toast('Select a staff member');return;}
  const staffStore=(DB.staff.find(x=>x.name===staff)||{}).store;
  const store=storeForWrite(staffStore||State.branch);
  const rec={id:makeRecordId('RAI',store),staffName:staff,store,reviewMonth:$('#rai-month').value,currentRate:+$('#rai-cur').value||0,proposedRate:+$('#rai-prop').value||0,effectiveDate:$('#rai-eff').value,status:'Submitted',managerNotes:$('#rai-notes').value,created:perthDT()};
  auditLog('create','raise',rec.id,rec.store,null,rec);
  DB.modules.raise.records.unshift(rec);
  if(window.persist) window.persist();
  toast('📤 Raise review submitted'); buildSidebar(); renderRaise();
}

/* ============================================================ BIRTHDAY GIVEAWAYS
   Birthdays come STRAIGHT from each staff member's Date of birth (profile) — nothing
   to enter twice, per store automatically. The gift plan (favourite gift / Planned /
   Given) is the only thing managers add. */
function bdStaffList(){
  return (DB.staff||[]).filter(s=>s.dob && s.active!==0 && !s.archived &&
    (isSuper() ? (!State.superStore||State.superStore==='ALL'||s.store===State.superStore) : s.store===State.branch));
}
function bdCalc(dob){
  const t=new Date(); t.setHours(0,0,0,0);
  const [Y,M,D]=String(dob).split('-').map(Number);
  if(!Y||!M||!D) return null;
  let next=new Date(t.getFullYear(),M-1,D); if(next<t) next=new Date(t.getFullYear()+1,M-1,D);
  const du=Math.round((next-t)/86400000);
  return {du, turning:next.getFullYear()-Y, month:M, day:D,
    label:next.toLocaleDateString('en-AU',{day:'numeric',month:'short'})};
}
function bdGiftRec(s){ return (DB.modules.birthday.records||[]).find(r=>(r.staffId&&String(r.staffId)===String(s.id))||(r.staffName===s.name&&r.store===s.store)); }
function bdExport(fmt){ const cols=[{label:'Staff',get:r=>r.name},{label:'Store',get:r=>r.store},{label:'Dept',get:r=>r.dept||''},{label:'Birthday',get:r=>r.dob},{label:'In (days)',get:r=>r.bd.du},{label:'Favourite gift',get:r=>r.gift||''},{label:'Status',get:r=>r.status||''}];
  const rows=bdStaffList().map(s=>{const g=bdGiftRec(s)||{}; const bd=bdCalc(s.dob); return bd?{...s,bd,gift:g.favoriteGift||'',status:g.status||''}:null;}).filter(Boolean).sort((a,b)=>a.bd.du-b.bd.du);
  expRecords('Birthdays — '+(isSuper()?(State.superStore&&State.superStore!=='ALL'?State.superStore:'All stores'):State.branch),cols,rows,fmt); }
function renderBirthday(){
  setAccent('#f9a825'); setCrumb('🎂','Birthdays','From staff profiles · '+(isSuper()?(State.superStore&&State.superStore!=='ALL'?State.superStore:'all stores'):('MCQ '+State.branch)));
  const list=bdStaffList().map(s=>{ const bd=bdCalc(s.dob); const g=bdGiftRec(s)||{}; return bd?{...s,bd,gift:g.favoriteGift||'',status:g.status||''}:null; }).filter(Boolean).sort((a,b)=>a.bd.du-b.bd.du);
  const todayList=list.filter(r=>r.bd.du===0), next7=list.filter(r=>r.bd.du<=7), next30=list.filter(r=>r.bd.du<=30);
  const m=perthNow().getMonth()+1, thisMonth=list.filter(r=>r.bd.month===m);
  const missing=(DB.staff||[]).filter(s=>!s.dob && s.active!==0 && !s.archived && (isSuper()? (!State.superStore||State.superStore==='ALL'||s.store===State.superStore) : s.store===State.branch)).length;
  const next=list.find(r=>r.bd.du>0);
  const hero = todayList.length
    ? `<div class="bd-hero" style="background:linear-gradient(120deg,#fff7e0,#ffe9f2);color:#7c2d12"><div class="bd-days"><b>🎉</b><span>today</span></div><div><div class="bd-cap">Happy birthday!</div>
        <div class="bd-name">${todayList.map(r=>esc(r.name)).join(' · ')}</div>
        <div class="bd-tags">${todayList.map(r=>`<span class="badge warn">🎂 ${esc(r.store)}</span>`).join('')}</div></div></div>`
    : (next?`<div class="bd-hero"><div class="bd-days"><b>${next.bd.du}</b><span>days</span></div><div><div class="bd-cap">Next birthday</div><div class="bd-name">${esc(next.name)}</div>
        <div class="bd-tags"><span class="badge warn">🎂 ${esc(next.bd.label)}</span><span class="badge mute">${esc(next.dept||'')}${isSuper()?' · '+esc(next.store):''}</span><span class="badge ${next.status==='Given'?'ok':'info'}">🎁 ${esc(next.gift||'Gift not planned yet')}</span></div></div></div>`:'');
  // month-by-month calendar for the whole year (current month first)
  const months=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  const byMonth=Array.from({length:12},(_,i)=>list.filter(r=>r.bd.month===i+1).sort((a,b)=>a.bd.day-b.bd.day));
  const monthCards=Array.from({length:12},(_,k)=>{ const mi=(m-1+k)%12; const rows=byMonth[mi];
    return `<div class="card bd-month ${mi===m-1?'bd-now':''}"><div class="card-head"><h3>${mi===m-1?'📍 ':''}${months[mi]}</h3><span class="ch-sub">${rows.length||'—'}</span></div>
      ${rows.length?`<div class="card-pad" style="padding-top:6px">${rows.map(r=>`<div class="bd-row"><span class="bd-d">${r.bd.day}</span><div class="bd-who"><b>${esc(r.name)}</b><small>${esc(r.dept||r.role||'')}${isSuper()?' · '+esc(r.store):''}</small></div>${r.bd.du<=30?`<span class="badge ${r.bd.du===0?'ok':r.bd.du<=7?'bad':'warn'}">${r.bd.du===0?'today 🎉':r.bd.du+'d'}</span>`:''}</div>`).join('')}</div>`:''}
    </div>`; }).join('');
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#fef4e0">🎂</div><div><h2>Birthdays</h2><p>Automatic from each staff member's date of birth — plan the gift, never miss the day.</p></div><div class="ph-actions">${expMenu('bdExport')}</div></div>
    ${hero}
    <div class="kpi-grid">
      <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">🎉</div></div><div class="k-val">${todayList.length}</div><div class="k-lbl">Today</div></div>
      <div class="kpi tone-bad"><div class="k-top"><div class="k-ic">📅</div></div><div class="k-val">${next7.length}</div><div class="k-lbl">Next 7 days</div></div>
      <div class="kpi tone-warn"><div class="k-top"><div class="k-ic">🗓️</div></div><div class="k-val">${thisMonth.length}</div><div class="k-lbl">This month</div></div>
      <div class="kpi tone-info"><div class="k-top"><div class="k-ic">🎂</div></div><div class="k-val">${list.length}</div><div class="k-lbl">Birthdays tracked</div></div></div>
    ${missing?`<div class="rail-tip" style="margin-bottom:14px">ℹ️ <b>${missing}</b> staff member${missing>1?'s have':' has'} no date of birth yet — add it in <a href="#/staff" style="font-weight:800">Staff Members</a> and they appear here automatically.</div>`:''}
    <div class="vio-grid">
      <div><div class="section-title" style="margin-top:0">Coming up (30 days)</div>
        <div class="card"><div class="table-wrap"><table class="grid"><thead><tr><th>Staff</th><th>Birthday</th><th>In</th><th>Gift</th><th>Status</th></tr></thead><tbody>
        ${next30.length?next30.map(r=>`<tr style="cursor:pointer" onclick="bdPick('${ckJS(r.name)}')"><td><b>${esc(r.name)}</b><div class="cell-sub">${esc(r.dept||r.role||'')}${isSuper()?' · '+esc(r.store):''}</div></td><td>${esc(r.bd.label)}</td><td><span class="badge ${r.bd.du===0?'ok':r.bd.du<=7?'bad':'warn'}">${r.bd.du===0?'🎉 today':r.bd.du+' days'}</span></td><td>${esc(r.gift||'—')}</td><td>${r.status?badge(r.status):'<span class="badge mute">No plan</span>'}</td></tr>`).join(''):`<tr><td colspan="5" style="text-align:center;padding:24px;color:var(--muted)">No birthdays in the next 30 days.</td></tr>`}
        </tbody></table></div></div>
        <div class="section-title">Year calendar</div>
        <div class="bd-months">${monthCards}</div></div>
      <div class="card" style="align-self:start"><div class="card-head"><h3>🎁 Plan a gift</h3></div><div class="card-pad">
        <div class="ai-asst-note" style="margin-bottom:10px">Birthday dates come from the staff profile automatically — here you only plan the gift.</div>
        <div class="grid2">
        <div class="field full"><label>Staff</label>${staffPick('bd-staff','','','Search staff…')}</div>
        <div class="field"><label>Gift status</label><select id="bd-status"><option>Planned</option><option>Given</option></select></div>
        <div class="field full"><label>Favourite gift</label><input id="bd-gift" placeholder="e.g. Coffee hamper"></div>
      </div><button class="btn primary block" style="margin-top:12px" onclick="bdSubmit()">🎁 Save gift plan</button></div></div>
    </div>`;
}
function bdPick(name){ const el=document.getElementById('bd-staff'); if(el){ el.value=name; el.dispatchEvent(new Event('input')); }
  const p=DB.staff.find(x=>x.name===name)||{};
  const g=bdGiftRec({name,store:p.store,id:p.id});
  if(g){ const gi=document.getElementById('bd-gift'); if(gi) gi.value=g.favoriteGift||''; const st=document.getElementById('bd-status'); if(st) st.value=g.status||'Planned'; }
  window.scrollTo({top:0,behavior:'smooth'});
}
window.bdPick=bdPick;
function bdSubmit(){ const staff=$('#bd-staff').value.trim(); if(!staff||staff.startsWith('—')){toast('Pick a staff member');return;}
  const person=DB.staff.find(x=>x.name===staff);
  if(!person){ toast('Staff member not found'); return; }
  if(!person.dob){ toast('This person has no date of birth — add it in Staff Members first'); return; }
  const recStore=storeForWrite(person.store||State.branch);
  const ex=DB.modules.birthday.records.find(r=>(r.staffId&&String(r.staffId)===String(person.id))||(r.staffName===staff&&r.store===recStore));
  const rec={id:ex?ex.id:makeRecordId('BDY',recStore),staffId:person.id,staffName:staff,store:recStore,birthday:person.dob,favoriteGift:$('#bd-gift').value,status:$('#bd-status').value,created:todayISO()};
  if(ex){ const before=JSON.parse(JSON.stringify(ex)); Object.assign(ex,rec); auditLog('update','birthday',ex.id,ex.store,before,ex); }
  else { auditLog('create','birthday',rec.id,rec.store,null,rec); DB.modules.birthday.records.unshift(rec); }
  if(window.persist) window.persist();
  toast('🎁 Gift plan saved'); renderBirthday();
}

/* ============================================================ PERFORMANCE & SCORING (quarterly)
   Khoi's rules (2026-07-19): every staff member starts each 3-MONTH PERIOD on 100 points and
   the score is FULLY AUTOMATIC from records inside the current period — no manual override.
     −5   Clock-in late (from the Deputy attendance monitor)
     −5/−10/−20/−30  Violation recorded against the staff (Minor/Moderate/Major/Critical; else −8)
     −10  Customer complaint naming the staff
     +3   Reporting an issue / maintenance / incident / complaint (responsibility is rewarded)
     +3   Reporting a violation (the reporter, not the offender)
     +10  Employee of the Month · +5 other awards
   Late clock-out is tracked but NEVER scores (it is not a violation). REMOVED violations never
   score. Floor 0. Period epoch 2026-07-19; scores reset every 3 months on the period boundary. */
const PERF_BASE=100, PERF_EPOCH='2026-07-19';
function perfPeriod(){
  const fmt=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
  let s=new Date(PERF_EPOCH+'T00:00:00'); const t=new Date(todayISO()+'T00:00:00');
  for(;;){ const n=new Date(s.getTime()); n.setMonth(n.getMonth()+3);
    if(n>t) return {start:fmt(s),next:fmt(n),daysLeft:Math.max(0,Math.round((n-t)/86400000))};
    s=n; }
}
function perfEvents(name){
  const P=perfPeriod();
  const inP=r=>{ const d=String(r.created||r.date||'').slice(0,10); return !!d && d>=P.start; };
  const ev=[];
  (DB.modules.violation.records||[]).forEach(r=>{
    if(!inP(r)) return;
    if(r.staffName===name && !vioIsInfo(r) && !vioIsRemoved(r)){
      if(vioTypeOf(r)==='clockin') ev.push({icon:'🕐',what:'Clock-in late (Deputy)',pts:-5,ref:r.id,date:r.created,detail:r.description||''});
      else { const pts={Minor:-5,Moderate:-10,Major:-20,Critical:-30}[r.severity]||-8;
        ev.push({icon:'⚠️',what:'Violation — '+(r.category||'')+' ('+(r.severity||'')+')',pts,ref:r.id,date:r.created,detail:r.description||''}); }
    }
    if(r.reportedBy===name && r.staffName!==name && !r.auto && !vioIsInfo(r))
      ev.push({icon:'🚨',what:'Reported a violation',pts:3,ref:r.id,date:r.created,detail:'Against '+(r.staffName||'')});
  });
  (DB.modules.complaint.records||[]).forEach(r=>{
    if(inP(r) && r.staffComplained===name)
      ev.push({icon:'😞',what:'Customer complaint (named)',pts:-10,ref:r.id,date:r.created,detail:r.shortDescription||''});
  });
  ['issue','maintenance','incident','complaint'].forEach(id=>{
    const m=DB.modules[id]; (m.records||[]).forEach(r=>{
      if(inP(r) && r.reportedBy===name)
        ev.push({icon:'📣',what:'Reported — '+(m.short||id),pts:3,ref:r.id,date:r.created,detail:r.title||r.equipment||r.summary||r.shortDescription||r.category||''});
    });
  });
  (DB.modules.reward.records||[]).forEach(r=>{
    if(inP(r) && r.staffName===name){ const eotm=r.awardType==='Employee of the Month';
      ev.push({icon:'🏆',what:eotm?'Employee of the Month':'Award — '+(r.awardType||'recognition'),pts:eotm?10:5,ref:r.id,date:r.created,detail:''}); }
  });
  ev.sort((a,b)=>String(b.date||'').localeCompare(String(a.date||'')));
  return {ev,P};
}
function perfScore(name){
  const {ev,P}=perfEvents(name);
  const plus=ev.filter(e=>e.pts>0).reduce((s,e)=>s+e.pts,0), minus=ev.filter(e=>e.pts<0).reduce((s,e)=>s+e.pts,0);
  const total=Math.max(0,Math.round(PERF_BASE+plus+minus));
  const band=total>=110?{label:'Outstanding',tone:'ok'}:total>=100?{label:'Strong',tone:'ok'}:total>=85?{label:'Good',tone:'info'}:total>=70?{label:'Needs improvement',tone:'warn'}:{label:'At risk',tone:'bad'};
  const raise=total>=110?'Recommend raise · +5–8%':total>=100?'Eligible for review · +3–5%':total>=85?'Maintain — on track':total>=70?'Coaching plan — hold raise':'Performance management';
  const lates=ev.filter(e=>e.what.startsWith('Clock-in late')).length, reports=ev.filter(e=>e.pts===3).length;
  return {name,ev,P,plus,minus,total,band,raise,lates,reports};
}
function perfBands(){ return [['Outstanding','≥110','#0a8a5f'],['Strong','100–109','#0e9f6e'],['Good','85–99','#1565c0'],['Needs improvement','70–84','#f59e0b'],['At risk','<70','#ef4444']]; }
function perfColor(t){ return t>=110?'#0a8a5f':t>=100?'#0e9f6e':t>=85?'#1565c0':t>=70?'#f59e0b':'#ef4444'; }
function perfStaff(){
  let st=DB.staff.filter(x=>!x.archived && (isSuper()?true:x.store===State.branch));
  const sf=isSuper()&&State.perf&&State.perf.store; if(sf&&sf!=='ALL') st=st.filter(x=>x.store===sf);
  const q=((State.perf&&State.perf.q)||'').trim().toLowerCase(); if(q) st=st.filter(x=>String(x.name||'').toLowerCase().includes(q));
  return st;
}
function perfPick(v){ State.perf=State.perf||{}; State.perf.sel=v; renderPerformance(); }
function perfView(v){ State.perf=State.perf||{}; State.perf.view=v; State.perf.sel=''; renderPerformance(); }
function perfSetStore(v){ State.perf=State.perf||{}; State.perf.store=v; renderPerformance(); }
function perfSearch(v){ State.perf=State.perf||{}; State.perf.q=v; const t=document.getElementById('perf-zone'); if(t){ t.outerHTML=perfZone(); } }
function perfExportLeaders(fmt){
  const scored=perfStaff().map(s=>({s,p:perfScore(s.name)})).sort((a,b)=>b.p.total-a.p.total);
  scored.forEach((r,i)=>r._rank=i+1);
  const cols=[{label:'Rank',get:r=>r._rank},{label:'Staff',get:r=>r.s.name},{label:'Role',get:r=>r.s.role},{label:'Store',get:r=>r.s.store},{label:'Score',get:r=>r.p.total},{label:'Band',get:r=>r.p.band.label},{label:'Late (clock-in)',get:r=>r.p.lates},{label:'Reports filed',get:r=>r.p.reports},{label:'Recommendation',get:r=>r.p.raise}];
  expRecords('Staff Performance — period from '+perfPeriod().start,cols,scored,fmt);
}
function perfExportOne(fmt){
  const name=State.perf&&State.perf.sel; if(!name) return; const p=perfScore(name);
  const cols=[{label:'Date',get:r=>String(r.date||'').slice(0,16)},{label:'Event',get:r=>r.what},{label:'Ref',get:r=>r.ref},{label:'Points',get:r=>(r.pts>0?'+':'')+r.pts},{label:'Detail',get:r=>r.detail}];
  const rows=p.ev.slice(); rows.push({date:'',what:'STARTING BASE',ref:'',pts:PERF_BASE,detail:'Period '+p.P.start+' → '+p.P.next},{date:'',what:'CURRENT SCORE',ref:'',pts:p.total,detail:p.band.label+' · '+p.raise});
  expRecords('Performance — '+name+' (period '+p.P.start+')',cols,rows,fmt);
}
function perfRulesCard(){
  const P=perfPeriod();
  const row=(ic,lbl,pts,note)=>`<tr><td style="font-size:16px">${ic}</td><td><b>${esc(lbl)}</b><br><small style="color:var(--muted)">${esc(note||'')}</small></td><td style="text-align:right"><b style="color:${pts>0?'#0a8a5f':'#c62828'};font-size:15px">${pts>0?'+':''}${pts}</b></td></tr>`;
  return `<div class="card" style="border-top:4px solid #7c3aed"><div class="card-head"><h3>📜 Scoring rules</h3><span class="ch-sub">fully automatic — computed from records, no manual edits</span></div>
    <div class="card-pad">
      <div style="background:#f3e8fb;border-radius:10px;padding:12px 14px;margin-bottom:12px">
        🎯 Everyone starts each period on <b>${PERF_BASE} points</b>. Scores <b>reset every 3 months</b> — current period <b>${esc(P.start)} → ${esc(P.next)}</b> (resets in <b>${P.daysLeft} days</b>). Score floor is 0.
      </div>
      <div class="table-wrap"><table class="grid"><thead><tr><th></th><th>Event</th><th style="text-align:right">Points</th></tr></thead><tbody>
        ${row('🕐','Clock-in late',-5,'Automatic from Deputy attendance — every late clock-in')}
        ${row('⚠️','Violation — Minor',-5,'Recorded against the staff member')}
        ${row('⚠️','Violation — Moderate',-10,'')}
        ${row('⚠️','Violation — Major',-20,'')}
        ${row('⚠️','Violation — Critical',-30,'')}
        ${row('😞','Customer complaint naming the staff',-10,'')}
        ${row('📣','Reporting an issue / maintenance / incident / complaint',3,'Responsibility is rewarded — the reporter earns points')}
        ${row('🚨','Reporting a violation',3,'The reporter earns points (not for reporting yourself)')}
        ${row('🏆','Employee of the Month',10,'Other awards +5')}
      </tbody></table></div>
      <div style="margin-top:12px;font-size:12.5px;color:var(--muted)">
        ℹ️ <b>Late clock-out</b> is tracked but never scores (it is not a violation). <b>Removed</b> violations never score. Automatic attendance records earn no reporter points.
      </div>
    </div></div>`;
}
function perfZone(){
  const view=(State.perf&&State.perf.view)||'scores';
  const staff=perfStaff();
  const scored=staff.map(s=>({s,p:perfScore(s.name)})).sort((a,b)=>b.p.total-a.p.total || String(a.s.name).localeCompare(String(b.s.name)));
  if(view==='rules') return `<div id="perf-zone">${perfRulesCard()}</div>`;
  if(view==='board'){
    const avg=scored.length?Math.round(scored.reduce((a,r)=>a+r.p.total,0)/scored.length):0;
    const atRisk=scored.filter(r=>r.p.total<70).length, top=scored.length?scored[0]:null;
    return `<div id="perf-zone">
      <div class="kpi-grid">
        <div class="kpi tone-info"><div class="k-top"><div class="k-ic">👥</div></div><div class="k-val">${scored.length}</div><div class="k-lbl">Staff scored</div></div>
        <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">📈</div></div><div class="k-val">${avg}</div><div class="k-lbl">Average score</div></div>
        <div class="kpi tone-ok"><div class="k-top"><div class="k-ic">🥇</div></div><div class="k-val" style="font-size:18px">${top?esc(top.s.name):'—'}</div><div class="k-lbl">Top — ${top?top.p.total:''} pts</div></div>
        <div class="kpi tone-bad"><div class="k-top"><div class="k-ic">🚨</div></div><div class="k-val">${atRisk}</div><div class="k-lbl">At risk (&lt;70)</div></div></div>
      <div class="perf-legend">${perfBands().map(b=>`<span class="perf-leg"><i style="background:${b[2]}"></i>${b[0]} <small>${b[1]}</small></span>`).join('')}</div>
      <div class="card"><div class="card-head"><h3>Leaderboard</h3><span class="ch-sub">Click a row for the full point history</span></div>
      <div class="table-wrap"><table class="grid" id="perf-table"><thead><tr><th>#</th><th>Staff</th><th>Role</th><th>Store</th><th>Score</th><th>Band</th><th>🕐 Late</th><th>📣 Reports</th><th>Recommendation</th></tr></thead><tbody>
      ${scored.map((r,i)=>`<tr onclick="perfPick('${ckJS(r.s.name)}')"><td class="num"><b>${i+1}</b></td><td><b>${esc(r.s.name)}</b></td><td>${esc(r.s.role||'')}</td><td>${esc(r.s.store||'')}</td><td><span class="perf-pill" style="--pc:${perfColor(r.p.total)}">${r.p.total}</span></td><td><span class="badge ${r.p.band.tone}">${esc(r.p.band.label)}</span></td><td class="num">${r.p.lates||''}</td><td class="num">${r.p.reports||''}</td><td>${esc(r.p.raise)}</td></tr>`).join('')||'<tr><td colspan="9"><div class="empty">No staff to score.</div></td></tr>'}
      </tbody></table></div></div></div>`;
  }
  // 'scores' — Khoi's clean view: ONLY each staff member's current score
  return `<div id="perf-zone">
    <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px">
    ${scored.map(r=>`<button onclick="perfPick('${ckJS(r.s.name)}')" style="cursor:pointer;text-align:center;background:var(--card,#fff);border:1.5px solid var(--line);border-top:5px solid ${perfColor(r.p.total)};border-radius:14px;padding:16px 10px;box-shadow:var(--shadow)">
      <div style="font-size:34px;font-weight:900;color:${perfColor(r.p.total)};font-variant-numeric:tabular-nums">${r.p.total}</div>
      <div style="font-weight:800;font-size:13px;margin-top:4px">${esc(r.s.name)}</div>
      <div style="font-size:11px;color:var(--muted)">${esc(r.s.store||'')}</div>
    </button>`).join('')||'<div class="empty">No staff found.</div>'}
    </div></div>`;
}
function renderPerformance(){
  setAccent('#7c3aed'); setCrumb('📊','Performance & Scoring','Quarterly staff score — starts at 100');
  if(!State.perf) State.perf={view:'scores',sel:'',q:'',store:'ALL'};
  const staffAll=DB.staff.filter(x=>!x.archived && (isSuper()?true:x.store===State.branch));
  const sel=State.perf.sel && staffAll.find(x=>x.name===State.perf.sel) ? State.perf.sel : '';
  if(sel) return perfDetail(sel);
  const P=perfPeriod(), view=State.perf.view||'scores';
  const seg=(k,lb)=>`<button class="seg-btn ${view===k?'active':''}" onclick="perfView('${k}')">${lb}</button>`;
  const storeSel=isSuper()?`<select class="login-input" style="width:auto" onchange="perfSetStore(this.value)"><option value="ALL" ${(State.perf.store||'ALL')==='ALL'?'selected':''}>🏬 All stores</option>${DB.stores.map(s=>`<option ${State.perf.store===s?'selected':''}>${esc(s)}</option>`).join('')}</select>`:'';
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#f3e8fb">📊</div><div><h2>Performance &amp; Scoring</h2>
      <p>Every staff member starts the period on <b>${PERF_BASE}</b>. Fully automatic from Deputy lateness, violations, complaints, reports &amp; awards.</p></div>
      <div class="ph-actions">${expMenu('perfExportLeaders')}</div></div>
    <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px">
      <div class="seg seg-light">${seg('scores','🎯 Current scores')}${seg('board','🏆 Leaderboard')}${seg('rules','📜 Rules')}</div>
      ${storeSel}
      <input class="login-input" style="width:auto;min-width:170px" placeholder="🔎 Search staff…" value="${esc(State.perf.q||'')}" oninput="perfSearch(this.value)">
      <span class="badge info" style="margin-left:auto">📅 Period ${esc(P.start)} → ${esc(P.next)} · resets in ${P.daysLeft}d</span>
    </div>
    ${perfZone()}`;
}
function perfDetail(name){
  const p=perfScore(name), s=DB.staff.find(x=>x.name===name)||{};
  const feed=p.ev.map(e=>`<div class="feed-row"><div class="feed-ic" style="background:${e.pts>0?'#e7f6ee':'#fdecea'}">${e.icon}</div>
      <div class="feed-main"><div class="fm-t">${esc(e.what)} <small style="color:var(--muted)">${esc(e.ref||'')}</small></div><div class="fm-s">${esc(e.detail||'')}</div></div>
      <div style="display:flex;flex-direction:column;align-items:flex-end;gap:2px"><b style="color:${e.pts>0?'#0a8a5f':'#c62828'}">${e.pts>0?'+':''}${e.pts}</b><span class="feed-time">${esc(String(e.date||'').slice(0,10))}</span></div></div>`).join('')
    ||'<div class="empty">No point events this period — full 100 baseline. 🟢</div>';
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic" style="background:#f3e8fb">📊</div><div><h2>${esc(name)}</h2><p>${esc(s.role||'')}${s.store?' · '+esc(s.store):''} — period ${esc(p.P.start)} → ${esc(p.P.next)}</p></div>
      <div class="ph-actions"><button class="btn sm" onclick="perfPick('')"><i class="fas fa-arrow-left"></i>&nbsp; Back</button> ${expMenu('perfExportOne')}</div></div>
    <div class="perf-top">
      <div class="card perf-scorecard" style="--pc:${perfColor(p.total)}">
        <div class="perf-score">${p.total}</div><div class="perf-of">base ${PERF_BASE}</div>
        <div class="badge ${p.band.tone}" style="font-size:13px;padding:5px 14px">${esc(p.band.label)}</div>
        <div class="perf-raise">💡 ${esc(p.raise)}</div>
      </div>
      <div class="card perf-breakdown"><div class="card-head"><h3>This period</h3><span class="ch-sub">${p.ev.length} point event${p.ev.length===1?'':'s'}</span></div>
        <div class="card-pad">
          <div style="display:flex;gap:18px;flex-wrap:wrap">
            <div><div style="font-size:24px;font-weight:900;color:#0a8a5f">+${p.plus}</div><div style="font-size:11.5px;color:var(--muted)">earned</div></div>
            <div><div style="font-size:24px;font-weight:900;color:#c62828">${p.minus}</div><div style="font-size:11.5px;color:var(--muted)">deducted</div></div>
            <div><div style="font-size:24px;font-weight:900">🕐 ${p.lates}</div><div style="font-size:11.5px;color:var(--muted)">clock-in late</div></div>
            <div><div style="font-size:24px;font-weight:900">📣 ${p.reports}</div><div style="font-size:11.5px;color:var(--muted)">reports filed</div></div>
          </div></div></div>
    </div>
    <div class="card"><div class="card-head"><h3>Point history — this period</h3><span class="ch-sub">every +/− with its record reference</span></div><div class="feed">${feed}</div></div>
    ${perfRulesCard()}`;
}

/* ============================================================ STAFF STRUCTURE (restaurant-style) */
function renderStructure(){
  setAccent('#0e9f6e'); setCrumb('🏢','Staff Structure','Organisation chart');
  if(!State.struct) State.struct={edit:false};
  if(isAdmin() && State.struct.edit) return structEditor();
  const deptCard=d=>`<div class="ssd" style="--c:${d.color}">
    <div class="ssd-card">
      <div class="ssd-title">${esc(d.dept)}</div>
      <div class="ssd-tier lead"><span>Level 1</span><b>${esc((d.head||'').split('—')[0].trim())}</b><small>${esc(((d.head||'').split('—')[1]||'DEPARTMENT LEAD').trim())}</small></div>
      <div class="ssd-tier"><span>Level 2</span><b>Department staff</b><div class="ssd-members">${(d.members||[]).map(m=>`<div class="ssd-member">${esc(m)}</div>`).join('')||'<div class="ssd-empty">No level 2 staff yet</div>'}</div></div>
      <div class="ssd-tier new"><span>Level 3</span><b>New staff / trainees</b><div class="ssd-members">${(d.newStaff||[]).map(m=>`<div class="ssd-member">${esc(m)}</div>`).join('')||'<div class="ssd-empty">No new staff yet</div>'}</div></div>
    </div>
  </div>`;
  $('#content').innerHTML=`
    <div class="page-head"><div class="ph-ic">🏢</div><div><h2>Staff Structure</h2><p>How MCQ Supermarket teams report and connect.</p></div>
      ${isAdmin()?`<div class="ph-actions"><button class="btn primary" onclick="structEditToggle()">✎ Live editor</button></div>`:''}</div>
    <div class="ss-wrap">
      <div class="ss-grid">${(DB.structure||[]).map(deptCard).join('')}</div>
    </div>`;
}
function structEditToggle(){ State.struct=State.struct||{}; State.struct.edit=!State.struct.edit; renderStructure(); }
function structPersist(){ if(window.persist) window.persist(); }
function structSet(i,f,v){ if(DB.structure[i]){ DB.structure[i][f]=v; structPersist(); } }
function structSetMembers(i,txt){ if(DB.structure[i]){ DB.structure[i].members=txt.split('\n').map(s=>s.trim()).filter(Boolean); structPersist(); } }
function structSetNewStaff(i,txt){ if(DB.structure[i]){ DB.structure[i].newStaff=txt.split('\n').map(s=>s.trim()).filter(Boolean); structPersist(); } }
function structAddDept(){ DB.structure.push({dept:'NEW DEPARTMENT',color:'#0e9f6e',head:'Name — Department Lead',members:[],newStaff:[]}); structPersist(); renderStructure(); }
function structDelDept(i){ if(!confirm('Delete this department branch?')) return; DB.structure.splice(i,1); structPersist(); renderStructure(); }
function structEditor(){
  setCrumb('🏢','Staff Structure','Live editor');
  const card=(d,i)=>`<div class="card struct-edit-card" style="border-top:4px solid ${d.color||'#0e9f6e'}"><div class="card-pad">
    <div class="grid2">
      <div class="field"><label>${i===0?'Top / Head Office':'Department / branch'}</label><input value="${esc(d.dept)}" oninput="structSet(${i},'dept',this.value)"></div>
      <div class="field"><label>Level 1 · Department lead <small style="color:var(--muted)">(Name — Role)</small></label><input value="${esc(d.head||'')}" oninput="structSet(${i},'head',this.value)"></div>
      <div class="field"><label>Colour</label><input type="color" value="${d.color||'#0e9f6e'}" oninput="structSet(${i},'color',this.value)"></div>
    </div>
    <div class="grid2" style="margin-top:12px">
      <div class="field"><label>Level 2 · Staff under lead <small style="color:var(--muted)">(one per line)</small></label><textarea rows="5" oninput="structSetMembers(${i},this.value)">${esc((d.members||[]).join('\n'))}</textarea>
        <input class="login-input" style="margin-top:6px" list="struct-staff-dl" placeholder="＋ Pick a staff member to add…" onchange="structAddMember(${i},'members',this.value);this.value='';"></div>
      <div class="field"><label>Level 3 · New staff / trainees <small style="color:var(--muted)">(one per line)</small></label><textarea rows="5" oninput="structSetNewStaff(${i},this.value)">${esc((d.newStaff||[]).join('\n'))}</textarea>
        <input class="login-input" style="margin-top:6px" list="struct-staff-dl" placeholder="＋ Pick a staff member to add…" onchange="structAddMember(${i},'newStaff',this.value);this.value='';"></div>
    </div>
    ${i>0?`<button class="btn sm" style="margin-top:10px;color:var(--bad);border-color:#f3c9c9" onclick="structDelDept(${i})"><i class="fas fa-trash"></i>&nbsp; Delete branch</button>`:''}
  </div></div>`;
  // one shared datalist of real staff (name + role/store) for the "pick a staff member" inputs
  const staffOpts=(DB.staff||[]).filter(s=>s.active!==0 && (isSuper()||s.store===State.branch))
    .map(s=>`<option value="${esc(s.name)}" label="${esc((s.role||'Staff')+(isSuper()&&s.store?' · '+s.store:''))}"></option>`).join('');
  $('#content').innerHTML=`<datalist id="struct-staff-dl">${staffOpts}</datalist>
    <div class="page-head"><div class="ph-ic">🏢</div><div><h2>Staff Structure · Live editor</h2><p>Edit departments, leads &amp; members — pick real staff from the dropdown or type. Changes apply instantly.</p></div>
      <div class="ph-actions"><button class="btn" onclick="structAddDept()">＋ Add department</button><button class="btn primary" onclick="structEditToggle()">✓ Done</button></div></div>
    ${card(DB.structure[0],0)}
    <div class="section-title">Departments / branches</div>
    <div class="struct-edit-grid">${DB.structure.slice(1).map((d,k)=>card(d,k+1)).join('')}</div>`;
}
function structAddMember(i,tier,name){ name=(name||'').trim(); if(!name||!DB.structure[i]) return;
  const arr=DB.structure[i][tier]=DB.structure[i][tier]||[]; if(!arr.includes(name)) arr.push(name);
  structPersist(); renderStructure(); }
window.structAddMember=structAddMember;
try{ if(window.State&&State.account&&['admin','super','staff'].includes(State.account.role)) vioHiddenLoad(); }catch(e){}
