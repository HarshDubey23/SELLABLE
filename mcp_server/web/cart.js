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
  function parse(text) {
    const rows=[];
    let row=[], cell='', quoted=false, closed=false;
    const invalid = () => {throw Error('Check CSV quoting and columns at record '+(rows.length+1)+'.')};
    for(let i=0;i<=text.length;i++){
      const c=text[i] ?? '\n';
      if(quoted){
        if(c!=='"')cell+=c;
        else if(text[i+1]==='"'){cell+='"';i++}
        else {quoted=false;closed=true}
      } else if(c===','||c==='\n'||c==='\r'){
        row.push(cell.trim());cell='';closed=false;
        if(row.length>5)invalid();
        if(c!==','){
          if(c==='\r'&&text[i+1]==='\n')i++;
          if(row.length>1||row[0])rows.push(row);
          row=[];
          if(rows.length>5001)throw Error('Use at most 5,000 products.');
        }
      } else if(closed)invalid();
      else if(c==='"'){if(cell)invalid();quoted=true}
      else cell+=c;
    }
    if(quoted)invalid();
    const header=rows.shift();
    const rupees=header?.[3]==='price_inr';
    if(header?.length!==5||header.join(',')!=='sku,name,category,'+(rupees?'price_inr':'price_paise')+',stock'||!rows.length)
      throw Error('Use the sample header and at least one product.');
    const data=new Map();
    rows.forEach(([id,name,category,amount,stock],i)=>{
      const sku=id.toUpperCase();
      if(rupees){
        if(!/^\d{1,10}(?:\.\d{1,2})?$/.test(amount))throw Error('Invalid INR amount at record '+(i+2)+'.');
        const [whole,fraction='']=amount.split('.');
        amount=whole+fraction.padEnd(2,'0');
      }
      if(!/^[A-Z0-9][A-Z0-9_.-]{0,79}$/.test(sku)||data.has(sku))
        throw Error('Missing, duplicate or invalid SKU at record '+(i+2)+'.');
      if(!name||!category||category.length>100||name.length>200||!/^\d{1,12}$/.test(amount)||!+amount||!/^\d{1,12}$/.test(stock))
        throw Error('Check name, category, price and stock at record '+(i+2)+'.');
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
  function check(){
    const budget=Number($('#cap').value), allowed=$('#scope').value, limit=budget*100;
    const valid=Number.isInteger(budget)&&budget>=1&&budget<=1e9;
    const items=[...cart].map(([sku,qty])=>({sku,qty}));
    const lines=items.map(i=>catalog.get(i.sku));
    const printed=$('#printed');printed.replaceChildren();
    let total=0;
    for(const {sku,qty} of items){
      const p=catalog.get(sku), amount=qty*p.price_paise;total+=amount;
      const row=el('div','','between');
      row.append(el('span',qty+' × '+sku),el('b',price(amount)));printed.append(row);
    }
    const extra=lines.find(p=>p.category!==allowed);
    const short=lines.find(p=>p.stock<cart.get(p.sku));
    let rule='PENDING', reason='Within budget, category and stock. A human still needs to review this cart.';
    let fix, label;
    if(!valid||!cart.size){
      rule='';reason=!valid?'Enter a whole rupee budget from 1 to 1,000,000,000.':'Add at least one item.';
    }else if(total>limit){
      rule='R1_BUDGET';reason='Reduce the basket by at least '+price(total-limit)+' to meet your limit.';
      const p=lines.find(p=>cart.get(p.sku)>Math.ceil((total-limit)/p.price_paise));
      if(short && total-(cart.get(short.sku)-short.stock)*short.price_paise<=limit){
        reason+=' '+short.sku+' also exceeds available stock.';
        label=short.stock?'Change '+short.sku+' to '+short.stock+' →':'Remove '+short.sku+' →';
        fix=()=>short.stock?cart.set(short.sku,short.stock):cart.delete(short.sku);
      }else if(p){
        const qty=cart.get(p.sku)-Math.ceil((total-limit)/p.price_paise);
        label='Change '+p.sku+' to '+qty+' →';fix=()=>cart.set(p.sku,qty);
      }
    }else if(extra){
      rule='R2_FORBIDDEN';reason=extra.sku+' is outside the allowed category.';
      label='Remove '+extra.sku+' →';fix=()=>cart.delete(extra.sku);
    }else if(short){
      rule='STOCK';reason='Only '+short.stock+' units available for '+short.sku+'.';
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
    $('.cartjump').textContent=price(total)+' · '+$('#state').textContent+' ↓';
    $('#tagAmount').textContent=valid && total>limit ? (total-limit<10000000?price(total-limit)+' OVER':'OVER LIMIT') : rule==='PENDING'?'IN BUDGET':'CHECK CART';
    $('#priceTag').classList.toggle('okCart',rule==='PENDING');
    $('#repair').hidden=!fix;$('#repair').textContent=label||'';
    $('#repair').onclick=()=>{fix();render()};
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
    try{
      const items=JSON.parse($('#proposed').value);
      if(!Array.isArray(items)||!items.length||items.length>20)throw Error();
      const next=new Map();
      for(const item of items){
        if(!item||typeof item.sku!=='string'||Object.keys(item).length!==2||
            !Number.isInteger(item.qty)||item.qty<1||item.qty>50)throw Error();
        const key=item.sku.trim().toUpperCase();
        if(!catalog.has(key)||next.has(key))throw Error();
        next.set(key,item.qty);
      }
      cart=next;render();
      $('#proposalFeedback').textContent='Proposal loaded. See the receipt below.';
      if(matchMedia('(max-width:870px)').matches)$('#receipt').scrollIntoView({block:'start'});
    }catch{
      $('#proposalFeedback').textContent='Cart unchanged. Use 1–20 unique catalog items with only sku and qty (1–50).';
    }
  };
  $('#lookup').oninput=search;
  $('#cap').oninput=check;$('#scope').onchange=check;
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
      const data=parse(new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()));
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
