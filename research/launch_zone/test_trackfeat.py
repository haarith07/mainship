import numpy as np
from trackfeat import analyse, alert_line
rng=np.random.default_rng(0);fps=30
def mk(path,cls,size,flap=0,n=90,conf=.7,noise=.5):
    tr=[]
    for i in range(n):
        x,y=path(i/fps); w=size*(1+flap*np.sin(2*np.pi*6*i/fps)); h=size*.5
        tr.append(dict(f=i,x=x+rng.normal(0,noise),y=y+rng.normal(0,noise),w=w,h=h,cls=cls,conf=conf))
    return tr
cases={
 "shahed straight":mk(lambda t:(100+120*t,300-10*t),2,14),
 "quad hover":mk(lambda t:(400+2*np.sin(t),200+1.5*np.cos(t)),0,20),
 "fpv erratic":mk(lambda t:(300+150*np.sin(2.3*t),300+120*np.sin(3.1*t)),1,12),
 "bird":mk(lambda t:(200+60*t+20*np.sin(3*t),250+15*np.sin(2*t)),0,16,flap=.35,conf=.4),
 "glimpse (4 frames)":mk(lambda t:(10,10),3,8,n=4),
}
for k,v in cases.items():
    a=analyse(v,fps);print(f"{k:20s} -> {a['pattern']:22s} confirmed={a['confirmed']}  type={a['type']}  flap={a['flap']} straight={a['straightness']}")
    print("   ",alert_line(1,a))
