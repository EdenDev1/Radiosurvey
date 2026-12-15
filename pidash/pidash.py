#!/usr/bin/env python3
"""pidash - framebuffer dashboard + touch power button + radiosurvey view for a 480x320 SPI screen."""
import os, sys, time, math, socket, subprocess, glob, threading, json, urllib.request
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont
try: import numpy as np
except Exception: np = None
try:
    from evdev import InputDevice, ecodes, list_devices
except Exception:
    InputDevice = None

BG=(14,17,22); ACCENT=(0,200,170); ACCENT2=(90,160,255)
TEXT=(235,238,242); MUTED=(140,148,160); WARN=(255,170,60); HOT=(255,80,80)
CYAN=(0,229,255); GREEN=(57,255,136); PANEL=(22,27,35); RING=(30,58,66)
HOLD_SECONDS=float(os.environ.get("HOLD_SECONDS","3"))
NO_POWEROFF=os.environ.get("NO_POWEROFF")=="1"
TOUCH_DEBUG=os.environ.get("TOUCH_DEBUG")=="1"
SWAP=os.environ.get("SWAP","0")=="1"
INVX=os.environ.get("INVX","0")=="1"
INVY=os.environ.get("INVY","0")=="1"
RADIO_API=os.environ.get("RADIO_API","http://127.0.0.1:5000/api/state")

def load_font(sz,bold=True):
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
              else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
        if os.path.exists(p): return ImageFont.truetype(p,sz)
    return ImageFont.load_default()
F_HUGE=load_font(64); F_MED=load_font(22); F_SM=load_font(16); F_LBL=load_font(13); F_AP=load_font(20)
F_TILE=load_font(26); F_XS=load_font(11); F_ROW=load_font(13,bold=False)

def find_fb():
    if os.environ.get("FBDEV"):
        return (os.environ["FBDEV"],int(os.environ.get("FB_W",480)),
                int(os.environ.get("FB_H",320)),int(os.environ.get("FB_BPP",16)),
                int(os.environ.get("FB_STRIDE",0)) or None)
    best=None
    for d in sorted(glob.glob("/sys/class/graphics/fb*")):
        try:
            w,h=[int(x) for x in open(d+"/virtual_size").read().strip().split(",")]
            bpp=int(open(d+"/bits_per_pixel").read().strip())
        except Exception: continue
        try: stride=int(open(d+"/stride").read().strip())
        except Exception: stride=w*bpp//8
        if w*h>800*600: continue
        cand=("/dev/"+os.path.basename(d),w,h,bpp,stride)
        if best is None or w*h<best[1]*best[2]: best=cand
    return best

class Touch:
    def __init__(self):
        self.down=False; self.x=0; self.y=0; self.raw=(0,0)
        self.wake=threading.Event(); self.dev=None; self.ax=self.ay=None
    def find_dev(self):
        if InputDevice is None: return False
        for path in list_devices():
            try: dev=InputDevice(path)
            except Exception: continue
            abs_=dev.capabilities().get(ecodes.EV_ABS,[])
            codes=[c for c,_ in abs_] if abs_ else []
            if ecodes.ABS_X in codes or ecodes.ABS_MT_POSITION_X in codes:
                self.dev=dev; info={c:i for c,i in abs_}
                self.ax=info.get(ecodes.ABS_X) or info.get(ecodes.ABS_MT_POSITION_X)
                self.ay=info.get(ecodes.ABS_Y) or info.get(ecodes.ABS_MT_POSITION_Y)
                return True
        return False
    def map(self,rx,ry,W,H):
        def nz(v,info):
            if not info or info.max==info.min: return 0.5
            return (v-info.min)/(info.max-info.min)
        nx=nz(rx,self.ax); ny=nz(ry,self.ay)
        if SWAP: nx,ny=ny,nx
        if INVX: nx=1-nx
        if INVY: ny=1-ny
        return int(nx*W), int(ny*H)
    def loop(self,W,H):
        d=self.dev; rx=self.ax.value if self.ax else 0; ry=self.ay.value if self.ay else 0
        for e in d.read_loop():
            if e.type==ecodes.EV_ABS:
                if e.code in (ecodes.ABS_X,ecodes.ABS_MT_POSITION_X): rx=e.value
                elif e.code in (ecodes.ABS_Y,ecodes.ABS_MT_POSITION_Y): ry=e.value
            elif e.type==ecodes.EV_KEY and e.code==ecodes.BTN_TOUCH:
                self.down=bool(e.value)
            if e.type==ecodes.EV_SYN:
                self.raw=(rx,ry); self.x,self.y=self.map(rx,ry,W,H); self.wake.set()
    def start(self,W,H):
        if self.find_dev():
            if os.environ.get('NOGRAB')!='1':
                try:
                    self.dev.grab(); print('touch: grabbed (desktop will ignore it)')
                except Exception as e: print('grab failed:',e)
            threading.Thread(target=self.loop,args=(W,H),daemon=True).start(); return True
        return False

