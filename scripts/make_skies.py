import cv2, numpy as np, os
root='rastergator/static/assets/skies'
def fbm(h,w,seed):
    r=np.random.default_rng(seed); out=np.zeros((h,w),np.float32); amp=1.0; tot=0
    for i,size in enumerate([320,180,90,40,16]):
        small=r.random((max(2,h//size+2),max(2,w//size+2))).astype(np.float32)
        n=cv2.resize(small,(w,h),interpolation=cv2.INTER_CUBIC); n=(n-n.min())/(n.max()-n.min()+1e-6)
        out+=n*amp; tot+=amp; amp*=0.52
    out/=tot
    return (out-out.mean())/(out.std()+1e-6)
def make(w,h,top,bottom,sun,seed,cov=0.58,soft=1.0):
    y=np.linspace(0,1,h,dtype=np.float32)[:,None,None]; top=np.array(top,np.float32)[::-1]; bottom=np.array(bottom,np.float32)[::-1]
    img=np.broadcast_to(top*(1-y**0.78)+bottom*(y**0.78),(h,w,3)).copy()
    Y,X=np.mgrid[0:h,0:w].astype(np.float32); sx,sy=sun
    d=np.sqrt(((X-sx)/w)**2+((Y-sy)/h)**2); img+=np.exp(-(d/0.32)**2)[...,None]*np.array([85,125,150],np.float32)*0.45
    n=fbm(h,w,seed); n2=fbm(h,w,seed+7)
    xx=np.linspace(-1,1,w,dtype=np.float32)[None,:]; yy=np.linspace(0,1,h,dtype=np.float32)[:,None]
    env=np.exp(-((yy-0.34)/0.27)**2)*(0.72+0.28*np.cos(xx*1.3+0.4))
    field=np.clip(n*0.16+env*0.62+ (n2*0.04),0,1)
    dens=np.clip((field-cov+0.32)*3.1,0,1); dens=cv2.GaussianBlur(dens,(0,0),4)*soft; dens=np.clip(dens,0,1)
    # puffy shading
    thick=cv2.GaussianBlur(dens,(0,0),9); rim=np.clip(1.05-abs(thick-dens)*2.4,0,1)
    shade=np.clip(0.86+0.18*rim-0.14*thick,0.68,1.0)
    ccol=np.stack([255*shade,251*shade,247*shade],2)
    img=img*(1-dens[...,None]*0.93)+ccol*dens[...,None]*0.93
    return np.clip(img,0,255).astype(np.uint8)
for name,top,bot,sun,seed,cov in [('azure_drift.jpg',(10,87,215),(150,211,248),(0.74,0.14),11,0.42),('golden_calm.jpg',(40,104,192),(250,199,140),(0.26,0.2),23,0.5),('pastel_dawn.jpg',(90,76,176),(255,186,184),(0.55,0.24),37,0.48)]:
    cv2.imwrite(os.path.join(root,name),make(1600,1000,top,bot,sun,seed,cov),[cv2.IMWRITE_JPEG_QUALITY,94])
print('skies done')
