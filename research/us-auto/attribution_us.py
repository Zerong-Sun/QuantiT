from model_us import BASELINE,TEST,ROOT,evaluate,history,panel,pd,replace
from risk_us import focus

if __name__ == "__main__":
    p = focus(panel(history()),6)
    rows=[]
    for label,mode,h,vol in [
        ("original","trend",5,True),
        ("size","trend",5,False),
        ("duration","trend",10,False),
        ("confirmation","trend6",10,False),
    ]:
        cfg=replace(BASELINE,entry=mode,hold=h,vol=vol,size=0 if vol else .05,slots=3,exit="atr_only")
        rows.append(dict(step=label,**evaluate(p,cfg,TEST)[0]))
    x=pd.DataFrame(rows)
    x.to_csv(ROOT/"attribution.csv",index=False)
    print(x.round(3).to_string(index=False))
