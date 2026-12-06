import numpy as np, matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from origin import TYPES, CAMS, fly, observe, estimate, triangulate, zone_polygon, in_zone
plt.rcParams.update({"font.family":"DejaVu Sans","font.size":9})
rng=np.random.default_rng(11)
fig,axs=plt.subplots(2,2,figsize=(10,10),facecolor="#f3f1eb")
for ax,kind in zip(axs.flat,TYPES):
    while True:
        t,P,L=fly(kind,rng);obs=observe(P,kind,rng);e=estimate(t,obs,kind)
        if e is not None: break
    ax.set_facecolor("#f3f1eb")
    Z=zone_polygon(e)/1000;ax.fill(Z[:,0],Z[:,1],color="#4d6bff",alpha=.15,lw=0);ax.plot(*np.vstack([Z,Z[:1]]).T,color="#4d6bff",lw=1)
    ax.plot(P[:,0]/1000,P[:,1]/1000,color="#151515",lw=1,ls="--",label="true path (unknown to us)")
    tri=np.array([triangulate(r) for r in obs if len(r)>=2])
    ax.plot(tri[:,0]/1000,tri[:,1]/1000,".",color="#e05252",ms=2,label="triangulated track")
    ax.plot(*L[:2]/1000,"*",color="#151515",ms=14,label="true launch point")
    ax.plot(*e["likely"]/1000,"x",color="#4d6bff",ms=10,mew=2,label="most likely launch")
    ax.plot(CAMS[:,0]/1000,CAMS[:,1]/1000,"^",color="#2e8c58",ms=6,label="cameras")
    ok=in_zone(e,L)[0]
    ax.set_title(f"{TYPES[kind]['label']} — launch {'INSIDE' if ok else 'OUTSIDE'} predicted zone",loc="left",fontsize=11)
    ax.set_aspect("equal");ax.grid(color="#d8d4ca",lw=.5);ax.set_xlabel("km east");ax.set_ylabel("km north")
    for s in ax.spines.values(): s.set_color("#d8d4ca")
axs[0,0].legend(loc="lower left",fontsize=8,frameon=False)
fig.suptitle("mainship launch-zone estimator · simulated flights · angles-only cameras",x=.06,ha="left",fontsize=13)
fig.tight_layout();fig.savefig("origin_examples.png",dpi=130,facecolor="#f3f1eb")
