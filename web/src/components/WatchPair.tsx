import { useState } from "react";
import type { TrendSelectionItem } from "./TrendLinePanel";

const names = {polyreg:"多项式", savgol:"因果 SG", ema:"EMA", sma:"SMA"};
type Kind = keyof typeof names;
type Line = {kind: Kind; window: number; degree: number};
const limits = {polyreg:[8,200], savgol:[5,101], ema:[2,250], sma:[2,250]};
const fitted = (kind: Kind) => kind === "polyreg" || kind === "savgol";
const encode = (l: Line) => [l.kind, l.window, fitted(l.kind) ? l.degree : 0].join("_");
const label = (l: Line) => names[l.kind] + " " + l.window + (fitted(l.kind) ? "/阶" + l.degree : "");
const standard: Record<string, string> = {
  pair_polyreg_60_2_savgol_41_2: "poly",
  pair_polyreg_40_2_savgol_21_3: "short",
  pair_ema_30_0_ema_8_0: "ema",
  pair_sma_200_0_sma_50_0: "sma",
};

export function parsePair(key: string): Line[] {
  if (!/^pair(_(polyreg|savgol|ema|sma)_[1-9]\d{0,2}_[0-5]){2}$/.test(key)) return [];
  const parts = key.split("_");
  return [1,4].map(i => ({kind:parts[i] as Kind, window:Number(parts[i+1]), degree:Number(parts[i+2])}));
}

export function deskSelection(key: string): TrendSelectionItem[] {
  return parsePair(key).map(({kind, window, degree}): TrendSelectionItem => {
    if (kind === "savgol") return {id:kind, params:{window, degree, causal:1}};
    if (kind === "polyreg") return {id:kind, params:{window, degree}};
    return {id:kind, params:{fast:window, single:1}};
  });
}

export function pairLabel(key: string) {
  return parsePair(key).map(label).join(" + ");
}

function validate(a: Line, b: Line) {
  for (const {kind, window, degree} of [a,b]) {
    const [min,max] = limits[kind];
    if (!Number.isInteger(window) || window < min || window > max) return names[kind] + " 窗口须为 " + min + " 至 " + max + " 的整数";
    if (kind === "savgol" && window % 2 === 0) return "因果 SG 需要奇数窗口";
    if (fitted(kind) && (!Number.isInteger(degree) || degree < 1 || degree > 5 || degree >= window)) return "阶数须为 1 至 5 的整数，并小于窗口";
  }
  if (encode(a) === encode(b) || (fitted(a.kind) && fitted(b.kind) && a.window === b.window && a.degree === b.degree))
    return "两条线计算结果相同，请调整参数";
  return "";
}

export const storageKey = "quantit.watch.pairs.v1";
export function savedPairs(): string[] {
  try {
    const values: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    if (!Array.isArray(values)) return [];
    return values.filter(key => {
      if (typeof key !== "string") return false;
      const [a,b] = parsePair(key);
      return a && b && !validate(a,b) && key === "pair_"+encode(a)+"_"+encode(b);
    }).slice(0,8);
  } catch { return []; }
}

function LineEditor({title, value, edit}: {title:string; value:Line; edit:(next:Line) => void}) {
  const [min,max] = limits[value.kind];
  return <div className="line-editor">
    <strong>{title}</strong>
    <select aria-label={title+"类型"} value={value.kind} onChange={e => {
      const kind = e.target.value as Kind;
      edit({kind,window:({polyreg:40,savgol:21,ema:8,sma:50})[kind],degree:kind === "savgol" ? 3 : 2});
    }}>{Object.entries(names).map(([key,name]) => <option key={key} value={key}>{name}</option>)}</select>
    <label>窗口 <input type="number" aria-label={title+"窗口"} min={min} max={max} step={value.kind === "savgol" ? 2 : 1}
      value={value.window || ""} onChange={e => edit({...value,window:Number(e.target.value)})}/></label>
    {fitted(value.kind) && <label>阶数 <input type="number" aria-label={title+"阶数"} min={1} max={5}
      value={value.degree || ""} onChange={e => edit({...value,degree:Number(e.target.value)})}/></label>}
  </div>;
}

export function WatchPair({add, busy}: {add:(key:string) => void; busy:boolean}) {
  const [a,setA] = useState<Line>({kind:"polyreg", window:40, degree:2});
  const [b,setB] = useState<Line>({kind:"savgol", window:21, degree:3});
  const error = validate(a,b);
  const key = "pair_"+encode(a)+"_"+encode(b);
  return <details className="pair-builder">
    <summary>自定义趋势线组合</summary>
    <div className="pair-lines">
      <LineEditor title="基准线 A" value={a} edit={setA}/>
      <LineEditor title="比较线 B" value={b} edit={setB}/>
    </div>
    <p className="hint">差值 =（比较线 B − 基准线 A）÷ 收盘价。交换两条线会改变信号方向。自定义组合保存在本浏览器，手动刷新时计算。</p>
    {error && <p role="alert">{error}</p>}
    <button disabled={!!error || busy} onClick={() => add(standard[key] ?? key)}>加入并刷新</button>
  </details>;
}
