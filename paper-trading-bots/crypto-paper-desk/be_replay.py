# Replay actual baseline paper trades (runs 18+) with/without a breakeven stop after +X% (paper analysis only)
import json,glob,sys
SL=0.01;FEE=0.10
def sim(ticks,entry,size,be=None,stop=0.25,tp=2.0,trail=0.40):
    tokens=(size-FEE)/entry; held=tokens; cash=-size; hi=entry; tp_done=False; armed=False
    for t in ticks:
        p=t['p']; hi=max(hi,p)
        if be and p>=entry*(1+be): armed=True
        floor=entry*(1-stop)
        if armed: floor=max(floor,entry*1.0)
        if tp_done: floor=max(floor,hi*(1-trail))
        if not tp_done and p>=entry*tp:
            q=held*0.5; cash+=q*p*(1-SL)-FEE; held-=q; tp_done=True; continue
        if p<=floor:
            cash+=held*p*(1-SL)-FEE; return round(cash,3),t['ct'],'stop/be/trail'
    return round(cash+held*ticks[-1]['p']*(1-SL)-FEE,3),ticks[-1]['ct'] if ticks else '','UNRESOLVED(open at last tick)'
for run in sorted(glob.glob('runs/run*-2026*'),key=lambda r:int(r.split('run')[-1].split('-')[0])):
    n=int(run.split('runs/run')[1].split('-')[0])
    if n<int(sys.argv[1] if len(sys.argv)>1 else 18): continue
    try: tr=[json.loads(l) for l in open(run+'/paper_trades.jsonl')]
    except (FileNotFoundError,NotADirectoryError): continue
    try: P=[json.loads(l) for l in open(run+'/prices.jsonl')]
    except FileNotFoundError: continue
    for b in [x for x in tr if x['side']=='buy']:
        s=[x for x in tr if x['side']=='sell' and x['mint']==b['mint'] and x['ts_ct']>b['ts_ct']]
        end=s[-1]['ts_ct'][11:19] if s else '99'
        tk=[p for p in P if p['m']==b['mint'] and p['ct']>b['ts_ct'][11:19]]
        if not tk: print(run,b['symbol'],'no ticks');continue
        # entry price in file includes 1% slip; ticks are raw
        e=b['price']
        mfe=max(p['p'] for p in tk if p['ct']<=end)/e-1 if any(p['ct']<=end for p in tk) else None
        actual=sum(x.get('net_usd',0) for x in s)-b['usd']
        out=[f"{run.split('/')[1][:5]} {b['symbol']:12s} actual {actual:+.2f} mfe {mfe:+.0%}" if mfe is not None else b['symbol']]
        for be in (None,0.30,0.50):
            r=sim(tk,e,b['usd'],be); out.append(f"be{be}:{r[0]:+.2f}@{r[1]}")
        print(' | '.join(out))
