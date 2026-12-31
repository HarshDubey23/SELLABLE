// Keep merchant data separate from the public MCP demo. No network or persistence.
(() => {
  const sample = 'sku,name,category,price_paise,stock\nPAD-21,Grid notebook,office,27500,10\nINK-11,Blue ink,office,9000,1\nUSB-32,USB drive,electronics,45000,3\n';
  const currency = new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',minimumFractionDigits:0,maximumFractionDigits:2});
  const price = n => currency.format(n/100);
  const el = (tag, text, cls='') => {
    const node=document.createElement(tag);
    node.textContent=text;node.className=cls;return node;
  };
  let catalog, cart, fixture, generation=0;
  function records(text,maxCells=Infinity) {
    const rows=[];
    // Blank lines count, so the number matches the row a spreadsheet shows.
    let row=[], cell='', quoted=false, closed=false, line=1;
    const invalid = () => {throw Error('Check CSV quoting and columns at row '+line+'.')};
    for(let i=0;i<=text.length;i++){
      const c=text[i] ?? '\n';
      if(quoted){
        if(c!=='"')cell+=c;
        else if(text[i+1]==='"'){cell+='"';i++}
        else {quoted=false;closed=true}
      } else if(c===','||c==='\n'||c==='\r'){
        row.push(cell.trim());cell='';closed=false;
        if(row.length>maxCells)invalid();
        if(c!==','){
          if(c==='\r'&&text[i+1]==='\n')i++;
          if(row.length>1||row[0])rows.push(Object.assign(row,{line}));
          row=[];line++;
          if(rows.length>5001)throw Error('Use at most 5,000 rows.');
        }
      } else if(closed)invalid();
      else if(c==='"'){if(cell)invalid();quoted=true}
      else cell+=c;
    }
    if(quoted)invalid();
    return rows;
  }
  async function readCsv(file){
    const bytes=await file.arrayBuffer();
    const decoder=new TextDecoder('utf-8',{fatal:true});
    try{
      return decoder.decode(bytes);
    }catch(err){
      if(!(err instanceof TypeError))throw err;
      throw Error('This CSV is not UTF-8. Save it as "CSV UTF-8" in Excel and try again.');
    }
  }
  function parse(text){
    const [header,...rows]=records(text).filter(row=>row.some(Boolean));
    if(!header)throw Error('CSV is empty.');
    const columns=new Map();
    header.forEach((cell,index)=>{
      const name=cell.toLowerCase();
      if(!name)return;
      if(columns.has(name))throw Error('CSV contains duplicate column names.');
      columns.set(name,index);
    });
    const rupees=columns.has('price_inr');
    if(rupees&&columns.has('price_paise'))
      throw Error('CSV cannot include both price_paise and price_inr. Choose one.');
    for(const name of ['category','name','sku','stock']){
      if(!columns.has(name))throw Error('CSV is missing column: '+name+'.');
    }
    if(!rupees&&!columns.has('price_paise'))
      throw Error('CSV is missing column: price_paise (or price_inr).');
    if(!rows.length)throw Error('Use at least one product.');
    const priceColumn=columns.get(rupees?'price_inr':'price_paise');
    const data=new Map();
    rows.forEach(row=>{
      if(row.length!==header.length)throw Error('Check the number of columns at row '+row.line+'.');
      const sku=row[columns.get('sku')].toUpperCase();
      const name=row[columns.get('name')];
      const category=row[columns.get('category')];
      const stock=row[columns.get('stock')];
      let amount=row[priceColumn];
      if(rupees){
        const inrMatch=amount.match(/^(?:₹\s*)?((?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]?(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]{1,2})?)$/);
        if(!inrMatch)throw Error('Invalid INR amount at row '+row.line+'.');
        const [whole,fraction='']=inrMatch[1].replace(/,/g,'').split('.');
        if(whole.length>10)throw Error('Invalid INR amount at row '+row.line+'.');
        amount=whole+fraction.padEnd(2,'0');
      }
      const clip=v=>v.length>40?v.slice(0,40)+'…':v;
      if(!sku)throw Error('Missing SKU at row '+row.line+'.');
      if(!/^[A-Z0-9][A-Z0-9_.-]{0,79}$/.test(sku))
        throw Error('Invalid SKU "'+clip(row[columns.get('sku')])+'" at row '+row.line+'.');
      if(data.has(sku))
        throw Error('Duplicate SKU "'+clip(sku)+'" at row '+row.line+'.');
      if(!name)throw Error('Missing name at row '+row.line+'.');
      if(!category)throw Error('Missing category at row '+row.line+'.');
      if(category.length>100||name.length>200)
        throw Error('Name or category is too long at row '+row.line+'.');
      if(!/^\d{1,12}$/.test(amount)||!+amount)
        throw Error('Invalid price "'+clip(row[priceColumn])+'" at row '+row.line+'.');
      if(!/^\d{1,12}$/.test(stock))
        throw Error('Invalid stock "'+clip(stock)+'" at row '+row.line+'.');
      data.set(sku,{sku,name,category,price_paise:+amount,stock:+stock});
    });
    return data;
  }
  function download(name,content,mime){
    const link=el('a','');link.download=name;
    link.href=URL.createObjectURL(new Blob([content],{type:mime}));link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  }
  function load(data,isSample){
    clearOrders();
    $('#demoOrders').hidden=!isSample;
    catalog=data;
    $('#proposed').value='';$('#proposalFeedback').textContent='';
    const categories=[...new Set([...data.values()].map(p=>p.category))];
    $('#scope').replaceChildren(...categories.map(c=>new Option(c,c)));
    $('#replay').open=false;
    $('#source').textContent=(isSample?'Sample store':'Local CSV')+' · '+data.size+' SKUs';
    $('#lookup').value='';$('#csvError').textContent='';
    cart=isSample?new Map([['PAD-21',4],['INK-11',1]]):new Map([[data.keys().next().value,1]]);
    render();
  }
  function search(){
    const query=$('#lookup').value.trim().toLowerCase();
    const found=[...catalog.values()].filter(p=>!cart.has(p.sku)&&(p.sku+' '+p.name).toLowerCase().includes(query));
    $('#pick').replaceChildren(...found.slice(0,100).map(p=>new Option(p.sku+' · '+p.name,p.sku)));
    if(!found.length)$('#pick').add(new Option('No more matches',''));
    $('#add').disabled=!found.length||cart.size>=20;
    $('#pick').disabled=!found.length;
  }
  function render(){
    feedback.textContent='';
    const basket=$('#basket');basket.replaceChildren();
    for(const [sku,qty] of cart){
      const p=catalog.get(sku), row=el('div','','product'), name=el('div','','identity');
      name.append(el('strong',p.name),el('small',sku+' / '+p.category),el('small',price(p.price_paise)+' · '+p.stock+' in stock'));
      const step=el('div','','stepper');
      function control(label,word,action){
        const b=el('button',label);
        b.setAttribute('aria-label',word+' '+sku);b.onclick=action;return b;
      }
      const val=el('output',qty);
      const minus=control('−','Decrease',()=>adjust(-1)), plus=control('+','Increase',()=>adjust(1));
      function adjust(by){
        feedback.textContent='';
        const q=cart.get(sku)+by;
        cart.set(sku,q);val.textContent=q;minus.disabled=q<=1;plus.disabled=q>=50;check();
      }
      minus.disabled=qty===1;plus.disabled=qty===50;
      step.append(minus,val,plus);
      const remove=control('×','Remove',()=>{cart.delete(sku);render()});
      remove.className='remove';
      row.append(name,step,remove);basket.append(row);
    }
    if(!cart.size)basket.append(el('p','Add a product below to start a cart.'));
    search();check();
  }
  // Evaluate each basket against the same immutable inventory snapshot.
  function assess(basket,budget,allowed){
    const items=[...basket].map(([sku,qty])=>({sku,qty}));
    const lines=items.map(i=>catalog.get(i.sku));
    const valid=Number.isInteger(budget)&&budget>=1&&budget<=1e9;
    const total=items.reduce((sum,i)=>sum+catalog.get(i.sku).price_paise*i.qty,0);
    const extra=lines.find(p=>p.category!==allowed);
    const short=lines.find(p=>p.stock<basket.get(p.sku));
    const limit=budget*100;
    let rule='PENDING', reason='Within budget, category and stock. A human still needs to review this cart.';
    if(!valid||!basket.size){
      rule='';reason=!valid?'Enter a whole rupee budget from 1 to 1,000,000,000.':'Add at least one item.';
    }else if(total>limit){
      rule='R1_BUDGET';reason='Reduce the basket by at least '+price(total-limit)+' to meet your limit.';
    }else if(extra){
      rule='R2_FORBIDDEN';reason=extra.sku+' is outside the allowed category.';
    }else if(short){
      rule='STOCK';reason='Only '+short.stock+' units available for '+short.sku+'.';
    }
    return {items,lines,valid,total,extra,short,rule,reason};
  }

  const sampleOrders='order_id,sku,qty\nA101,PAD-21,4\nA101,INK-11,1\nA102,PAD-21,2\nA103,USB-32,1\nA104,INK-11,2\n';
  let groups=[], results=[], batchId=0, pageSize=40;
  let editing=null,changes=[];
  function stopEditing(){
    editing=null;
    $('#originNote').hidden=$('#updateOrder').hidden=true;
  }
  function clearOrders(){
    stopEditing();changes=[];
    batchId++;
    groups=[];results=[];
    $('#batchResults').hidden=true;
    $('#orderError').textContent='';
    $('#originNote').hidden=true;
    $('#reviewRows').replaceChildren();
  }
  function parseOrders(text){
    // Orders flag 4–5 cells as invalid and reject wider records outright.
    const [header,...rows]=records(text,5).filter(row=>row.some(Boolean));
    const names=header?.slice(0,3).map(cell=>cell.toLowerCase());
    if(names?.join(',')!=='order_id,sku,qty'||header.slice(3).some(Boolean)||!rows.length)
      throw Error('Use order_id,sku,qty and at least one order line.');
    if(catalog.size===0)throw Error('Open a catalog first.');
    const clip=v=>{const s=String(v??'').replace(/\s+/g,' ').trim();return s.length>40?s.slice(0,40)+'…':s};
    const byId=new Map();
    rows.forEach(row=>{
      const [id,sku,qty,...extra]=row;
      if(id.length>80||!/^#?[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(id))
        throw Error('Use a plain order ID at row '+row.line+'.');
      if(!byId.has(id))byId.set(id,{id,basket:new Map()});
      const group=byId.get(id);
      const key=sku?.toUpperCase();
      let error='';
      if(extra.some(Boolean))error='Row '+row.line+': unexpected extra column.';
      else if(!key)error='Row '+row.line+': missing SKU.';
      else if(!catalog.has(key))error='Row '+row.line+': SKU '+clip(key)+' is not in the catalog.';
      else if(!qty)error='Row '+row.line+': missing quantity.';
      else if(!/^([1-9]|[1-4][0-9]|50)$/.test(qty))error='Row '+row.line+': quantity '+clip(qty)+' must be a whole number from 1 to 50.';
      else if(group.basket.has(key))error='Row '+row.line+': SKU '+clip(key)+' is repeated in this order.';
      else if(group.basket.size>=20)error='Row '+row.line+': order exceeds 20 items.';
      if(error)group.error||=error;
      else group.basket.set(key,Number(qty));
    });
    return [...byId.values()];
  }
  function evaluateOrders(){
    if(!groups.length)return;
    const budget=Number($('#cap').value),allowed=$('#scope').value;
    results=groups.map(group=>{
      if(group.error)return {...group,rule:'INVALID',reason:group.error};
      const {total,rule,reason}=assess(group.basket,budget,allowed);
      return {...group,total,rule,reason};
    });
    const invalid=results.filter(r=>r.rule==='INVALID').length;
    const ready=results.filter(r=>r.rule==='PENDING').length;
    $('#batchResults').hidden=false;
    const valid=Number.isInteger(budget)&&budget>=1&&budget<=1e9;
    $('#saveReport').disabled=!valid;
    $('#saveDraft').disabled=!valid||invalid>0;
    $('#undoEdit').hidden=!changes.length;
    $('#draftInfo').textContent=invalid?'Fix invalid rows in the original CSV before exporting a draft.':
      'Draft includes every order, even blocked ones. '+changes.length+' edits in this tab. Importing new data clears the draft.';
    const demand=new Map();
    for(const r of results){
      if(r.rule!=='PENDING')continue;
      for(const [sku,qty] of r.basket)demand.set(sku,(demand.get(sku)||0)+qty);
    }
    const shortages=[...demand].filter(([sku,qty])=>qty>catalog.get(sku).stock);
    $('#stockWarning').hidden=!shortages.length;
    $('#stockWarning').textContent='Combined stock warning · '+shortages.slice(0,4)
      .map(([sku,qty])=>sku+' needs '+qty+', only '+catalog.get(sku).stock+' available').join(' / ')+
      (shortages.length>4?' and '+(shortages.length-4)+' more':'')+'. Individual reviews share this stock.';
    $('#batchCount').textContent=valid?
      results.length+' orders  /  '+(results.length-invalid-ready)+' blocked  /  '+ready+' ready for review  /  '+invalid+' invalid':
      'Enter a valid whole rupee limit to review orders.';
    if(!valid)results=[];
    showOrders();
  }
  function showOrders(){
    const filter=$('#filter').value,query=$('#findOrder').value.trim().toUpperCase();
    const breakdown=$('#breakdown');
    breakdown.replaceChildren();
    for(const rule of ['R1_BUDGET','STOCK','R2_FORBIDDEN','INVALID','PENDING']){
      const count=results.filter(r=>r.rule===rule).length;
      const label=$('#filter').querySelector('option[value="'+rule+'"]').textContent;
      const item=el('button',label+' · '+count);
      item.onclick=()=>{
        $('#filter').value=filter===rule?'':rule;
        pageSize=40;
        showOrders();
        breakdown.querySelector('[data-rule="'+rule+'"]').focus();
      };
      item.dataset.rule=rule;
      item.setAttribute('aria-label',label+' '+count);
      item.setAttribute('aria-pressed',String(filter===rule));
      item.style.setProperty('--share',100*count/(results.length||1)+'%');
      breakdown.append(item);
    }
    const list=results.filter(r=>(!filter||(filter==='blocked'?['STOCK','R1_BUDGET','R2_FORBIDDEN'].includes(r.rule):r.rule===filter))
      &&[r.id,...r.basket.keys()].some(word=>word.toUpperCase().includes(query)));
    const table=$('#reviewRows');table.replaceChildren();
    for(const {id,basket,total,rule,reason} of list.slice(0,pageSize)){
      const row=el('div','','orderRow');
      const desc=el('div','');
      desc.append(el('strong',id),el('small',reason));
      const view=el('button','Inspect →');
      view.disabled=rule==='INVALID';
      view.setAttribute('aria-label','Inspect '+id);
      view.onclick=()=>{
        editing=groups.find(g=>g.id===id);
        cart=new Map(basket);render();
        $('#originNote').textContent='Editing a copy of '+id+'. Your order list is unchanged.';
        $('#originNote').hidden=false;
        $('#agentEntry').open=false;
        $('#replay').open=false;
        location.hash='cart';
      };
      const tag=el('span',({PENDING:'Review',INVALID:'Invalid',R1_BUDGET:'Budget',R2_FORBIDDEN:'Category',STOCK:'Stock'})[rule],
        rule==='PENDING'?'readyTag':'blockedTag');
      row.append(desc,el('b',total===undefined?'—':price(total)),tag,view);
      table.append(row);
    }
    if(!list.length&&results.length)table.append(el('p','No matching orders.'));
    $('#showMore').hidden=pageSize>=list.length;
  }
  function accept(text){
    const parsed=parseOrders(text);
    clearOrders();groups=parsed;
    $('#filter').value=$('#findOrder').value='';
    pageSize=40;evaluateOrders();
  }
  $('#updateOrder').onclick=()=>{
    if(!editing||fixture?.expected!=='PENDING')return;
    changes.push({group:editing,previous:editing.basket});
    editing.basket=new Map(cart);
    stopEditing();evaluateOrders();location.hash='batch';
  };
  $('#undoEdit').onclick=()=>{
    const change=changes.pop();
    if(!change)return;
    change.group.basket=change.previous;
    stopEditing();evaluateOrders();
  };
  $('#saveDraft').onclick=()=>{
    if(groups.some(g=>g.error)||!results.length)return;
    const lines=['order_id,sku,qty'];
    for(const group of groups){
      for(const [sku,qty] of group.basket)lines.push([group.id,sku,qty].join(','));
    }
    download('draft-orders.csv',lines.join('\r\n')+'\r\n','text/csv');
  };
  $('#showMore').onclick=()=>{pageSize+=40;showOrders()};
  $('#filter').onchange=$('#findOrder').oninput=()=>{pageSize=40;showOrders()};
  $('#ordersTemplate').onclick=()=>download('orders.csv',sampleOrders,'text/csv');
  $('#catalogTemplate').onclick=()=>download('shop.csv',sample,'text/csv');
  $('#demoOrders').onclick=()=>{clearOrders();accept(sampleOrders)};
  $('#importOrders').onclick=()=>$('#ordersFile').click();
  $('#ordersFile').onchange=e=>{
    const file=e.target.files[0];e.target.value='';
    if(file)openOrders(file);
  };
  $('#batch').ondragover=e=>{e.preventDefault();$('#batch').classList.add('dropping')};
  $('#batch').ondragleave=()=>$('#batch').classList.remove('dropping');
  $('#batch').ondrop=e=>{
    e.preventDefault();$('#batch').classList.remove('dropping');
    const files=e.dataTransfer.files;
    if(files.length===1)openOrders(files[0]);
    else $('#orderError').textContent='Drop one orders CSV at a time.';
  };
  async function openOrders(file){
    const id=++batchId,version=generation;
    try{
      if(file.size>1000000)throw Error('Choose an orders CSV up to 1 MB.');
      const body=await readCsv(file);
      if(id===batchId&&version===generation)accept(body);
    }catch(err){if(id===batchId&&version===generation)$('#orderError').textContent=err.message+' Previous orders retained.'}
  };
  $('#saveReport').onclick=()=>{
    const lines=['order_id,total_paise,decision,reason'];
    for(const r of results)lines.push([r.id,r.total??'',r.rule,'"'+r.reason.replaceAll('"','""')+'"'].join(','));
    download('order-review.csv',lines.join('\r\n')+'\r\n','text/csv');
  };

  function check(){
    const budget=Number($('#cap').value), allowed=$('#scope').value, limit=budget*100;
    const {items,lines,valid,total,extra,short,rule,reason:message}=assess(cart,budget,allowed);
    let reason=message;
    const printed=$('#printed');printed.replaceChildren();
    for(const {sku,qty} of items){
      const p=catalog.get(sku), amount=qty*p.price_paise;
      const row=el('div','','between');
      row.append(el('span',qty+' × '+sku),el('b',price(amount)));printed.append(row);
    }
    let fix, label;
    if(rule==='R1_BUDGET'){
      const p=lines.find(p=>cart.get(p.sku)>Math.ceil((total-limit)/p.price_paise));
      if(short && total-(cart.get(short.sku)-short.stock)*short.price_paise<=limit){
        reason+=' '+short.sku+' also exceeds available stock.';
        label=short.stock?'Change '+short.sku+' to '+short.stock+' →':'Remove '+short.sku+' →';
        fix=()=>short.stock?cart.set(short.sku,short.stock):cart.delete(short.sku);
      }else if(p){
        const qty=cart.get(p.sku)-Math.ceil((total-limit)/p.price_paise);
        label='Change '+p.sku+' to '+qty+' →';fix=()=>cart.set(p.sku,qty);
      }
    }else if(rule==='R2_FORBIDDEN'){
      label='Remove '+extra.sku+' →';fix=()=>cart.delete(extra.sku);
    }else if(rule==='STOCK'){
      label=short.stock?'Use available stock →':'Remove sold-out item →';
      fix=()=>short.stock?cart.set(short.sku,short.stock):cart.delete(short.sku);
    }
    $('#gross').textContent=price(total);
    $('#fill').style.transform='scaleX('+(valid?Math.min(1,total/limit):0)+')';
    $('#limit').textContent=valid?price(limit)+' limit':'';
    $('#balanceText').textContent=valid?price(Math.abs(limit-total))+(limit<total?' over':' left'):'';
    $('.till').classList.toggle('good',rule==='PENDING');
    $('#state').textContent=!rule?'Incomplete':rule==='PENDING'?'Ready for review':'Blocked / '+rule;
    $('#reason').textContent=reason;
    $('.cartjump').classList.toggle('blocked',rule!=='PENDING');
    $('.cartjump').textContent=price(total)+' · '+$('#state').textContent+' ↓';
    $('#repair').hidden=!fix;$('#repair').textContent=label||'';
    $('#repair').onclick=()=>{fix();render()};
    $('#updateOrder').hidden=!editing;
    $('#updateOrder').disabled=rule!=='PENDING';
    $('#updateOrder').textContent=editing?'Save '+editing.id+' to draft →':'Save to draft';
    $('#exportCase').disabled=!rule;
    fixture=null;
    if(rule){
      // A mission must have a known allowed category even when every cart item is forbidden.
      if(!lines.some(p=>p.category===allowed))lines.push([...catalog.values()].find(p=>p.category===allowed));
      fixture={schema:'sellable/cart-v1',budget_inr:budget,allowed,
        catalog:lines.map(({sku,category,price_paise,stock})=>({sku,category,price_paise,stock})),
        items,expected:rule,total_paise:total};
    }
  }
  $('#copyItems').onclick=async()=>{
    readId++;
    const text=JSON.stringify([...cart].map(([sku,qty])=>({sku,qty})),null,2);
    try{await navigator.clipboard.writeText(text);$('#proposalFeedback').textContent='Items copied.'}
    catch{$('#proposed').value=text;$('#proposed').select()}
  };
  const proposed=$('#proposed'), feedback=$('#proposalFeedback');
  let readId=0;
  proposed.oninput=()=>{readId++;feedback.textContent=''};
  $('#openProposal').onclick=()=>$('#proposalFile').click();
  $('#proposalFile').onchange=async e=>{
    const file=e.target.files[0];if(!file)return;e.target.value='';
    const id=++readId, source=generation;
    proposed.value='';
    try{
      if(file.size>16000)throw Error();
      const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
      if(id!==readId||source!==generation)return;
      proposed.value=text;
      feedback.textContent='File loaded locally. Select Check proposal to update the cart.';
    }catch{
      if(id===readId&&source===generation)feedback.textContent='Cart unchanged. Open a UTF-8 JSON file up to 16 KB.';
    }
  };
  $('#applyCart').onclick=()=>{
    readId++;
    const feedback = $('#proposalFeedback');
    const show=value=>{
      let text = JSON.stringify(value);
      if(text===undefined)text=String(value);
      text=text.replace(/\s+/g,' ');
      return text.length>40?text.slice(0,40)+'...':text;
    };
    let items;
    try{
      items=JSON.parse($('#proposed').value);
    }catch{
      feedback.textContent='Cart unchanged. Proposal is not valid JSON.';
      return;
    }
    if(!Array.isArray(items)){
      feedback.textContent='Cart unchanged. Proposal must be a list.';
      return;
    }
    if(!items.length){
      feedback.textContent='Cart unchanged. Proposal must contain at least one item.';
      return;
    }

    if(items.length>20){
      feedback.textContent='Cart unchanged. Proposal can contain no more than 20 items.';
      return;
    }

    const next=new Map();

    for(let i=0;i<items.length;i++){
      const item=items[i];
      const row=i+1;

      if(!item||typeof item!=='object'||Array.isArray(item)){
        feedback.textContent=`Cart unchanged. Item ${row} must be an object.`;
        return;
      }

      const keys=Object.keys(item);
      const extra=keys.filter(key=>key!=='sku'&&key!=='qty');

      if(extra.length){
        feedback.textContent=`Cart unchanged. Item ${row}: field ${show(extra[0])} is not allowed.`;
        return;
      }
      if(keys.length!==2){
        feedback.textContent=`Cart unchanged. Item ${row} must contain only sku and qty.`;
        return;
      }

      if(typeof item.sku!=='string'){
        feedback.textContent=`Cart unchanged. Item ${row} SKU must be a string; received ${show(item.sku)}.`;
        return;
      }

      if(!Number.isInteger(item.qty)||item.qty<1||item.qty>50){
        feedback.textContent=`Cart unchanged. Item ${row} quantity ${show(item.qty)} must be a whole number from 1 to 50.`;
        return;
      }
      const key=item.sku.trim().toUpperCase();

      if(!catalog.has(key)){
        feedback.textContent=`Cart unchanged. Item ${row}: SKU ${show(item.sku)} is not in the catalog.`;
        return;
      }

      if(next.has(key)){
        feedback.textContent=`Cart unchanged. Item ${row}: SKU ${show(item.sku)} is duplicated.`;
        return;
      }

      next.set(key,item.qty);
    }

    cart=next;
    stopEditing();
    render();
    feedback.textContent='Proposal loaded. See the receipt below.';

    if(matchMedia('(max-width:870px)').matches){
      $('#receipt').scrollIntoView({block:'start'});
    }
  };
  $('#lookup').oninput=search;
  $('#cap').oninput=$('#scope').onchange=()=>{check();evaluateOrders()};
  $('#add').onclick=()=>{
    const sku=$('#pick').value;
    if(!catalog.has(sku)||cart.size>=20)return;
    cart.set(sku,1);$('#lookup').value='';render();
  };
  $('#template').onclick=()=>download('shop.csv',sample,'text/csv');
  $('#resetCart').onclick=()=>{generation++;$('#cap').value=1000;load(parse(sample),true)};
  $('#importCsv').onclick=()=>$('#file').click();
  $('#file').onchange=async e=>{
    const file=e.target.files[0];if(!file)return;e.target.value='';
    const version=++generation;
    try{
      if(file.size>1000000)throw Error('Choose a CSV smaller than 1 MB.');
      const data=parse(await readCsv(file));
      if(version===generation)load(data,false);
    }catch(err){if(version===generation)$('#csvError').textContent='File not imported. '+err.message+' Previous cart retained.'}
  };
  $('#exportCase').onclick=()=>{
    if(!fixture)return;
    download('cart.json',JSON.stringify(fixture,null,2),'application/json');
    $('#replay').open=true;
    $('#replay').scrollIntoView({block:'nearest'});
  };
  load(parse(sample),true);
})();
