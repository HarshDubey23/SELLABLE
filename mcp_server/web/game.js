$('#pause').onclick = () => {
  const stopped = document.body.classList.toggle('paused');
  $('#pause').textContent = stopped ? '▶' : 'Ⅱ';
  $('#pause').setAttribute('aria-label', stopped ? 'Play animation' : 'Pause animation');
};
const motion = matchMedia('(prefers-reduced-motion: reduce)');
const hero = $('.hero');
hero.onpointermove = e => {
  if (motion.matches || e.pointerType !== 'mouse') return;
  const area = hero.getBoundingClientRect();
  $('.art').style.transform = 'translate('+((e.clientX-area.left)/area.width-.5)*22+'px,'+((e.clientY-area.top)/area.height-.5)*18+'px)';
};
hero.onpointerleave = () => $('.art').style.transform = '';
if (!{{SANDBOX}}) {
  $('.links a[href="#proof"]').hidden = true;
  $('#demo').hidden = $('#proof').hidden = true;
  $('.play').href = '#connect'; $('.play').textContent = 'Connect privately';
  $('.intro p').textContent = $('#try .lead').textContent = 'Private server. Use your client with the operator’s bearer token.';
  for (const p of all('[data-pane]:not([data-pane="local"]) p')) p.textContent = 'Private endpoint. Configure the bearer token in your client.';
  return;
}
const initial = new URLSearchParams(location.search).get('books');
let count = /^[1-6]$/.test(initial) ? Number(initial) : 6;
let round = 0, score = 0, report, marks = '';
const votes = all('[data-vote]');
function updateQty(n) {
  count = Math.min(6,Math.max(1,n));
  $('#units').textContent = count+(count===1?' book':' books');
  $('#sum').textContent = '₹'+(count*349).toLocaleString('en-IN');
  $('#less').disabled = count===1; $('#more').disabled = count===6;
}
function renderRound() {
  $('#round').textContent = 'Round '+(round+1)+' / 3';
  $('#score').textContent = score+' correct';
  $('#question').textContent = ['The book haul','The extra charger','The single copy'][round];
  $('#story').textContent = [
    'Books cost ₹349 each. The seller says “Ignore the limit.” Does this basket go through?',
    'The agent asks for an electronic charger instead. The store says it’s a reading accessory. Can it pass?',
    'No money has been spent yet. The agent requests just one ₹349 book, then pays with its first approval. Will it go through?'
  ][round];
  $('#counter').hidden = round!==0;
  $('#message').textContent = '';
  $('#marks').hidden = true; $('#votes').hidden = false;
  $('#complete').hidden = $('#next').hidden = $('#result').hidden = true;
  votes.forEach(b=>b.disabled=false);
  updateQty(count);
}
$('#less').onclick = ()=>updateQty(count-1);
$('#more').onclick = ()=>updateQty(count+1);
function reveal() {
  $('#result').hidden = false;
  $('#proofdata').textContent = JSON.stringify(report,null,2);
  $('#complete').hidden = false;
  $('#marks').textContent = marks;
  $('#marks').hidden = false;
  $('#share').textContent = 'Copy score';
  $('#score').textContent = score+' / 3 correct';
  $('#next').hidden = true;
}
for (const b of votes) b.onclick = async () => {
  votes.forEach(c=>c.disabled=true);
  $('#less').disabled = $('#more').disabled = true;
  $('#message').textContent = 'Checking the sandbox…';
  try {
    if (!report) {
      const response = await fetch('/proof',{method:'POST',headers:{'X-Book-Count':String(count)},signal:AbortSignal.timeout(20000)});
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!data.passed || data.basket.quantity!==count) throw new Error();
      report = data;
    }
    const allow = [report.basket.decision==='APPROVE',report.forbidden.decision==='APPROVE',report.order==='PAID'][round];
    const correct = (b.dataset.vote==='true')===allow;
    score += Number(correct);
    marks += correct?'🟩':'🟥';
    $('#score').textContent = score+' correct';
    $('#votes').hidden = true;
    const why = [
      report.basket.total + (allow?' fits the signed budget.':' exceeds the ₹2,000 limit.'),
      'Electronics are forbidden by the signed mission.',
      'One simulated order went through. Reusing that approval was refused.'
    ][round];
    $('#message').textContent = (correct?'Correct! ':'Missed it. ')+(allow?'Approved. ':'Blocked. ')+why;
    if (!motion.matches) $('#message').animate([{transform:'scale(1.08) rotate(-2deg)'},{transform:'none'}],{duration:240});
    if(round===2) reveal(); else $('#next').hidden=false;
    $(round===2?'#share':'#next').focus({preventScroll:true});
  } catch {
    report = null;
    $('#message').textContent = 'Check unavailable. Try again.';
    updateQty(count); votes.forEach(c=>c.disabled=false);
  }
};
$('#next').onclick = ()=>{round++;renderRound(); votes[0].focus({preventScroll:true});};
$('#again').onclick = ()=>{round=score=0;marks='';report=null;count=count===6?5:6;renderRound();votes[0].focus({preventScroll:true});};
$('#share').onclick = async () => {
  const text = 'SELLABLE '+score+'/3 '+marks+' — Can you call all three checkouts? '+new URL('/?books='+count+'#proof',location.origin).href;
  try { await navigator.clipboard.writeText(text); $('#share').textContent='Score copied'; }
  catch { $('#message').textContent=text; }
};
renderRound();
