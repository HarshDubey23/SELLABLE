import assert from 'node:assert/strict';
import {Sellable} from './dist/index.js';
for (const url of [
  'http://:pw@127.0.0.1:8795/mcp',
  'http://127.0.0.1:8795/mcp?a=1',
  'http://127.0.0.1:8795/mcp#x',
]) {
  await assert.rejects(
    Sellable.connect('token', url),
    { message: 'Expected a private loopback merchant endpoint and agent token' },
  );
} 
const client = await Sellable.connect(process.env.SELLABLE_AGENT_TOKEN, process.env.MERCHANT_URL);
await assert.rejects(client.call('get_order', {order_id:'nope'}), /unknown order nope/);
await assert.rejects(client.call('missing_tool'), /unknown tool: missing_tool/);
const [mission] = await client.missions();
assert.equal((await client.search('notebook'))[0].sku,'PAD-21');
assert.equal((await client.getProduct('PAD-21')).price_paise, 27500);
assert.ok((await client.listCategories()).office >= 2);
assert.ok((await client.getPolicy()).rules.length);
const items = [{sku:'PAD-21', qty:2}, {sku:'INK-11', qty:1}];
const p = await client.propose(mission.mission_id, items);
assert.equal(p.decision, 'PENDING');
assert.equal(p.total, '₹640.00');
assert.deepEqual(p.lines.map(({sku, qty}) => ({sku, qty})), items);
assert.equal((await client.place(p.approval_id)).status, 'REFUSED');
assert.equal((await client.audit()).ok,true);
console.log(p.approval_id);