def get_ip():
    try:
        o=subprocess.check_output(["hostname","-I"],text=True).strip(); return o.split()[0] if o else "no net"
    except Exception: return "?"
_p={}
def cpu_percent():
    try:
        v=list(map(int,open("/proc/stat").readline().split()[1:])); idle=v[3]+v[4]; total=sum(v)
        pi,pt=_p.get("idle",idle),_p.get("total",total); _p["idle"],_p["total"]=idle,total; dt=total-pt
        return 0.0 if dt<=0 else max(0,min(100,100*(1-(idle-pi)/dt)))
    except Exception: return 0.0
def cpu_temp():
    try: return int(open("/sys/class/thermal/thermal_zone0/temp").read())/1000.0
    except Exception: return None
def mem():
    try:
        info={}
        for line in open("/proc/meminfo"):
            k,val=line.split(":"); info[k]=int(val.strip().split()[0])
        total=info["MemTotal"]; avail=info.get("MemAvailable",info["MemFree"]); return 100*(total-avail)/total
    except Exception: return 0
def disk():
    try:
        s=os.statvfs("/"); total=s.f_blocks*s.f_frsize; free=s.f_bavail*s.f_frsize; return 100*(total-free)/total
    except Exception: return 0
def uptime():
    try:
        up=float(open("/proc/uptime").read().split()[0]); d,r=divmod(int(up),86400); h,r=divmod(r,3600); m,_=divmod(r,60)
        return f"{d}d {h}h {m}m" if d else f"{h}h {m}m"
    except Exception: return "?"
def load_avg():
    try: return os.getloadavg()[0]
    except Exception: return 0.0
def tcol(t):
    if t is None: return MUTED
    return HOT if t>=75 else WARN if t>=62 else ACCENT

# ---------- radiosurvey data (read from the web dashboard's API, not the DB directly,
# so this root-run script never touches survey.db's file permissions) ----------
class RadioFeed:
    def __init__(self):
        self.data=None; self.ok=False; self.active=threading.Event()
        threading.Thread(target=self.loop,daemon=True).start()
    def loop(self):
        while True:
            self.active.wait()
            try:
                with urllib.request.urlopen(RADIO_API,timeout=1.5) as r: self.data=json.load(r); self.ok=True
            except Exception: self.ok=False
            time.sleep(2)
FEED=None

def mix(c,k,bg=BG): return tuple(int(bg[i]+(c[i]-bg[i])*k) for i in range(3))
def fit(d,text,font,maxw):
    if d.textlength(text,font=font)<=maxw: return text
    while text and d.textlength(text+"…",font=font)>maxw: text=text[:-1]
    return text+"…"

BTNS={}
def draw_button(d,box,label,col_bg,icon=None):
    x0,y0,x1,y1=box
    d.rounded_rectangle(box,radius=10,fill=col_bg)
    gx,gy=x0+26,(y0+y1)//2
    if icon=="radio":
        d.ellipse([gx-3,gy-3,gx+3,gy+3],fill=CYAN)
        for r in (8,13):
            d.arc([gx-r,gy-r,gx+r,gy+r],start=300,end=60,fill=CYAN,width=2)
            d.arc([gx-r,gy-r,gx+r,gy+r],start=120,end=240,fill=CYAN,width=2)
    d.text((gx+20,gy-9),label,font=F_SM,fill=TEXT)

