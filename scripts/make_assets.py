import cv2, numpy as np, os
rng=np.random.default_rng(20261218)
root='rastergator/static/assets'

def smooth_noise(h,w,scale,seed):
    r=np.random.default_rng(seed); small=r.random((max(2,h//scale),max(2,w//scale))).astype(np.float32)
    return cv2.resize(small,(w,h),interpolation=cv2.INTER_CUBIC)

def make_sky(w,h,top,bottom,sun,seed,cloud_amount=1.0):
    y=np.linspace(0,1,h,dtype=np.float32)[:,None,None]
    img=np.zeros((h,w,3),np.float32)
    top=np.array(top,np.float32)[::-1]; bottom=np.array(bottom,np.float32)[::-1]
    img[:]=top*(1-y**0.8)+bottom*(y**0.8)
    # warm glow near sun
    Y,X=np.mgrid[0:h,0:w].astype(np.float32); sx,sy=sun
    d=np.sqrt(((X-sx)/w)**2+((Y-sy)/h)**2)
    glow=np.exp(-(d/0.38)**2)[...,None]; img+=glow*np.array([70,115,140],np.float32)*0.55
    # clouds via multi-octave noise, thresholded, concentrated in mid/lower sky
    yy=np.linspace(0,1,h,dtype=np.float32)[:,None]
    env=np.exp(-((yy-0.42)/0.26)**2)*(0.55+0.45*np.sin(np.linspace(0,np.pi,w,dtype=np.float32))[None,:])
    n=smooth_noise(h,w,size:=180,seed)*0.55+smooth_noise(h,w,70,seed+1)*0.28+smooth_noise(h,w,28,seed+2)*0.12+smooth_noise(h,w,11,seed+3)*0.05
    n=cv2.GaussianBlur(n,(0,0),6)
    dens=np.clip((n*env-0.33)*3.4,0,1)**1.25*cloud_amount
    dens=cv2.GaussianBlur(dens,(0,0),3)
    # cloud shading: brighter on top/left, soft grey-blue undersides
    shade=np.clip(0.82+ (cv2.GaussianBlur(dens,(0,0),14)-dens)*1.6,0.62,1.0)
    ccol=np.stack([255*shade, 247*shade, 242*shade],2)
    img=img*(1-dens[...,None]*0.92)+ccol*dens[...,None]*0.92
    img=np.clip(img,0,255).astype(np.uint8)
    return img
specs=[('azure_drift.jpg',(18,92,214),(142,206,247),(0.72,0.12),11,1.0),('golden_calm.jpg',(45,106,186),(250,203,146),(0.28,0.2),23,0.85),('pastel_dawn.jpg',(92,74,170),(255,190,186),(0.55,0.23),37,0.8)]
for name,top,bot,sun,seed,amt in specs:
    im=make_sky(1600,1000,top,bot,sun,seed,amt)
    cv2.imwrite(os.path.join(root,'skies',name),im,[cv2.IMWRITE_JPEG_QUALITY,94])

# synthetic demo landscape
W,H=1600,1067
sky=make_sky(W,H,(14,92,208),(158,216,246),(0.75,0.16),7,1.0).astype(np.float32)
img=sky.copy()
Y,X=np.mgrid[0:H,0:W].astype(np.float32)
# sun disc
cv2.circle(img,(int(.76*W),int(.19*H)),42,(255,250,232),-1,cv2.LINE_AA)
# distant mountains (3 layers)
def ridge(base,amp,seed,color,blur=0):
    r=np.random.default_rng(seed); xs=np.linspace(0,1,24); ys=r.normal(0,1,24)
    ys=cv2.GaussianBlur(ys.reshape(1,-1),(0,0),1.0).ravel(); ys=(ys-ys.min())/(ys.max()-ys.min()+1e-6)
    yy=base-amp*ys; pts=np.vstack([np.linspace(0,W,24),yy*H]).T.astype(np.int32); pts=np.vstack([[0,H],[W,H],pts[::-1]]).astype(np.int32)
    return pts
for base,amp,seed,col in [(0.60,0.16,3,(110,124,160)),(0.66,0.11,8,(64,104,142)),(0.72,0.08,15,(44,82,104))]:
    cv2.fillPoly(img,[ridge(base,amp,seed,col)],col[::-1],cv2.LINE_AA)
# lake
lake_mask=(Y/H>0.72+0.015*np.sin(X/160.0))&(Y/H<0.86)
img[lake_mask]=img[lake_mask]*0.45+np.array([180,130,70],np.float32)*0.55
for k in range(18):
    yy=int((0.735+rng.random()*0.115)*H); x0=int(rng.random()*W); ln=int((40+rng.random()*200)); cv2.line(img,(x0,yy),(min(W-1,x0+ln),yy),(235,215,170) if k%3 else (80,145,200),1,cv2.LINE_AA)
# meadow foreground hills
for base,amp,seed,col in [(0.84,0.035,21,(42,120,148)),(0.91,0.03,28,(52,160,86)),(0.97,0.02,35,(96,190,62))]:
    cv2.fillPoly(img,[ridge(base,amp,seed,col)],col[::-1],cv2.LINE_AA)
# trees
def tree(cx,cy,s,col):
    cv2.rectangle(img,(int(cx-5*s),int(cy)),(int(cx+5*s),int(cy+70*s)),(42,58,70),-1,cv2.LINE_AA)
    for i,(dx,dy,r) in enumerate([(0,-70,58),(-38,-42,44),(40,-38,46),(-18,-108,40),(22,-116,38)]):
        cv2.circle(img,(int(cx+dx*s),int(cy+(dy-20)*s)),int(r*s),tuple(int(c*0.82+ (i%2)*18) for c in col[::-1]),-1,cv2.LINE_AA)
for cx,cy,s,col in [(250,760,1.7,(34,128,74)),(360,800,1.05,(48,152,72)),(1340,760,1.5,(38,134,76)),(1460,805,0.95,(56,160,80))]: tree(cx,cy,s,col)
# kites drifting above the valley (bright fabric diamonds with ribbon tails)
def kite(cx, cy, w, h, c_main, c_accent, tail_dx=-60, tail_len=190):
    cx, cy, w, h = int(cx), int(cy), int(w), int(h)
    # ribbon tail with little bows
    pts = []
    for i in range(13):
        t = i / 12.0
        pts.append((int(cx + tail_dx * t + 18 * np.sin(t * 7.5)), int(cy + h + tail_len * t)))
    for i in range(len(pts) - 1):
        cv2.line(img, pts[i], pts[i + 1], c_accent[::-1], 3, cv2.LINE_AA)
    for i in (3, 6, 9, 11):
        px, py = pts[i]
        cv2.ellipse(img, (px, py), (13, 6), -22, 0, 360, c_main[::-1], -1, cv2.LINE_AA)
    # sail: diamond with four shaded panels
    top, right, bottom, left = (cx, cy - h), (cx + w, cy - int(h * 0.12)), (cx, cy + h), (cx - w, cy - int(h * 0.12))
    center = (cx, cy)
    for tri, col in [((top, center, left), c_main), ((top, center, right), c_accent),
                     ((bottom, center, left), c_accent), ((bottom, center, right), c_main)]:
        cv2.fillPoly(img, [np.array(tri, np.int32)], col[::-1], cv2.LINE_AA)
    cv2.polylines(img, [np.array([top, right, bottom, left], np.int32)], True, (250, 250, 252), 4, cv2.LINE_AA)
    cv2.line(img, top, bottom, (250, 250, 252), 3, cv2.LINE_AA)
    cv2.line(img, left, right, (250, 250, 252), 3, cv2.LINE_AA)
kite(0.47 * W, 0.29 * H, 96, 122, (250, 120, 66), (255, 208, 72), tail_dx=-54, tail_len=210)
kite(0.87 * W, 0.37 * H, 62, 80, (72, 210, 170), (255, 146, 96), tail_dx=36, tail_len=150)

# birds + grain/vignette
for bx,by in [(540,190),(575,175),(610,195),(1140,150)]:
    cv2.ellipse(img,(bx,by),(10,4),-15,200,340,(35,45,75),2,cv2.LINE_AA)
v=np.clip(1-0.35*(((X/W-.5)*1.5)**2+((Y/H-.5)*1.2)**2),0.55,1.0)[...,None]
img=np.clip(img*v + rng.normal(0,1.1,img.shape),0,255).astype(np.uint8)
cv2.imwrite(os.path.join(root,'demo','demo_valley.jpg'),img,[cv2.IMWRITE_JPEG_QUALITY,93])
print('assets created')
