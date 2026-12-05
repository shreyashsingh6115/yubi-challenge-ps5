"""Self-contained HTML dashboard: no server, no network, no third-party scripts."""
from __future__ import annotations

import json

_TEMPLATE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Portfolio Control Room</title><style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#17202e;--mute:#667085;--line:#e4e7ec;--ok:#067647;--bad:#b42318;--acc:#2e5bcc}
@media(prefers-color-scheme:dark){:root{--bg:#10141b;--card:#181e28;--ink:#e8ecf3;--mute:#98a2b3;--line:#2b3342;--ok:#47cd89;--bad:#f97066;--acc:#84a9ff}}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif}
main{max-width:1080px;margin:auto;padding:24px 16px}h1{margin:0}h2{font-size:16px;margin:28px 0 8px}
.mute{color:var(--mute)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}
.grid b{display:block;font-size:24px}.ok{color:var(--ok)}.bad{color:var(--bad)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}th{cursor:pointer;color:var(--mute)}
tbody tr{cursor:pointer}svg{width:100%;height:200px}.bar{height:8px;background:var(--acc);border-radius:4px}
select{background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:4px}
</style></head><body><main>
<h1>Portfolio Control Room</h1><div class="mute" id="sub"></div>
<div class="grid" id="kpi"></div>
<h2>Total assets under management</h2><div class="card"><svg id="aum" viewBox="0 0 1000 200" preserveAspectRatio="none"></svg><div class="mute" id="aumcap"></div></div>
<h2>Adversarial run: hostile planner against the same gate</h2><div class="card" id="rogue"></div>
<h2>Why orders were refused (adversarial run, baskets per rule)</h2><div class="card scroll"><table id="ref"></table></div>
<h2>Limit excursions caused by markets or mandate changes, found at the open and cured</h2><div class="card scroll"><table id="pas"></table></div>
<h2>Accounts <select id="prof"></select></h2><div class="mute">Click a column to sort, a row to inspect.</div>
<div class="card scroll"><table id="acc"></table></div><div class="card" id="detail" hidden></div>
</main><script>
const D=__DATA__, S=D.main, R=D.rogue, $=i=>document.getElementById(i);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pct=x=>(100*x).toFixed(1)+'%', usd=c=>'$'+(c/1e8).toFixed(2)+'M', num=x=>x.toLocaleString('en-US');
$('sub').textContent=`${S.clients} client accounts · ${S.days} trading days · ${S.instruments} instruments · ledger ${S.ledger_head.slice(0,12)}`;
const tile=(k,v,c='')=>`<div class="card"><span class="mute">${k}</span><b class="${c}">${v}</b></div>`;
const zero=(k,v)=>tile(k,v,v?'bad':'ok');
$('kpi').innerHTML=zero('Trade-caused breaches',S.active_breaches)+zero('Curable breaches at close',S.eod_breaches)+zero('Ledger integrity errors',S.integrity_errors)+tile('Unremediable (halted or illiquid)',num(S.unremediable))+tile('Fills',num(S.fills))+tile('Gate p99 latency',S.gate_latency_us.p99.toFixed(0)+' µs');
const a=S.aum, lo=Math.min(...a), hi=Math.max(...a);
$('aum').innerHTML=`<polyline fill="none" stroke="var(--acc)" stroke-width="2" vector-effect="non-scaling-stroke" points="${a.map((v,i)=>(i*1000/(a.length-1))+','+(190-180*(v-lo)/(hi-lo||1))).join(' ')}"/>`;
$('aumcap').textContent=`Start ${usd(a[0])} · end ${usd(a[a.length-1])} · range ${usd(lo)} to ${usd(hi)} (synthetic market data)`;
$('rogue').innerHTML=`${num(R.gate_checks)} baskets submitted, ${num(R.gate_checks-R.baskets)} refused, ${num(R.baskets)} accepted. Trade-caused breaches: <b class="${R.active_breaches?'bad':'ok'}">${R.active_breaches}</b>. Curable breaches at close: <b class="${R.eod_breaches?'bad':'ok'}">${R.eod_breaches}</b>.`;
function bars(id,o){const e=Object.entries(o).sort((x,y)=>y[1]-x[1]),m=e.length?e[0][1]:1;$(id).innerHTML=e.map(([k,v])=>`<tr><td>${esc(k)}</td><td style="width:60%"><div class="bar" style="width:${100*v/m}%"></div></td><td>${num(v)}</td></tr>`).join('')||'<tr><td>None</td></tr>'}
bars('ref',R.refusals);bars('pas',S.passive_detected);
const cols=[['cid','Client'],['profile','Profile'],['nav','NAV',usd],['total_return','Return',pct],['sharpe','Sharpe',x=>x.toFixed(2)],['max_drawdown','Max DD',pct],['turnover','Turnover/yr',x=>x.toFixed(1)+'×'],['equity','Equity',pct],['cash','Cash',pct],['risk','Risk score',x=>x.toFixed(2)]];
let key='cid',dir=1;
$('prof').innerHTML=['All',...new Set(S.accounts.map(r=>r.profile))].map(p=>`<option>${esc(p)}</option>`).join('');
function draw(){const p=$('prof').value,rows=S.accounts.filter(r=>p==='All'||r.profile===p).sort((x,y)=>(x[key]>y[key]?1:-1)*dir);
$('acc').innerHTML='<thead><tr>'+cols.map(c=>`<th data-k="${c[0]}">${c[1]}</th>`).join('')+'</tr></thead><tbody>'+rows.map(r=>`<tr data-c="${esc(r.cid)}">`+cols.map(c=>`<td>${c[2]?c[2](r[c[0]]):esc(r[c[0]])}</td>`).join('')+'</tr>').join('')+'</tbody>';}
$('prof').onchange=draw;
$('acc').onclick=e=>{const h=e.target.closest('th'),t=e.target.closest('tbody tr');if(h){dir=key===h.dataset.k?-dir:1;key=h.dataset.k;draw()}else if(t){const r=S.accounts.find(x=>x.cid===t.dataset.c),d=$('detail');d.hidden=false;
d.innerHTML=`<h2>${esc(r.cid)} · ${esc(r.profile)}</h2><div>Equity ${pct(r.equity)} (limit ${pct(r.equity_cap)}) · Cash ${pct(r.cash)} (floor ${pct(r.cash_floor)}) · Risk ${r.risk.toFixed(2)} (budget ${r.risk_budget.toFixed(2)}) · Excluded: ${esc(r.excluded.join(', ')||'none')}</div><div class="scroll"><table>${r.holdings.map(h=>`<tr><td>${esc(h[0])}</td><td>${pct(h[1])}</td></tr>`).join('')}</table></div>`;d.scrollIntoView({behavior:'smooth'})}};
draw();
</script></body></html>"""


def render(main: dict, rogue: dict) -> str:
    payload = json.dumps({"main": main, "rogue": rogue}).replace("<", "\\u003c")
    return _TEMPLATE.replace("__DATA__", payload)
