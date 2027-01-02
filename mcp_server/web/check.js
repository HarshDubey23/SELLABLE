(() => {
  const get=id=>document.getElementById(id);
  const store=get('checkStore'), country=get('checkCountry'), notice=get('checkNotice'),
    button=get('runCheck'), cancel=get('cancelCheck');
  const names=new Intl.DisplayNames(['en'],{type:'region'});
  const codes=['US','GB','CA','AU','IN','DE','FR','ES','IT','NL','SE','DK','IE','PL','JP','SG','AE','BR','MX','NZ'];
  // The server fills this with every country the check accepts. The common ones stay first.
  const rest='{{COUNTRIES}}'.split(' ').filter(c=>!codes.includes(c))
    .sort((a,b)=>names.of(a).localeCompare(names.of(b),'en'));
  codes.push(...rest);
  country.replaceChildren(...codes.map(c=>new Option(names.of(c),c)));
  const asked=new URLSearchParams(location.search);
  store.value=asked.get('store')||'';
  const requested=asked.get('country');
  if(requested && /^[a-z]{2}$/i.test(requested)){
    const code=requested.toUpperCase();
    if(!codes.includes(code))country.add(new Option(names.of(code)||code,code));
    country.value=code;
  }
  const words={ok:'Works',fail:'Problem',skip:'Not tested'};
  const timeoutNotice='No answer in time. The store may be slow or blocking us. Try again in a few minutes.';
  function row(check){
    const li=document.createElement('li'), state=document.createElement('b'), text=document.createElement('span');
    li.className='is-'+check.status;
    state.textContent=words[check.status];
    text.textContent=`${check.name}: ${check.detail}`;
    li.append(state,text);
    return li;
  }
  let run=0, active=null;
  cancel.onclick=()=>{
    if(!active)return;
    run++;
    active.abort();
    active=null;
    button.disabled=false;
    cancel.hidden=true;
    notice.textContent='Check cancelled. You can try again now.';
    store.focus();
  };
  get('checkForm').onsubmit=async e=>{
    e.preventDefault();
    if(button.disabled)return;
    const id=++run, controller=new AbortController();
    active=controller;
    cancel.hidden=false;
    cancel.focus();
    button.disabled=true;
    get('checkReport').hidden=true;
    get('downloadCheck').hidden=true;
    get('downloadCheck').onclick=null;
    notice.textContent='Shopping '+store.value.trim()+' like an agent. This takes about 10 seconds.';
    let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;controller.abort()},70000);
    try{
      let r;

      try{
       r=await fetch('/check',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'omit',
        body:JSON.stringify({store:store.value.trim(),country:country.value}),signal:controller.signal});
       } catch(error){
        if(id!==run)return;
        notice.textContent = timedOut
        ?timeoutNotice
        :'Could not reach SELLABLE. Please check your internet connection.';
        return;
       }
       if(id!==run)return;
       let data;
       try{

         data=await r.json();
       } catch {
        if(id!==run)return;
        notice.textContent = timedOut
        ?timeoutNotice
        :"Something went wrong on SELLABLE's side. Please try again later.";
        return;
       }
       if(id!==run)return;
      if(!r.ok){notice.textContent='Could not check this store: '+data.error;return}
      const failed = data.checks.filter(c => c.status === 'fail').length;
      const skipped = data.checks.filter(c => c.status === 'skip').length;
      const done = data.checks.length - skipped;

      notice.textContent = '';

      const result = !done
        ? 'no checks were run'
        : failed
          ? `${failed} problem${failed > 1 ? 's' : ''} an agent would hit before checkout`
          : 'no problems found up to the cart';

      get('checkVerdict').textContent =
        `${data.store}: ${result} (${done} completed, ${skipped} skipped)`;
      
      get('checkList').replaceChildren(...data.checks.map(row));
      get('copyCheck').textContent='Copy link to this check';
      get('copyCheck').onclick=async()=>{
        const link=location.origin+'/?'+new URLSearchParams({store:data.store,country:data.country})+'#check';
        try{await navigator.clipboard.writeText(link);get('copyCheck').textContent='Link copied'}
        catch{get('copyCheck').textContent=link}
      };
      if(done){
        get('downloadCheck').onclick=()=>{
          const report={store:data.store,country:data.country,
            checks:data.checks.map(({name,status,detail})=>({name,status,detail}))};
          const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));
          const link=document.createElement('a');
          link.href=url;
          link.download=`sellable-check-${data.store}-${data.country}.json`;
          link.click();
          setTimeout(()=>URL.revokeObjectURL(url),0);
        };
        get('downloadCheck').hidden=false;
      }
      get('checkReport').hidden=false;
      get('checkVerdict').focus();
    }finally{
      clearTimeout(timer);
      if(id===run){
        active=null;
        button.disabled=false;
        const hadFocus=document.activeElement===cancel;
        cancel.hidden=true;
        if(hadFocus)button.focus();
      }
    }
  };
})();
