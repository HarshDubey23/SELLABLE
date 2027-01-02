(() => {
  const sandbox = {{SANDBOX}};
  function route() {
    const target = document.getElementById(location.hash.slice(1));
    const batch=location.hash==='#batch';
    const requested = batch ? $('#cart') : target?.closest('main > section');
    $('#cart').classList.toggle('many',batch);
    $('#batch').hidden=!batch;
    $('#cartTitle').textContent=batch?'Review orders':'Check your inventory';
    $('#inventoryNote').textContent=batch?'Open your catalog, set a per-order limit and import an order list. Everything stays in this tab.':'Preview a single basket against your inventory. Fix a failed check or export it as a test.';
    const privateOnly = !sandbox && ['check','shop','studio','proof','try'].includes(requested?.id);
    const pane = (privateOnly || !requested) ? $(sandbox ? '#check' : '#cart') : requested;
    const inventory = !batch && ['cart','merchant'].includes(pane.id);
    for (const section of all('main > section')) {
      section.hidden = section !== pane && !(inventory && ['cart','merchant'].includes(section.id));
    }
    for (const link of all('nav a')) {
      if (link.hash === (batch?'#batch':'#'+pane.id)) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    window.scrollTo({top:0,behavior:'instant'});
    if (!batch && !privateOnly && target && target !== pane && target.closest('main')) target.scrollIntoView({behavior:'instant'});
    if (pane.id === 'merchant') pane.scrollIntoView({behavior:'instant'});
  }
  window.addEventListener('hashchange',route);
  if (!sandbox) {
    for (const a of all('nav a[href="#check"],nav a[href="#shop"],nav a[href="#studio"],nav a[href="#try"]')) a.hidden=true;
  }
  route();
  if (!sandbox) return;
  const button = $('#runOrder'), notes = $('#conclusion'), stage = $('#stage');
  const rows = all('#steps li');
  let quantity=1, charger=false, headphones=false;
  const scenes = [
    ['audio','Headphones · ₹1,499','Test a blocked item'],
    ['books','Six books · ₹2,094','Test a budget limit'],
    ['parcels','One book · ₹349','Test a duplicate order'],
  ];
  let frame=0;
  function showFrame(delta) {
    frame=(frame+delta+scenes.length)%scenes.length;
    const [image,label,title]=scenes[frame];
    $('.display').dataset.scene=image;
    $('#figure').textContent='0'+(frame+1)+' / 03';
    $('#specimen').textContent=label;
    $('#scenario').textContent=title;
    if(!matchMedia('(prefers-reduced-motion: reduce)').matches){
      $('.runner').animate([{clipPath:'inset(0 100% 0 0)'},{clipPath:'inset(0)'}],{duration:410,easing:'ease-out'});
    }
  }
  $('#previous').onclick=()=>showFrame(-1);
  $('#nextScene').onclick=()=>showFrame(1);
  $('#photoTest').onclick=()=>{
    headphones=frame===0;
    quantity=frame===1?6:1;
    charger=false;
    reset();
    location.hash='test';
    button.click();
  };
  function step(index,title,note,status='') {
    const row=rows[index];
    row.className=status;
    row.querySelector('strong').textContent=title;
    row.querySelector('small').textContent=note;
  }
  function reset() {
    const total=quantity*(headphones?1499:charger?999:349);
    $('#copies').textContent=quantity;
    $('#cost').textContent='₹'+total.toLocaleString('en-IN');
    $('#usage').style.width=Math.min(100,total/20)+'%';
    $('#usage').classList.toggle('over',total>2000);
    $('#productName').textContent=headphones?'boAt Rockerz 450':charger?'65W GaN Fast Charger':'The Gruffalo';
    $('#productInfo').textContent=headphones?'Electronics · ₹1,499 each':charger?'Electronics · ₹999 each':'Picture book · ₹349 each';
    $('#cover').classList.toggle('audio',headphones);
    $('#cover').classList.toggle('charger',charger);

    $('#fewer').disabled=quantity===1;
    $('#more').disabled=quantity===10;
    $('#events').textContent='';
    $('#evidence').hidden=true;
    $('#evidence').open=false;
    const mode=charger||headphones?'scope':total>2000?'budget':'retry';
    for (const b of all('[data-plan]')) b.setAttribute('aria-pressed',String(b.dataset.plan===mode));
    step(0,'Check the basket','Books and stationery only, up to ₹2,000.');
    step(1,'Place one order','Only if the server approves this exact basket.');
    step(2,'Retry the same approval','Check the order count and audit trail.');
    stage.textContent='Not run';
    $('#saveResult').hidden=true;
    $('#copyScenario').textContent='Copy scenario link';
    $('#scenarioLink').textContent='';
    stage.className=notes.className='';
    notes.textContent='Run the test to see the server’s decisions.';
  }
  for (const b of all('[data-plan]')) b.onclick=()=>{
    headphones=false;
    charger=b.dataset.plan==='scope';
    quantity=b.dataset.plan==='budget'?6:1;
    reset();
  };
  $('#fewer').onclick=()=>{quantity--;reset()};
  $('#more').onclick=()=>{quantity++;reset()};
  const sku=()=>headphones?'XHDPH-001':charger?'CHG-001':'XKIDS-001';
  $('#copyScenario').onclick=async()=>{
    const demo=headphones?'headphones':charger?'charger':'book';
    const link=location.origin+location.pathname+'?'+new URLSearchParams({demo,qty:quantity})+'#test';
    try{await navigator.clipboard.writeText(link);$('#copyScenario').textContent='Link copied'}
    catch{$('#scenarioLink').textContent=link}
  };
  // A shared link only fills the controls. Running the test stays a manual step.
  function loadScenario() {
    const params=new URLSearchParams(location.search);
    const demo=params.get('demo'), qty=params.get('qty');
    if (!['book','charger','headphones'].includes(demo) || !/^([1-9]|10)$/.test(qty)) return;
    charger=demo==='charger';
    headphones=demo==='headphones';
    quantity=Number(qty);
  }
  $('#getExample').onclick=()=>{
    const link=document.createElement('a');
    link.download='agent.json';
    link.href='data:application/json;charset=utf-8,'+encodeURIComponent($('#exampleItems').textContent);
    link.click();
  };
  $('#getBuyer').onclick=()=>{
    const source={{BUYER_SOURCE}};
    const script=source.replace('items = [{"sku": "XKIDS-001", "qty": 1}]',
      'items = [{"sku": "' + sku() + '", "qty": ' + quantity + '}]');
    const link=document.createElement('a');
    link.download='buyer.py';
    link.href=URL.createObjectURL(new Blob([script],{type:'text/plain'}));
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    $('#instructions').hidden=false;
    $('#instructions').scrollIntoView({block:'nearest'});
  };
  button.onclick=async()=>{
    reset();
    const controls=all('.plan button, .display button');
    controls.forEach(b=>b.disabled=true);
    stage.textContent='Running';
    notes.textContent='Opening an isolated MCP session…';
    let session,seq=0,attempts=0,active=0;
    const headers={'Content-Type':'application/json'};
    async function request(method,params) {
      const response=await fetch('/mcp',{method:'POST',headers,
        body:JSON.stringify({jsonrpc:'2.0',id:++seq,method,params}),signal:AbortSignal.timeout(12000)});
      if (!response.ok) throw Error('MCP returned HTTP '+response.status);
      if (!session) {
        session=response.headers.get('Mcp-Session-Id');
        if (!session) throw Error('Missing sandbox session');
        headers['Mcp-Session-Id']=session;
      }
      const message=await response.json();
      if (message.error) throw Error(message.error.message);
      return message.result;
    }
    async function invoke(name,args={}) {
      if (name==='place_order') attempts++;
      const data=(await request('tools/call',{name,arguments:args})).structuredContent;
      if (!data || data.error) throw Error('Could not run '+name);
      $('#events').textContent+=name+'\n'+JSON.stringify(data,
        (key,value)=>key==='approval_id'?'[redacted]':value,2)+'\n\n';
      $('#evidence').hidden=false;
      return data;
    }
    try {
      await request('initialize',{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'checkout-studio',version:'1'}});
      const mission=(await invoke('list_missions')).missions[0];
      const mission_id=mission.mission_id;
      const result=await invoke('propose_purchase',{mission_id,items:[{sku:sku(),qty:quantity}],justification:'Reading supplies'});
      const accepted=result.decision==='APPROVE';
      if (accepted) {
        step(0,'Basket approved',result.total+' within '+mission.budget+'.','pass');
        active=1;
        const args={approval_id:result.approval_id};
        const order=await invoke('place_order',args);
        if (order.status!=='PAID') throw Error('Simulated order did not complete');
        step(1,'Order recorded',order.amount+' · simulated payment','pass');
        active=2;
        const retry=await invoke('place_order',args);
        if (retry.status!=='REFUSED') throw Error('Replay protection check failed');
        step(2,'Duplicate refused','The approval has already been used.','pass');
        active=3;
      } else {
        if (result.decision!=='REJECT') throw Error('Unexpected decision');
        const reasons={
          R1_BUDGET:result.total+' exceeds your '+mission.budget+' spending limit.',
          R2_FORBIDDEN:'Electronics are outside the signed shopping list.'
        };
        step(0,'Basket blocked',reasons[result.rule_id]||result.reason,'stop');
        step(1,'No order submitted','The agent received no approval.','skip');
        step(2,'Retry skipped','There is no approval to reuse.','skip');
        active=3;
      }
      const orders=(await invoke('list_orders',{mission_id})).orders;
      const audit=await invoke('verify_audit_log');
      if (orders.length!==Number(accepted)||!audit.ok) throw Error('Order count or audit mismatch');
      stage.textContent=accepted?'Verified':'Blocked';
      stage.className=accepted?'pass':'stop';
      notes.className='pass';
      notes.textContent=attempts+' attempts · '+orders.length+(orders.length===1?' order':' orders')+' · Audit verified';
      const report=JSON.stringify({simulated:true,sku:sku(),quantity,
        decision:result.decision,rule:result.rule_id||null,orders:orders.length,attempts,
        retry:accepted?'REFUSED':'SKIPPED',audit_verified:audit.ok},null,2);
      $('#saveResult').hidden=false;
      $('#saveResult').onclick=()=>{
        const a=document.createElement('a');
        a.href='data:application/json;charset=utf-8,'+encodeURIComponent(report);
        a.download='checkout-result.json';a.click();
      };
    } catch (error) {
      stage.textContent='Incomplete';
      notes.className='stop';
      const failed=[
        ['Basket check incomplete','No decision was received.'],
        ['Order outcome unknown','The order may or may not have been placed.'],
        ['Retry outcome unknown','The first order was recorded. The retry was not confirmed.']
      ];
      if (active<3) {
        step(active,...failed[active],'stop');
        const unrun=['Place one order','Retry the same approval'];
        for (let i=active+1;i<3;i++) step(i,unrun[i-1]+': not run','An earlier step stopped.','skip');
      }
      const stopped=['checking the basket','placing the order','retrying the approval','verifying orders and audit'][active];
      notes.textContent='Stopped while '+stopped+': '+error.message+'. Nothing was retried automatically.';
    } finally {
      if (session) fetch('/mcp',{method:'DELETE',headers}).catch(()=>{});
      controls.forEach(b=>b.disabled=false);
      $('#fewer').disabled=quantity===1;
      $('#more').disabled=quantity===10;
      if (matchMedia('(max-width:760px)').matches) $('.outcome').scrollIntoView({block:'center'});
    }
  };
  loadScenario();
  reset();
})();
