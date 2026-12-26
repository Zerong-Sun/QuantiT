"""Render an offline HK-Matrix-1 reader from a published, read-only SQLite file."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def snapshot(db):
    """Embed aggregate metrics and frozen NAVs only, excluding inputs and trades."""
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only = ON")
        con.execute("PRAGMA trusted_schema = OFF")
        con.execute("BEGIN")

        def rows(sql):
            return [dict(r) for r in con.execute(sql)]

        meta = rows("SELECT version, cutoff, currency, plan, lock_sha FROM release")
        if len(meta) != 1 or meta[0]["version"] != "HK-Matrix-1":
            raise ValueError("Expected a published HK-Matrix-1 database")
        info = dict(meta=meta[0], decisions=rows("SELECT * FROM decisions"),
                    search=rows("SELECT * FROM search")[0],
                    leverage=rows("SELECT * FROM leverage ORDER BY multiple"),
                    hkex=rows("SELECT * FROM hkex_summary"),
                    coverage=rows("SELECT * FROM hkex_coverage WHERE symbol='ALL'")[0],
                    wheel=rows("SELECT * FROM wheel_summary"))
        calls = db.with_name(db.stem + "-call-flex10.sqlite3")
        if calls.is_file():
            from scripts.hk_call_study import METADATA, verify
            if (meta[0]["cutoff"], meta[0]["lock_sha"]) != (METADATA[2], METADATA[4]):
                raise ValueError("call study and HK release differ")
            with closing(sqlite3.connect(calls.resolve().as_uri() + "?mode=ro", uri=True)) as extra:
                extra.execute("BEGIN")
                info["calls"] = verify(extra)
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pricing_decision'").fetchone():
            info["pricing"] = rows("SELECT * FROM pricing_decision")
            info["pricing_stats"] = rows(
                "SELECT * FROM pricing_summary WHERE side=0 AND model IN (SELECT frozen FROM pricing_decision)")
        matrix = {}
        for r in con.execute("""
              SELECT m.model, m.split, m.net, m.annual, m.dd, m.sharpe, m.ew, m.matched,
                     s.net AS stressed, s.ew AS stressed_ew
                FROM matrix m JOIN matrix s ON m.model=s.model AND m.split=s.split
               WHERE m.cost=0.0025 AND s.cost=0.005 AND m.family!='ew'
               ORDER BY m.model, m.split"""):
            matrix.setdefault(r["model"], {})[r["split"]] = [
                round(n, 7) if n is not None else None for n in tuple(r)[2:]]
        if len(matrix) != info["search"]["models"] or any(len(s) != 3 for s in matrix.values()):
            raise ValueError("Incomplete matrix")
        info["matrix"] = matrix
        series = {}
        for r in con.execute("SELECT model,day,equity FROM nav WHERE split='review' AND cost=.0025 ORDER BY day"):
            series.setdefault(r["model"], []).append((r["day"], round(r["equity"]/1e6, 7)))
        days = [d for d, _ in next(iter(series.values()))]
        if any([d for d, _ in data] != days for data in series.values()):
            raise ValueError("Inconsistent NAV dates")
        info["days"] = days
        info["nav"] = {name: [v for _, v in data] for name, data in series.items()}
        return info


def render(db, output):
    if output.suffix.lower() != ".html":
        raise ValueError("Use a new .html file")
    data = json.dumps(snapshot(db), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    # A literal closing tag inside a database value must not terminate the data block.
    text = HTML.replace("__DATA__", data.replace("<", r"\u003c"))
    with output.open("x", encoding="utf-8") as f:
        f.write(text)


HTML = r"""<!doctype html>
<html lang="zh-Hans"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>港股策略研究 · QuantiT</title>
<style>
*{box-sizing:border-box}
:root{--ink:#162c37;--mute:#546970;--line:#dbe3e3;--teal:#006c63;--red:#aa3d23;--soft:#edf5f3}
body{margin:0;color:var(--ink);background:#f6f8f8;font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header{background:#122e38;color:#fff}main,.wrap{max-width:1232px;padding:0 26px;margin:auto}
.head,.bar,.filters,nav,footer{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.head,.bar,footer{justify-content:space-between}
.head{padding:20px 0 14px}.brand{color:#9edbc8;letter-spacing:1px;font-size:13px;font-weight:650}
.head small{color:#c9dedd;font-size:13px}h1{font-size:26px;letter-spacing:.04em;display:inline;margin:0 0 0 20px}
button,select,input{font:inherit;color:inherit;background:#fff;border:1px solid #cfdadb;padding:7px 12px;border-radius:7px;cursor:pointer}
input{cursor:text;min-width:130px}button:focus-visible,select:focus-visible,input:focus-visible,canvas:focus-visible{outline:3px solid #dd9b3b}
button:hover:not(:disabled){border-color:var(--teal)}button:disabled{opacity:.4;cursor:default}
nav{gap:25px}nav button{color:#c3d6da;border:0;border-bottom:3px solid transparent;background:none;border-radius:0;padding:9px 0 11px;font-weight:600}
nav button[aria-pressed=true],nav button:hover:not(:disabled){color:white;border-color:#72dfbd}
main{padding-top:24px;padding-bottom:35px}
h2,h3,p{margin:0}h2{font-size:20px;line-height:1.5}h3{font-size:16px}
p,.note,small,footer{color:var(--mute)}p{margin:5px 0 13px}small{font-size:12px}
.card,.pick{background:white;border:1px solid var(--line);border-radius:12px}.card{padding:19px 21px;margin-top:16px;min-width:0}
#picks{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.pick{padding:13px 16px;text-align:left;min-width:0}.pick[aria-pressed=true]{border-color:var(--teal);box-shadow:inset 0 0 0 1px var(--teal);background:#f1fbf7}
.pick strong{font-size:23px;letter-spacing:-.5px;line-height:1.8}.pick small{display:block;overflow-wrap:anywhere}
.badge{font-size:12px;color:#754c17;background:#f9efd9;border-radius:5px;padding:3px 8px;font-weight:600}
.columns{display:grid;grid-template-columns:minmax(0,1.8fr) minmax(340px,1fr);gap:14px}
#code{font-size:12px;overflow-wrap:anywhere;color:var(--mute);margin-top:3px}
#legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;margin-top:13px}
canvas{display:block;width:100%;height:265px;touch-action:pan-y}
#reason{padding:12px 14px;border-radius:6px;margin:13px 0;background:#fcf4e8;color:#784314}
dl{margin:0}dl div{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:6px 0;border-bottom:1px solid #edf0f1}dt{color:var(--mute)}dd{margin:0;text-align:right}
.scroll{overflow:auto;max-width:100%}table{width:100%;border-spacing:0;font-size:13px;white-space:nowrap}
th,td{border-bottom:1px solid #e3e9e9;padding:10px;text-align:right}
th{background:#f2f6f6;font-size:12px;color:#526770;font-weight:600}th:first-child,td:first-child{text-align:left}
td:first-child{font-weight:600}tr:hover td{background:#f7fafa}
th button{background:none;border:0;padding:0;border-radius:0;font-weight:inherit}
.filters{margin:14px 0;gap:8px}label{font-size:13px;color:var(--mute)}
.filters input{flex:1}.good{color:var(--teal)}.bad{color:var(--red)}
#grid td:first-child{white-space:normal;min-width:172px;max-width:250px;overflow-wrap:anywhere}
#grid small{display:block;font-weight:400}#grid tr.locked td{background:#eaf6f3}
#pager{margin-top:14px}footer{margin-top:25px;border-top:1px solid var(--line);padding-top:14px;font-size:12px;overflow-wrap:anywhere}
#risk{margin-top:12px}.tight{margin-bottom:0}.num{font-weight:600}
@media(max-width:900px){.columns{display:block}#picks{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:600px){
 main,.wrap{padding-left:14px;padding-right:14px}main{padding-top:17px}.head{gap:3px;padding:14px 0 5px}
 h1{font-size:20px;margin-left:12px}.head small{font-size:12px;width:100%}nav{justify-content:space-between;gap:6px}
 nav button{font-size:13px}h2{font-size:18px}.card{padding:14px 12px}#picks{gap:8px}.pick{padding:10px}.pick strong{font-size:20px}
 .pick .bar{gap:2px}.pick small{font-size:11px}.loss{display:block}.badge{padding:2px 6px}#legend{gap:5px 10px;font-size:12px}canvas{height:208px}
 select,button,input{padding:8px}.filters input{flex-basis:100%}th,td{padding:8px}#grid td:first-child{min-width:140px}
}
</style></head><body>
<header><div class="wrap"><div class="head"><div><span class="brand">QuantiT</span><h1>港股策略研究</h1></div><small id="release"></small></div>
<nav aria-label="研究视图"><button data-tab="overview" aria-pressed="true">冻结策略</button><button data-tab="matrix">正股矩阵</button><button data-tab="warrants">轮证检验</button></nav>
</div></header>
<main>
<section id="overview">
<div class="bar"><h2>四类策略的时间外复核</h2><span class="badge" id="decision"></span></div>
<p>按 2024 年验证成绩各冻结一项。下列为 2025 年起的累计净收益，单边成本 0.25%。选择策略可对比基准和检验条件。</p>
<div id="picks"></div>
<div class="columns">
<div class="card"><div class="bar"><h3 id="title"></h3><small>日收盘净值 · 初始值 1</small></div>
<div id="code"></div><div id="legend"></div>
<canvas id="plot" tabindex="0" aria-label="复核日净值比较，可按左右方向键查看各日数据"></canvas>
<small>移动指针、轻触图表或使用左右键查看逐日净值。两种等权基准重合时只画一条线。</small>
</div>
<div class="card"><h3 id="check"></h3><div id="reason"></div><dl id="stats"></dl></div>
</div>
<div class="card"><h3>杠杆压力测试</h3><p>按每日净收益放大，每增加一倍敞口另扣年化 5% 融资成本。损失触及本金时归零。这里只模拟敞口，未模拟追加保证金或轮证时间损耗。</p>
<div class="scroll" id="lever"></div><p id="risk" class="tight"></p></div>
</section>
<section id="matrix" hidden>
<div class="bar"><h2>正股测试矩阵</h2><span class="badge" id="count"></span></div>
<p id="searchNote"></p>
<div class="card">
<div class="filters">
<select id="split" aria-label="样本阶段"><option value="validation">验证 · 2024</option><option value="review">复核 · 2025 起</option><option value="train">训练诊断 · 2021–23</option></select>
<select id="family" aria-label="家族"></select>
<select id="h" aria-label="调仓周期"><option value="">全部周期</option><option value="5">5 日</option><option value="10">10 日</option><option value="20">20 日</option></select>
<select id="k" aria-label="持仓数量"><option value="">全部持仓</option><option value="5">前 5 名</option><option value="15">前 15 名</option></select>
<select id="gate" aria-label="仓位规则"></select>
<input id="keyword" type="search" placeholder="搜索因子、组合或策略 ID" aria-label="关键词">
<button id="clear">重置</button></div>
<p class="note">点击列名排序。绿色底纹标明预先冻结的组合。每段从 100 万港元独立起算，回撤按日收盘计算。主成本单边 0.25%，加压为 0.50%。各列收益均为累积值，年化列除外。</p>
<div class="scroll" id="grid"></div>
<div id="pager" class="bar"><small id="page"></small><div><button id="prev">上一页</button> <button id="next">下一页</button></div></div>
</div><p class="tight">同频等权使用相同股票池和调仓周期，匹配等权还采用相同仓位规则。训练段包含样本内拟合，复核全表仅作诊断，不用于再次选型。</p>
</section>
<section id="warrants" hidden>
<div id="callStudy" class="card" hidden>
<div class="bar"><h2>认购证 · 10 个交易日内灵活退出</h2><label>退出检验单边成本 <select id="callFee"><option value="150">1.5%</option><option value="300">3.0%</option><option value="50">0.5% · 仅港交所</option></select></label></div>
<p>每日收盘判断，触发后下一交易日卖出。较买价跌 15% 止损。收盘峰值曾涨 25% 后，从峰值回落 10% 触发移动止盈。未触发时最晚在 T+10 尝试退出，T 为买入日。停牌或无成交可能延迟卖出。仅探索，未增加杠杆。</p>
<div id="aaStudy">
<div class="bar"><h3>轮证 AA 主模拟回放 · 次日开盘执行</h3><label>AA 区间 <select id="aaPeriod"><option value="full">2026-06-01 至 12-17</option><option value="validation">2026-11-02 至 12-17</option></select></label></div>
<p id="aaNote"></p><div class="scroll" id="aaTable"></div>
<small>原 24 股，100 万港元，最多两仓。各组独立从空仓开始，退出节奏会改变可用仓位。期末持仓估值预扣退出费。组合包含沿用三日规则的认沽，回撤按日收盘计算。存续合约样本存在偏差。</small>
</div>
<h3>港交所月包 · 同一批认购信号，次日收盘执行</h3>
<p>截至 2026-12-11。三种规则统一留足 10 日及 3 日延迟窗口。以下为可重叠的单笔净收益均值，提前指原计划在 T+10 之前退出，平均持有日只计成功卖出的样本。</p>
<div class="scroll" id="callTable"></div>
<small>收盘价无法证明可成交。无成交顺延最多 3 日，仍无法退出按零回收压力计。下方固定期限对照另按各自到期窗口取样。</small>
</div>
<h2>正股排名能否迁移到轮证</h2>
<p>前 K 名配认购，后 K 名配认沽。两组样本分开检验，每笔信号等权且可能重叠，不能把单笔均值当作账户收益。正股列为相同实际持有窗口的方向毛收益，缺价时只统计可配对样本。</p>
<div class="filters">
<label>固定持有期对照 <select id="hold"><option value="1">1 日</option><option value="3" selected>3 日</option><option value="5">5 日</option></select></label>
<label>单边成本 <select id="fee"><option value="50">0.5%</option><option value="150" selected>1.5%</option><option value="300">3.0%</option></select></label>
<label>方向 <select id="side"><option value="0">全部</option><option value="1">认购</option><option value="-1">认沽</option></select></label></div>
<div class="card"><h3>港交所历史月包 · 次日收盘</h3><p id="hkNote"></p><div id="hk" class="scroll"></div></div>
<div class="card"><h3>原 24 股存续快照 · 次日开盘</h3><p>2026 年 6 月起，腾讯日线按开盘价近似。当时已到期合约缺失，存在幸存偏差。零成交退出顺延，已到退出日且无法退出按零回收。</p><div id="wheel" class="scroll"></div></div>
<div class="card" id="pricing" hidden><h3>同股同向选证 · 独立探索</h3><p id="priceNote"></p><div id="priceTable" class="scroll"></div></div>
<p class="tight">两组均缺历史盘口与整手深度。成交限制、剩余期限、隐含波动与时间损耗可能放大亏损。轮证不等于固定倍数的正股，实验不发出交易指令。</p>
</section>
<footer><span>仅供离线研究 · 数据可能修订，部分历史在过往研究中使用过。</span><span id="hash"></span></footer></main>
<script id="data" type="application/json">__DATA__</script>
<script>
'use strict'
const $=id=>document.getElementById(id), D=JSON.parse($('data').textContent)
const esc=x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const pct=n=>Number.isFinite(n)?(100*n).toFixed(2)+'%':'—', num=n=>Number.isFinite(n)?n.toFixed(3):'—'
const color=n=>'<span class="'+(n>0?'good':n<0?'bad':'')+'">'+pct(n)+'</span>'
const family={rule:'组合规则',ic:'秩 IC',ridge:'岭回归',tree:'提升树'}
const gate={full:'满仓',trend:'趋势减仓',policy:'政策减仓',mood:'情绪减仓'}
const words={momentum:'趋势',reversal:'反转',defense:'低风险',liquidity:'流动性',path:'价格路径',flow:'资金压力',relative:'相对强弱',fundamental:'基本面',price:'量价',fund:'含基本面',context:'含宏观情绪'}
const failures={validation:'验证未达门槛',profit:'复核未盈利',full:'未跑赢满仓等权',matched:'未跑赢匹配等权',y2025:'2025 年未跑赢基准',y2026:'2026 年未跑赢基准',costs:'双倍成本下未跑赢基准',drawdown:'回撤超过 25%',without_best:'剔除最佳月后未跑赢基准',significant:'校正后未达显著水平'}
const desc=id=>{
 const [s,h,k,g]=id.split(':'), [m,scope]=s.split('_'), f=scope?m:'rule'
 return {id,h,k,g,f,name:scope?family[f]+' · '+words[scope]:s.split('+').map(x=>words[x]).join(' + ')}
}
const table=(headers,rows)=>'<table><thead><tr>'+headers.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>'
const models=D.decisions, byId=new Map(models.map(r=>[r.model,r.family]))
$('release').textContent=D.meta.version+'   /   '+D.meta.currency+'   /   截至 '+D.meta.cutoff
$('hash').textContent='计划 '+D.meta.plan.slice(0,12)+' · 冻结 '+D.meta.lock_sha.slice(0,12)
$('decision').textContent=models.filter(m=>m.eligible).length+' / '+models.length+' 达到观察条件'
$('picks').innerHTML=models.map((r,i)=>'<button class="pick" data-index="'+i+'"><span class="bar"><b>'+family[r.family]+'</b><small>'+Number(r.passed)+'/10 项</small></span><strong>'+color(r.net)+'</strong><small>同频等权 '+pct(r.ew)+' <span class="loss">回撤 '+pct(r.dd)+'</span>'+'</small></button>').join('')
const canvas=$('plot')
let lines=[], cursor=-1
function draw(){
 const width=canvas.clientWidth,height=canvas.clientHeight,dpr=window.devicePixelRatio||1
 if(!width||!lines.length)return
 canvas.width=width*dpr; canvas.height=height*dpr
 const ctx=canvas.getContext('2d')
 ctx.scale(dpr,dpr);ctx.font='11px system-ui'
 const left=38,right=width-26,bottom=height-27,top=18
 const n=D.days.length,all=lines.flatMap(s=>s.y),lo=Math.floor(Math.min(...all,1)*10)/10,hi=Math.ceil(Math.max(...all,1.01)*10)/10
 const x=i=>left+i/(n-1)*(right-left), y=v=>bottom-(v-lo)/(hi-lo)*(bottom-top)
 function line(a,b,c,d,col){ctx.strokeStyle=col;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke()}
 ctx.fillStyle='#597077';ctx.textAlign='right'
 for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;line(left,y(v),right,y(v),'#e3ebeb');ctx.fillText(v.toFixed(2),left-7,y(v)+4)}
 ctx.textAlign='center'
 const ticks=width<460?3:5
 for(let i=0;i<ticks;i++){const j=Math.round(i*(n-1)/(ticks-1));ctx.fillText(D.days[j].slice(0,7),x(j),height-5)}
 const j=cursor<0?n-1:cursor
 line(x(j),top,x(j),bottom,'#afc0c2')
 for(const s of [...lines].reverse()){
  ctx.beginPath();s.y.forEach((v,i)=>ctx.lineTo(x(i),y(v)))
  ctx.strokeStyle=s.color;ctx.lineWidth=s.width;ctx.stroke()
  ctx.fillStyle=s.color;ctx.beginPath();ctx.arc(x(j),y(s.y[j]),3.5,0,Math.PI*2);ctx.fill()
 }
 $('legend').innerHTML='<b>'+esc(D.days[j])+'</b>'+lines.map(s=>'<span style="color:'+s.color+'">'+s.name+' <b>'+s.y[j].toFixed(3)+'</b></span>').join('')
}
function select(index){
 document.querySelectorAll('.pick').forEach((b,i)=>b.setAttribute('aria-pressed',i===index))
 const r=models[index],m=desc(r.model), ew='ew:'+m.h+':0:'
 $('title').textContent=m.name+' · '+m.h+' 日 · 前 '+m.k+' · '+gate[m.g]
 $('code').textContent=r.model
 $('check').textContent='通过 '+r.passed+' / 10 项检查'
 $('reason').textContent=r.failed?r.failed.split(',').map(k=>failures[k]).join('，')+'。':'达到研究观察条件，未自动晋级。'
 const stats=[['年化净收益',pct(r.annual)],['同仓位等权',pct(r.matched)],['2025 / 2026 超额',pct(r.active_2025)+' / '+pct(r.active_2026)],['双倍成本 / 等权',pct(r.stressed)+' / '+pct(r.stressed_ew)],['去掉 '+r.removed+' 后超额',pct(r.stripped)],['年化超额 95% 区间',pct(r.lo)+' 至 '+pct(r.hi)],['Holm 校正 p 值',num(r.holm)]]
 $('stats').innerHTML=stats.map(([a,b])=>'<div><dt>'+esc(a)+'</dt><dd>'+b+'</dd></div>').join('')
 $('lever').innerHTML=table(['每日敞口','累计净收益','最大回撤','最差单日'],D.leverage.filter(v=>v.model===r.model).map(v=>[Number(v.multiple)+' 倍',color(v.net),pct(v.dd),pct(v.worst_day)]))
 $('risk').textContent='组合下跌时，降低敞口可以限制后续损失，也可能错过反弹。超额区间采用日收益差的算术均值年化，按 20 日分块重采样 2,000 次。'
 lines=[{name:'策略',y:D.nav[r.model],color:'#006c63',width:2.1},{name:'满仓等权',y:D.nav[ew+'full'],color:'#9a610e',width:1.5}]
 if(m.g!=='full')lines.push({name:'匹配等权',y:D.nav[ew+m.g],color:'#6262ad',width:1.45})
 cursor=-1;draw()
}
$('picks').onclick=e=>{const b=e.target.closest('button');if(b)select(+b.dataset.index)}
canvas.onpointermove=canvas.onpointerdown=e=>{cursor=Math.min(D.days.length-1,Math.max(0,Math.round((e.offsetX-38)/(canvas.clientWidth-64)*(D.days.length-1))));draw()}
canvas.onpointerleave=()=>{cursor=-1;draw()}
canvas.onkeydown=e=>{
 if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();cursor=Math.max(0,Math.min(D.days.length-1,(cursor<0?D.days.length-1:cursor)+(e.key==='ArrowLeft'?-1:1)));draw()}
}
new ResizeObserver(draw).observe(canvas)
select(0)
const modelsAll=Object.keys(D.matrix).map(desc), filters=['family','gate','h','k','keyword','split']
for(const [key,label,options] of [['family','全部模型',family],['gate','全部仓位',gate]]){
 $(key).innerHTML='<option value="">'+label+'</option>'+Object.entries(options).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')
}
$('searchNote').textContent='按验证期冻结策略，不按复核重选。验证期全矩阵的最大日均超额经过共同分块重采样校正，p 值为 '+num(D.search.adjusted_p)+'。'
let page=0,order=-1,sign=-1
const limit=20
function matrix(){
 const key=$('keyword').value.trim().toLowerCase(),split=$('split').value
 const data=modelsAll.filter(r=>(!$('family').value||r.f===$('family').value)&&(!$('gate').value||r.g===$('gate').value)
  &&(!$('h').value||r.h===$('h').value)&&(!$('k').value||r.k===$('k').value)
  &&(r.id+' '+r.name+' '+family[r.f]+' '+gate[r.g]).toLowerCase().includes(key))
 if(order>=0)data.sort((a,b)=>sign*(D.matrix[a.id][split][order]-D.matrix[b.id][split][order]))
 const count=data.length, start=page*limit, end=Math.min(start+limit,count)
 $('count').textContent=count.toLocaleString()+' / '+modelsAll.length.toLocaleString()+' 个策略'
 $('prev').disabled=!page;$('next').disabled=end===count
 $('page').textContent=count?'第 '+(start+1)+'–'+end+' 项，共 '+count+' 项':'未找到匹配项，请调整筛选条件。'
 const headers=['净收益','年化','回撤','夏普','同频等权','匹配等权','加压净收益','加压等权'].map((h,i)=>'<button data-sort="'+i+'">'+h+(order===i?(sign>0?' ↑':' ↓'):' ↕')+'</button>')
 const body=data.slice(start,end).map(m=>[esc(m.name)+'<small>'+esc(m.id)+'</small>',esc(m.h)+' 日 · 前 '+esc(m.k),gate[m.g],...D.matrix[m.id][split].map((n,i)=>i===3?num(n):i===0||i===6?color(n):pct(n))])
 $('grid').innerHTML=table(['策略与编号','调仓与持仓','仓位',...headers],body)
 $('grid').querySelectorAll('tbody tr').forEach((r,i)=>r.classList.toggle('locked',byId.has(data[start+i].id)))
}
$('grid').onclick=e=>{const b=e.target.closest('button');if(b){const i=+b.dataset.sort;sign=i===order?-sign:-1;order=i;page=0;matrix()}}
$('clear').onclick=()=>{for(const key of filters)$(key).value=key==='split'?'validation':'';page=0;order=-1;matrix()}
for(const k of filters)$(k).oninput=()=>{page=0;if(k==='split')order=-1;matrix()}
$('prev').onclick=()=>{page--;matrix()}
$('next').onclick=()=>{page++;matrix()}
matrix()
if(D.calls){
 $('callStudy').hidden=false
 const names={call_flex10:'10 日内灵活退出',fixed3:'固定 3 日',call_fixed10:'固定 10 日'}
 const money=n=>Number(n).toLocaleString('zh-HK',{maximumFractionDigits:2,minimumFractionDigits:2})
 function compareCalls(){
  const bps=+$('callFee').value
  const rows=D.calls.aa.filter(x=>x.period===$('aaPeriod').value&&Math.round(x.cost*10000)===bps)
  $('aaStudy').hidden=!rows.length
  if(rows.length){
   const flex=rows.find(x=>x.policy==='call_flex10')
   const durations=flex.call_days.split('|').map(x=>x.split('x').join(' 日 × ')+' 笔').join('，')
   $('aaNote').textContent='灵活组认购实际持有 '+durations+'。止损 '+flex.stop+' 笔，移动止盈 '+flex.trail+' 笔，持至上限 '+flex.limit+' 笔。'
   $('aaTable').innerHTML=table(['退出规则','认购已平 / 未平','认购平均持有日','认购盈亏 HKD','组合盈亏 HKD','组合最大回撤'],rows.map(x=>[names[x.policy],x.call_closed+' / '+x.call_open,x.call_mean_days.toFixed(1),money(x.call_pnl),money(x.pnl),pct(x.dd)]))
  }
  const events=D.calls.hkex.filter(x=>x.cost_bps===bps)
  $('callTable').innerHTML=table(['模型','入场数','10 日内灵活','固定 3 日','固定 10 日','灵活组提前','平均持有日','零回收'],events.filter(x=>x.policy==='flex10').map(x=>{
   const control=k=>color(events.find(r=>r.model===x.model&&r.policy===k).mean_net)
   return [family[byId.get(x.model)],x.n,color(x.mean_net),control('fixed3'),control('fixed10'),pct(x.early/x.n),x.mean_exit_offset.toFixed(1),x.zero_recovery]
  }))
 }
 $('callFee').onchange=$('aaPeriod').onchange=compareCalls
 compareCalls()
}
const cov=D.coverage
$('hkNote').textContent='2026 年起，覆盖 '+cov.contracts.toLocaleString()+' 只合约，含 '+cov.delisted.toLocaleString()+' 只后来退市合约。退出最多顺延 3 日，仍无法退出按零回收。部分收盘价在当日高低价范围外。'
function transfer(){
 const h=+$('hold').value,fee=+$('fee').value,side=+$('side').value
 for(const hk of [true,false]){
  const rows=(hk?D.hkex:D.wheel).filter(r=>(r.h??r.hold)===h&&(hk?r.cost_bps:Math.round(r.cost*10000))===fee&&(!side||r.side===side))
  const headers=['冻结模型','方向','成交 / 到期窗口','覆盖率','平均净收益','中位净收益','胜率','正股毛收益','配对数','零回收']
  if(hk)headers.push('剔除最佳笔后','超区间进 / 出')
  $(hk?'hk':'wheel').innerHTML=table(headers,rows.map(r=>{
   const n=r.filled??r.n,total=r.eligible??r.mature
   return [family[byId.get(r.model)],r.side===1?'认购':'认沽',esc(n)+' / '+esc(total),pct(n/total),
    color(r.mean_net??r.avg),pct(r.median_net??r.median),pct(r.win_rate??r.win),pct(r.mean_stock??r.stock_avg),
    esc(r.stock_pairs??r.stock_n),esc(r.zero_recovery??r.unfilled),...(hk?[pct(r.without_best),esc(r.entry_outside)+' / '+esc(r.exit_outside)]:[])]
  }))
 }
}
for(const k of ['hold','fee','side'])$(k).onchange=transfer
transfer()
if(D.pricing){
 const r=D.pricing.find(x=>x.split==='review')
 $('pricing').hidden=false
 $('priceNote').textContent='固定正股和方向，至少两只合约可选。7–9 月验证冻结 '+r.frozen+'，10 月起复核 '+r.groups.toLocaleString()+' 组，'+(r.passed?'通过':'未通过')+'全部观察条件。固定持 3 日，比较当日成交额最高的合约。保守情景按买入日高价和卖出日低价加压，收取单边 1.5%。本表不随上方筛选变化。'
 const scenarios={net_50:'0.5%',net_150:'1.5%',net_300:'3.0%',extreme_150:'保守情景'}
 $('priceTable').innerHTML=table(['阶段','单边成本','平均净收益','最活跃合约','配对差','去最佳组后差'],['validation','review'].flatMap(s=>D.pricing_stats.filter(x=>x.split===s).map(x=>[s==='review'?'复核':'验证',scenarios[x.scenario],color(x.mean_net),pct(x.mean_active),color(x.mean_delta),pct(x.without_best)])))
}
for(const b of document.querySelectorAll('nav button')){
 b.onclick=()=>{
  for(const item of document.querySelectorAll('nav button'))item.setAttribute('aria-pressed',b===item)
  for(const s of document.querySelectorAll('main section'))s.hidden=s.id!==b.dataset.tab
  draw()
 }
}
</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    opt = parser.parse_args()
    render(opt.db.expanduser(), opt.output.expanduser())


if __name__ == "__main__":
    main()
