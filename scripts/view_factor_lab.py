"""Build a self-contained local comparison from the monthly research results."""
import json
import pandas as pd
from scripts.prepare_factor_lab import ROOT


def main():
    out = ROOT/"results"
    data = pd.read_csv(out/"monthly.csv")
    data = data[data.name != "reversal"]
    etfs = pd.read_csv(out/"sector_etfs.csv").rename(columns={"strategy":"name"})
    etfs["venue"] = "etf"
    frame = pd.concat([data,etfs],ignore_index=True)
    columns = ["month","name","net","stress","turnover"]
    groups = {k:json.loads(g[columns].to_json(orient="records",double_precision=10))
              for k,g in frame.groupby("venue")}
    target = out/"comparison.html"
    target.write_text(HTML.replace("__DATA__",json.dumps(groups,allow_nan=False)),encoding="utf-8")
    print(target)


HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>QuantiT · 月频因子复核</title>
<style>
body{background:#f1f4f2;font:15px/1.55 system-ui;color:#19392e;margin:0}main{margin:auto;max-width:1060px;padding:4vw}
h1{font-size:clamp(24px,4vw,36px);margin:8px 0}small,p{color:#50685e}section{background:white;border:1px solid #d6e1dc;padding:18px;border-radius:14px;margin:18px 0}
select{padding:9px;background:white;border:1px solid #bacfc6;border-radius:7px;color:inherit;font:inherit;max-width:100%}
nav{display:flex;gap:10px;flex-wrap:wrap;align-items:center}svg{width:100%;display:block;margin-top:8px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{text-align:right;border-bottom:1px solid #e6ede9;padding:10px}td:first-child,th:first-child{text-align:left}
tr[aria-selected=true]{background:#def1e6}tbody tr{cursor:pointer}button{background:none;border:0;color:#105e47;font:inherit;cursor:pointer}
#legend{font-size:18px}#notes{max-width:850px}#caption{font-size:13px}
</style><main>
<small>QUANTIT　/　因子实验　·　2026-12-15</small><h1>策略和等权组合，谁在什么阶段领先？</h1>
<p>点击表格中的方法切换净值曲线。每个区间从 100 开始，按月复利。完整区间和近期区间共用同一条持仓历史。</p>
<nav><select id="market" aria-label="样本"><option value="us">美股个股</option><option value="hk">港股个股</option><option value="cn">A 股个股</option><option value="industry">美国 49 行业</option><option value="etf">美国行业 ETF</option></select>
<select id="period" aria-label="时间"><option value="2024">2024 年起</option><option value="2020">2020 年起</option><option value="2026">2026 年内</option><option value="12">最近 12 个月</option></select>
<label><input type="checkbox" id="stress"> 双倍交易成本</label></nav>
<section><div id="legend"></div><svg viewBox="0 0 940 310" role="img" aria-label="所选策略与同池等权净值对比"></svg><p id="caption"></p></section>
<section style="overflow:auto"><table><thead><tr><th>选择方法</th><th>累计收益</th><th>相对等权</th><th>年化收益</th><th>月末最大回撤</th><th>月均双边换手</th></tr></thead><tbody></tbody></table></section>
<p id="notes">三地个股使用当前可得股票池，存在幸存者和选样偏差。美国 49 行业是学术组合，无法原样成交。行业 ETF 为独立检验，SPY 仅作额外对照。相对等权是累计收益之差。未计税务、汇兑、冲击成本与精确手数。月度回撤不含月内跌幅。结果仅供研究。</p>
</main><script>
const data=__DATA__, names={equal:"同池等权",mom:"12−1 动量",residual:"残差动量",ff3:"三因子残差动量",defensive:"低波动与低贝塔",balanced:"动量＋残差动量＋低波动",ridge:"岭回归",tree:"LightGBM",blend:"岭回归与树模型平均排名",tree_no_buffer:"LightGBM 无持有缓冲",SPY:"SPY"};
const $=x=>document.querySelector(x),pct=x=>(100*x).toFixed(2)+"%",fmt=x=>x.toFixed(1);
let active="residual";
function render(){
const v=$("#market").value,p=$("#period").value,rows=data[v],rate=$("#stress").checked?"stress":"net";
const runs=[...new Set(rows.map(r=>r.name))].map(name=>{
let r=rows.filter(x=>x.name===name);r=p==="12"?r.slice(-12):r.filter(x=>x.month>=p);
let line=[100],peak=100,dd=0;for(let a of r){const x=line.at(-1)*(1+a[rate]);line.push(x);peak=Math.max(peak,x);dd=Math.min(dd,x/peak-1)}
return {name,r,line,dd,cum:line.at(-1)/100-1,vol:r.reduce((s,x)=>s+x.turnover,0)/r.length}});
const b=runs.find(x=>x.name==="equal"),a=runs.find(x=>x.name===active)||b;
const pts=[...a.line,...b.line],lo=Math.floor(Math.min(...pts)/10)*10,hi=Math.ceil(Math.max(...pts)/10)*10;
const x=i=>64+i*848/a.r.length,y=n=>266-240*(n-lo)/(hi-lo);
let chart="";for(let i=0;i<5;i++){let n=lo+(hi-lo)*i/4;chart+='<path d="M64 '+y(n)+'H912" stroke="#dde7e3"/><text x="4" y="'+(y(n)+5)+'" fill="#60766f">'+fmt(n)+'</text>'}
for(const [s,c] of [[b,"#ae7130"],[a,"#087559"]])chart+='<polyline fill="none" stroke="'+c+'" stroke-width="3" points="'+s.line.map((n,i)=>x(i)+","+y(n)).join(" ")+'"/>';
for(let i=0;i<=4;i++){let j=Math.round((a.r.length-1)*i/4);chart+='<text x="'+x(j+1)+'" y="296" text-anchor="middle" fill="#60766f">'+a.r[j].month+'</text>'}
$("svg").innerHTML=chart;
$("#legend").innerHTML='<b style="color:#087559">'+names[a.name]+"　"+fmt(a.line.at(-1))+'</b>　<span style="color:#995c20">同池等权　'+fmt(b.line.at(-1))+'</span>';
$("#caption").textContent=a.r[0].month+" 至 "+a.r.at(-1).month+"　·　"+a.r.length+" 个月　·　单边成本 "+pct(({hk:.0025,cn:.002}[v]||.001)*(rate==="net"?1:2));
$("tbody").innerHTML=runs.sort((l,r)=>r.cum-l.cum).map(s=>'<tr aria-selected="'+(s===a)+'" data-key="'+s.name+'"><td><button>'+names[s.name]+'</button></td><td>'+pct(s.cum)+'</td><td>'+((s.cum-b.cum)*100).toFixed(2)+' 个百分点</td><td>'+(s.r.length<12?"—":pct((1+s.cum)**(12/s.r.length)-1))+'</td><td>'+pct(s.dd)+'</td><td>'+pct(s.vol)+'</td></tr>').join("");
}
$("tbody").onclick=e=>{active=e.target.closest("tr").dataset.key;render()};
$("nav").onchange=e=>{if(e.target.id==="market")active=({us:"residual",cn:"residual",hk:"balanced",industry:"residual",etf:"ff3"})[e.target.value];render()};render();
</script></html>"""


if __name__ == "__main__":
    main()