def render(W,H,touch=None,hold_progress=0.0):
    img=Image.new("RGB",(W,H),BG); d=ImageDraw.Draw(img); now=datetime.now()
    BTNS.clear()
    d.text((14,8),socket.gethostname(),font=F_MED,fill=ACCENT)
    ip=get_ip(); d.text((W-14-d.textlength(ip,font=F_SM),14),ip,font=F_SM,fill=ACCENT2)
    d.line([14,38,W-14,38],fill=(40,46,56),width=2)
    clk=now.strftime("%I:%M").lstrip("0"); ap=now.strftime("%p")
    cw=d.textlength(clk,font=F_HUGE); apw=d.textlength(ap,font=F_AP); total=cw+8+apw; x0=(W-total)//2
    d.text((x0,44),clk,font=F_HUGE,fill=TEXT); d.text((x0+cw+8,44+34),ap,font=F_AP,fill=MUTED)
    dt=now.strftime("%A  %d %b %Y"); d.text(((W-d.textlength(dt,font=F_SM))//2,116),dt,font=F_SM,fill=MUTED)
    t=cpu_temp()
    cpu=cpu_percent()
    _p['ema']=cpu if 'ema' not in _p else 0.5*_p['ema']+0.5*cpu
    cpu=_p['ema']
    rows=[("CPU",f"{cpu:3.0f}%",cpu,ACCENT),
          ("TEMP",(f"{t:4.1f}°" if t is not None else " n/a"),(t or 0)/85*100,tcol(t)),
          ("RAM",f"{mem():3.0f}%",mem(),ACCENT2),
          ("DISK",f"{disk():3.0f}%",disk(),ACCENT2)]
    row_w=320; rx0=(W-row_w)//2; lab_w=44; val_w=46
    bx0=rx0+lab_w+8; bx1=rx0+row_w-val_w-8
    y=142
    for lab,val,pct,col in rows:
        d.text((rx0,y),lab,font=F_LBL,fill=MUTED)
        d.text((rx0+row_w-d.textlength(val,font=F_SM),y-1),val,font=F_SM,fill=TEXT)
        d.rounded_rectangle([bx0,y+2,bx1,y+11],radius=4,fill=(40,46,56))
        fw=int((bx1-bx0)*max(0,min(100,pct))/100)
        if fw>6: d.rounded_rectangle([bx0,y+2,bx0+fw,y+11],radius=4,fill=col)
        y+=26
    d.text((14,y+4),f"load {load_avg():.2f}  up {uptime()}",font=F_LBL,fill=MUTED)

    # RADIO button (bottom-left) - tap to open the radiosurvey view
    bw,bh=132,44; by1=H-12; by0=by1-bh
    BTNS["radio"]=(14,by0,14+bw,by1)
    draw_button(d,BTNS["radio"],"RADIO",(20,40,48),icon="radio")

    # HOLD power button (bottom-right)
    bx1=W-14; bx0=bx1-bw; BTNS["power"]=(bx0,by0,bx1,by1)
    arming=hold_progress>0
    d.rounded_rectangle([bx0,by0,bx1,by1],radius=10,fill=((60,26,26) if arming else (34,40,50)))
    if arming:
        fw=int(bw*min(1.0,hold_progress)); d.rounded_rectangle([bx0,by0,bx0+fw,by1],radius=10,fill=HOT)
    gx,gy=bx0+26,(by0+by1)//2; r=12; ring=TEXT
    d.arc([gx-r,gy-r,gx+r,gy+r],start=300,end=240,fill=ring,width=3)
    d.line([gx,gy-r-2,gx,gy+2],fill=ring,width=3)
    d.text((gx+20,gy-9),("HOLD" if not arming else "…"),font=F_SM,fill=ring)
    if arming: d.text((bx0,by0-18),"release to cancel",font=F_LBL,fill=HOT)
    debug_overlay(d,H,touch)
    return img

def debug_overlay(d,H,touch):
    if TOUCH_DEBUG and touch is not None:
        d.line([touch.x-12,touch.y,touch.x+12,touch.y],fill=(255,0,0),width=2)
        d.line([touch.x,touch.y-12,touch.x,touch.y+12],fill=(255,0,0),width=2)
        d.text((10,H-16),f"raw{touch.raw} -> {touch.x},{touch.y}",font=F_LBL,fill=(255,80,80))

_sweep=[0.0]
def render_radio(W,H,touch=None):
    img=Image.new("RGB",(W,H),BG); d=ImageDraw.Draw(img); now=datetime.now()
    BTNS.clear()
    data=FEED.data if FEED else None
    ok=FEED.ok if FEED else False

    # header: BACK button, title, status, clock
    BTNS["back"]=(8,4,92,34)
    d.rounded_rectangle(BTNS["back"],radius=8,fill=(34,40,50))
    d.text((20,11),"‹ BACK",font=F_LBL,fill=TEXT)
    d.text((104,9),"RADIOSURVEY",font=F_SM,fill=CYAN)
    if not ok: st,sc=("OFFLINE",HOT) if data is not None or FEED.active.is_set() else ("…",MUTED)
    elif data["scanner_age"] is not None and data["scanner_age"]<30: st,sc="LIVE",GREEN
    else: st,sc="IDLE",WARN
    clk=now.strftime("%H:%M:%S"); cw=d.textlength(clk,font=F_LBL)
    d.text((W-12-cw,12),clk,font=F_LBL,fill=MUTED)
    sw=d.textlength(st,font=F_LBL); sx=W-12-cw-14-sw
    d.text((sx,12),st,font=F_LBL,fill=sc)
    blink=(int(time.time()*2)%2==0) or st!="LIVE"
    if blink: d.ellipse([sx-14,14,sx-5,23],fill=sc)
    d.line([8,40,W-8,40],fill=(40,46,56),width=2)

    # stat tiles
    stats=(data or {}).get("stats",{})
    tiles=[("BLE",stats.get("ble_now","–"),CYAN),("WI-FI",stats.get("wifi_now","–"),WARN),
           ("NEW",stats.get("new_today","–"),GREEN),("TOTAL",stats.get("total","–"),ACCENT2)]
    tw=(W-16-3*6)//4
    for i,(lab,val,col) in enumerate(tiles):
        x0=8+i*(tw+6); box=[x0,46,x0+tw,96]
        d.rounded_rectangle(box,radius=6,fill=PANEL)
        d.line([x0+6,46,x0+tw-6,46],fill=col,width=2)
        d.text((x0+10,50),str(val),font=F_TILE,fill=col)
        d.text((x0+10,81),lab,font=F_XS,fill=MUTED)

    # mini radar: closer to centre = stronger signal, bearing is cosmetic
    R=98; cx,cy=8+R+4,104+R+6
    for i in range(1,5):
        r=R*i//4; d.ellipse([cx-r,cy-r,cx+r,cy+r],outline=RING,width=1)
    d.line([cx-R,cy,cx+R,cy],fill=RING); d.line([cx,cy-R,cx,cy+R],fill=RING)
    _sweep[0]=(_sweep[0]+18)%360; sw_a=_sweep[0]
    for i in range(10,0,-1):   # fading trail, oldest first
        d.pieslice([cx-R,cy-R,cx+R,cy+R],start=sw_a-i*5,end=sw_a-(i-1)*5,fill=mix(CYAN,0.32*(1-i/11)))
    a=math.radians(sw_a); d.line([cx,cy,cx+R*math.cos(a),cy+R*math.sin(a)],fill=CYAN,width=2)
    for b in (data or {}).get("radar",[]):
        rssi=b.get("rssi") if b.get("rssi") is not None else -100
        dist=min(1,max(0.08,(-rssi-30)/70))
        ang=math.radians(b["angle"]); x=cx+R*dist*math.cos(ang); y=cy+R*dist*math.sin(ang)
        since=(sw_a-b["angle"]+360)%360; k=max(0.3,1-since/300)
        col=WARN if b["kind"]=="wifi" else GREEN if b.get("is_new") else CYAN
        rr=4 if b["kind"]=="wifi" else 3
        if k>0.7: d.ellipse([x-rr-3,y-rr-3,x+rr+3,y+rr+3],fill=mix(col,0.25))
        d.ellipse([x-rr,y-rr,x+rr,y+rr],fill=mix(col,k))
    d.text((cx+4,cy-R+2),"-100",font=F_XS,fill=MUTED); d.text((cx+4,cy+2),"-30",font=F_XS,fill=MUTED)

    # nearby list
    lx0=224; lx1=W-8
    d.text((lx0,104),"NEARBY",font=F_XS,fill=MUTED)
    devs=(data or {}).get("devices",[])
    if not devs:
        d.text((lx0,126),"waiting for data…" if not ok or data is None else "nothing heard yet",font=F_ROW,fill=MUTED)
    y=122
    for dev in devs[:7]:
        kind=dev["kind"]; col=WARN if kind=="wifi" else CYAN
        tag="WIFI" if kind=="wifi" else "BLE"
        d.rounded_rectangle([lx0,y+2,lx0+36,y+17],radius=3,outline=col,width=1)
        d.text((lx0+18-d.textlength(tag,font=F_XS)/2,y+4),tag,font=F_XS,fill=col)
        label=dev.get("name") or dev.get("vendor") or dev.get("addr_type") or dev["address"]
        tcolr=GREEN if dev.get("is_new") else TEXT
        rssi=dev.get("rssi"); rtxt=str(rssi) if rssi is not None else ""
        # signal bars
        lvl=0 if rssi is None else 5 if rssi>-50 else 4 if rssi>-60 else 3 if rssi>-70 else 2 if rssi>-80 else 1
        bxr=lx1;
        for i in range(5,0,-1):
            h=i*3+1; bx=bxr-(6-i)*5
            d.rectangle([bx,y+17-h,bx+2,y+17],fill=(GREEN if i<=lvl else (30,50,56)))
        rw=d.textlength(rtxt,font=F_XS); d.text((bxr-28-rw,y+5),rtxt,font=F_XS,fill=MUTED)
        d.text((lx0+44,y+3),fit(d,label,F_ROW,bxr-28-rw-6-(lx0+44)),font=F_ROW,fill=tcolr)
        y+=26
    debug_overlay(d,H,touch)
    return img

def to_rgb565(img,stride):
    W,H=img.size
    if np is not None:
        a=np.frombuffer(img.tobytes(),dtype=np.uint8).reshape(H,W,3).astype(np.uint16)
        r=a[:,:,0]; g=a[:,:,1]; b=a[:,:,2]; v=((r&0xF8)<<8)|((g&0xFC)<<3)|(b>>3)
        out=np.zeros((H,W,2),dtype=np.uint8); out[:,:,0]=v&0xFF; out[:,:,1]=(v>>8)&0xFF
        if stride==W*2: return out.tobytes()
        padded=np.zeros((H,stride),dtype=np.uint8); padded[:,:W*2]=out.reshape(H,W*2); return padded.tobytes()
    raw=img.tobytes(); o=bytearray(stride*H)
    for row in range(H):
        bi=row*W*3; bo=row*stride
        for x in range(W):
            i=bi+x*3; v=((raw[i]&0xF8)<<8)|((raw[i+1]&0xFC)<<3)|(raw[i+2]>>3)
            o[bo+x*2]=v&0xFF; o[bo+x*2+1]=(v>>8)&0xFF
    return bytes(o)

def inside(btn,x,y): return btn and btn[0]<=x<=btn[2] and btn[1]<=y<=btn[3]
def hit(x,y):
    for name,b in BTNS.items():
        if inside(b,x,y): return name
    return None
def do_poweroff():
    if NO_POWEROFF: print(">>> POWEROFF triggered (NO_POWEROFF=1, not shutting down)"); return
    try:
        for b in glob.glob("/sys/class/backlight/*/brightness"):
            try: open(b,"w").write("0")
            except Exception: pass
        fb=find_fb()
        if fb:
            fp,W,H,bpp,st=fb; st=st or W*bpp//8
            open(fp,"wb").write(bytes(st*H))
    except Exception: pass
    subprocess.call(["systemctl","poweroff"])

def main():
    global FEED
    FEED=RadioFeed()
    if os.environ.get("SAVE_PNG"):
        W,H=480,320
        if os.environ.get("VIEW")=="radio":
            FEED.active.set(); time.sleep(1.0)
            for _ in range(int(os.environ.get("FRAMES","3"))): img=render_radio(W,H)
        else: img=render(W,H,None,float(os.environ.get("PROG","0")))
        img.save(os.environ["SAVE_PNG"]); print("saved"); return
    fb=find_fb()
    if not fb: print("No small framebuffer (ls /dev/fb*)"); sys.exit(1)
    path,W,H,bpp,stride=fb; stride=stride or W*bpp//8
    print(f"pidash: {path} {W}x{H} {bpp}bpp stride={stride}")
    tch=Touch(); ok=tch.start(W,H)
    print("touch:", (tch.dev.path+" ("+tch.dev.name+")") if ok else "NONE FOUND")
    mode="home"; hold_start=None; was_down=False; press_btn=None
    while True:
        prog=0.0
        down=ok and tch.down
        if down and not was_down:               # finger just touched
            press_btn=hit(tch.x,tch.y)
        if was_down and not down:               # finger just lifted -> tap
            if press_btn=="radio": mode="radio"; FEED.active.set()
            elif press_btn=="back": mode="home"; FEED.active.clear()
            press_btn=None
        was_down=down
        if mode=="home" and down and press_btn=="power" and inside(BTNS.get("power"),tch.x,tch.y):
            if hold_start is None: hold_start=time.time()
            prog=(time.time()-hold_start)/HOLD_SECONDS
            if prog>=1.0:
                open(path,"wb").write(to_rgb565(render(W,H,tch,1.0),stride))
                do_poweroff(); hold_start=None; time.sleep(2); continue
        else: hold_start=None
        img=render(W,H,tch,prog) if mode=="home" else render_radio(W,H,tch)
        try: open(path,"wb").write(to_rgb565(img,stride))
        except Exception as e: print("write failed:",e); sys.exit(1)
        tch.wake.clear()
        if mode=="radio": wait=0.2                       # ~5 fps for the radar sweep
        elif hold_start is not None or TOUCH_DEBUG: wait=0.08
        else: wait=2.0
        tch.wake.wait(timeout=wait)

if __name__=="__main__": main()