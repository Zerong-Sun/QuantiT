import requests,json
from concurrent.futures import ThreadPoolExecutor
names=json.load(open('universe.json'))
def get(t):
 for i in range(3):
  try:
   d=requests.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk'+t+',day,2026-08-01,2026-12-17,120,',timeout=8).json()['data']['hk'+t]['day']
   return t,d
  except Exception:pass
 print('missing',t)
 return t,[]
with ThreadPoolExecutor(7) as pool:
 d=dict(pool.map(get,names))
open('bars.json','w').write(json.dumps(d,ensure_ascii=False))
for t,v in d.items():
 for x in v[-2:]:
  if len(x)>6:print(t,x[0],str(x[6])[:120])
