const test=require("node:test"),assert=require("node:assert/strict");
const {spsState,spsLedger,spsHeader,spsHistory}=require('../terminal_site/app.js');
const asset=(symbol,last=100)=>({symbol,analytics_asof:'2026-12-11',analytics_basis:'Yahoo vendor adjusted daily close',series:Array.from({length:220},(_,i)=>({date:new Date(Date.UTC(2026,0,i+1)).toISOString().slice(0,10),close:i===219?last:100+i%2}))});
test('Missing observations are not OFF',()=>{
 const s=spsState([],null);assert.equal(s.signals.length,11);assert.equal(s.gap,null);assert.ok(s.signals.every(r=>r[1]==='資料不足'));
});
test('Only closed bars, actual breadth crossing and prior 63-day drawdown',()=>{
 const spy=asset('SPY',91);spy.series.push({date:'2026-12-11',close:120});spy.analytics_partial=true;
 const sectors='XLB XLE XLF XLI XLK XLP XLU XLV XLY'.split(' ').map((s,i)=>{let a=asset(s,i<4?120:90);a.series.at(-2).close=i<5?120:90;return a});
 const x=spsState([spy,...sectors]);assert.equal(x.price,91);assert.equal(x.below,5);assert.match(x.signals[1][1],/5 → 4 · 新觸發/);
 assert.equal(spsState([spy,...sectors.slice(1)]).below,null);
});
test('20-session holiday gap and spread crossing',()=>{
 const p=asset('SPY'),obs=v=>p.series.map((r,i)=>({date:r.date,value:v(i)}));
 const s=spsState([p],{series:[{id:'DGS2',observations:obs(()=>4).filter((_,i)=>i!==199)},{id:'SOFR',observations:obs(i=>i===219?4.05:4)},{id:'IORB',observations:obs(()=>4)}]});
 assert.match(s.signals[5][1],/20日缺值/);assert.match(s.signals[6][1],/新觸發/);assert.match(s.signals[7][1],/新觸發/);
});
test('Forward only, width, duplicate, payoff cap, reject unknown fields',()=>{
 const t='2026-12-16',l='2026-12-14,2026-12-15,A,DOWN,710,705,0.5,1.44,690';
 const parse=v=>spsLedger(spsHeader+'\n'+v,t);
 assert.equal(parse(l).A[0].pnl,-451.44);assert.deepEqual(parse(l).B,[]);
 for(let v of [l+'\n'+l,l.replace('705','700'),l+',extra',l.replace('12-14','12-11')])assert.throws(()=>parse(v));
});
test('Annual and regime rows reconcile independently',()=>{
 const a=spsHistory['全期 · 各自樣本'];assert.equal(a.length,5);
 a.forEach((r,i)=>{assert.ok(Math.abs(Object.entries(spsHistory).filter(([k])=>k.startsWith('年份 ')).reduce((s,[k,v])=>s+v[i][2],0)-r[2])<.01);assert.ok(Math.abs(spsHistory['年線上方'][i][2]+spsHistory['年線下方'][i][2]-r[2])<.01)});
});
