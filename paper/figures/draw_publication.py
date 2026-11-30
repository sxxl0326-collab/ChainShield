"""Redraw the five supplied reference compositions. SVG sources retain editable labels.
Run with Python, numpy, Pillow, pymupdf and typst. Font overrides: CHAINSHIELD_FONT_DIR.
reference_symbols.json contains the editable geometric icons for these diagrams.
"""
from pathlib import Path
from html import escape
import json, math, tempfile, os
import numpy as np
import pymupdf as fitz
import typst
from matplotlib import font_manager
from PIL import Image, ImageFont

OUT = Path(__file__).resolve().parent
RESULTS = OUT.parents[1]/'experiment'/'results'
ART = json.loads((OUT/'reference_symbols.json').read_text('utf8'))
N='#293C55'; T='#258580'; RED='#B94F4F'; TEAL='#359CA5'; GR='#39744F'; BLACK='#182531'
FAMILIES={'n':'Arial Narrow','s':'Arial','t':'Times New Roman','h':'Franklin Gothic Demi Cond','i':'Times New Roman'}
def fontpath(f,b):
    fonts=Path(os.environ.get('CHAINSHIELD_FONT_DIR','C:/Windows/Fonts'))
    names={'n':('ARIALN.TTF','ARIALNB.TTF'),'s':('arial.ttf','arialbd.ttf'),'t':('times.ttf','timesbd.ttf'),'h':('FRADMCN.TTF','FRADMCN.TTF'),'i':('timesi.ttf','timesbi.ttf')}
    path=fonts/names[f][int(b)]
    return str(path) if path.exists() else font_manager.findfont(font_manager.FontProperties(family=FAMILIES[f],weight='bold' if b else 'normal'))
FONTS={(f,b):fitz.Font(fontfile=fontpath(f,b)) for f in FAMILIES for b in (0,1)}
def data(file):return json.loads((RESULTS/file).read_text())
def rgb(s): return tuple(int(s[i:i+2],16)/255 for i in (1,3,5))
class Plate:
    W=1376
    def __init__(self,h):
        self.h=h; self.art=[];self.txt=[];self.pdftext=[]
        self.defs=[];self.ids=set();self.rotated=set()
        for name,c,d in [('blue','#E8F4FC','#CBDFF5'),('cyan','#F3FCFD','#DFEFF4'),('cream','#FFF7DC','#F9E9BD'),('green','#EFF6EC','#DCEBDD'),('paper','#FFFFFF','#F5F2EA'),('red','#FFF6F3','#F7DEDF'),('gold','#FFECC0','#E2B65F'),('navy','#36516D','#223950'),('panel','#EDF5F5','#E3EEEF'),('purple','#F3F3FC','#DFDFEF')]:
            self.defs.append(f'<linearGradient id="{name}" x2="100%" y2="100%"><stop stop-color="{c}"/><stop offset="1" stop-color="{d}"/></linearGradient>')
    def paint(self,c):return 'url(#'+c[1:]+')' if c.startswith('@') else c
    def rect(self,x,y,w,h,fill='white',ec=N,r=5,sw=1.4,dash=''):
        self.art.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{self.paint(fill)}" stroke="{ec}" stroke-width="{sw}" stroke-dasharray="{dash or "none"}"/>')
    def path(self,d,c=N,sw=2,fill='none',dash='',arrow=False):
        marker=''
        if arrow:
            ident='arr'+c.strip('#')
            if ident not in self.ids:
                self.ids.add(ident);self.defs.append(f'<marker id="{ident}" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="13" markerHeight="13" orient="auto"><path d="M0,0 L10,5 L0,10 Z" fill="{c}"/></marker>')
            marker=f' marker-end="url(#{ident})"'
        self.art.append(f'<path d="{d}" fill="{self.paint(fill)}" stroke="{c}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="{dash or "none"}"{marker}/>')
    def line(self,x,y,u,v,c=N,sw=2,dash='',arrow=False):
        self.path(f'M{x} {y} L{u} {v}',c,sw,dash=dash,arrow=arrow)
    def circle(self,x,y,r,fc,ec=N,sw=1.5):
        self.art.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fc}" stroke="{ec}" stroke-width="{sw}"/>')
    def text(self,x,y,txt,size=21,b=False,c=BLACK,anchor='start',f='n',limit=None):
        # y is a baseline, shared exactly by the editable SVG and the typeset PDF.
        size=max(size, self.W * 6.10 / 345.83) if not getattr(self,"in_formula",False) else size
        font=FONTS[f,int(b)]
        width=font.text_length(txt,fontsize=size)
        if limit and width>limit: size*=limit/width;width=limit
        style=' font-style="italic"' if f=='i' else ''
        svg_weight=400 if f=='h' else 700 if b else 400
        self.txt.append(f'<text{style} x="{x}" y="{y}" font-family="{FAMILIES[f]}" font-size="{size}" font-weight="{svg_weight}" fill="{c}" text-anchor="{anchor}">{escape(txt)}</text>')
        left=x-({'start':0,'middle':.5,'end':1}[anchor])*width
        self.pdftext.append((left,y,txt,size,f,int(b),c))
    def center(self,x,y,txt,size=21,**kw):self.text(x,y,txt,size,anchor='middle',**kw)
    def vertical(self,x,y,label,size=24):
        width=FONTS['n',0].text_length(label,fontsize=size)
        self.text(x,y+width/2,label,size)
        self.txt[-1]=self.txt[-1].replace('<text ',f'<text transform="rotate(-90 {x} {y+width/2})" ',1)
        self.rotated.add(len(self.pdftext)-1)
    def mathline(self,x,y,parts,size):
        self.in_formula=True
        size=max(size,24.4)
        widths=[FONTS['s',0].text_length(s,fontsize=size*(.81 if sub else 1)) for s,sub in parts]
        x-=sum(widths)/2
        for (s,sub),w in zip(parts,widths):
            self.text(x,y+(size*.20 if sub else 0),s,size*(.81 if sub else 1),f='s')
            x+=w
        self.in_formula=False
    def lines(self,x,y,lines,size=20,step=23,**kw):
        for i,l in enumerate(lines):self.text(x,y+i*step,l,size,**kw)
    def icon(self,name,x,y,w,h=None):
        iw,ih,contents=ART[name];h=w*ih/iw if h is None else h
        ident='icon'+name
        if ident not in self.ids:
            self.ids.add(ident);self.defs.append(f'<g id="{ident}">{contents}</g>')
        self.art.append(f'<use xlink:href="#{ident}" transform="translate({x},{y}) scale({w/iw},{h/ih})"/>')
    def export(self,name):
        def svg(layer):
            return f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{self.W}" height="{self.h}" viewBox="0 0 {self.W} {self.h}"><defs>{"".join(self.defs)}</defs>{"".join(layer)}</svg>'
        (OUT/(name+'.svg')).write_text(svg(self.art+self.txt),'utf8')
        with tempfile.TemporaryDirectory() as temp:
            temp=Path(temp);(temp/'plate.svg').write_text(svg(self.art),'utf8')
            (temp/'plate.typ').write_text(f'#set page(width: 352pt, height: {352*self.h/self.W}pt, margin: 0pt)\n#place(top+left,image("plate.svg",width:352pt))','utf8')
            raw=typst.compile(str(temp/'plate.typ'),root=str(temp),pdf_tags=False)
        doc=fitz.open(stream=raw,filetype='pdf'); page=doc[0]; k=352/self.W
        for idx,(x,y,s,size,f,b,c) in enumerate(self.pdftext):
            fn='plate'+f+str(b)
            page.insert_text((x*k,y*k),s,fontsize=size*k,fontname=fn,fontfile=fontpath(f,b),color=rgb(c),rotate=90 if idx in self.rotated else 0,overlay=True)
        doc.subset_fonts();doc.save(OUT/(name+'.pdf'),garbage=4,deflate=True)
        page.get_pixmap(matrix=fitz.Matrix(3.6,3.6),alpha=False).save(OUT/(name+'.png'));doc.close()


def system():
    # Coordinates follow the supplied 2752 x 1536 plate. The title band is removed on export.
    p = Plate(1298)
    p.W = 2752
    ink, navy, aqua = '#080D10', '#293E59', '#359EAA'
    red, green = '#BD6266', '#365E46'
    for name, edge, light, mid in [
        ('sky', '#CBE3FA', '#E4F1FD', '#D1E7FC'),
        ('ice', '#E8F6FB', '#FAFDFE', '#F0FAFD'),
        ('butter', '#FAEBC4', '#FFFAE5', '#FFF1C9'),
        ('mint', '#DCEBDD', '#F0F8EE', '#E2F1E5'),
        ('pale', '#E7EFE7', '#F4F8F1', '#EAF1EA'),
        ('hex', '#BEDADF', '#DDEEEE', '#CBE4E5'),
        ('rose', '#FAE2E2', '#FFF4F1', '#FCEAEA'),
        ('violet', '#DADEEF', '#F0F0F9', '#E1E3F1'),
        ('deep', '#233A55', '#365270', '#2B425E'),
        ('forest', '#315740', '#456E50', '#3A6148')]:
        p.defs.append(f'<radialGradient id="map-{name}" cx="32%" cy="28%" r="92%"><stop stop-color="{light}"/><stop offset=".67" stop-color="{mid}"/><stop offset="1" stop-color="{edge}"/></radialGradient>')

    def card(x,y,w,h,tone,border,rad=18,v=2.4):
        p.rect(x,y,w,h,'@map-'+tone,border,rad,v)
    def head(x,y,s,size=47,limit=None,col=ink):
        p.center(x,y,s,size,b=True,c=col,f='h',limit=limit)
    def body(x,y,s,size=40,limit=None):
        p.center(x,y,s,size,c=ink,limit=limit)
    def stroke(d,col,width=12):
        p.path(d,col,width)
    def arrow(d,x,y,angle,col,width=12,head_length=36,head_width=38):
        # Stop the shaft at the base of the separately drawn triangular head.
        stroke(d,col,width)
        p.art.append(f'<path d="M0 0 L{-head_length} {-head_width/2} L{-head_length} {head_width/2} Z" transform="translate({x} {y}) rotate({angle})" fill="{col}"/>')
    def formula(x,y,parts,size=41):
        # Editable italic symbols, with real subscript positioning.
        p.in_formula=True
        size=max(size,48.6)
        w=[FONTS['i',1].text_length(a,fontsize=size*(.80 if down else 1)) for a,down in parts]
        xx=x-sum(w)/2
        for (s,down),ww in zip(parts,w):
            p.text(xx,y+(size*.20 if down else 0),s,size*(.80 if down else 1),True,c=ink,f='i');xx+=ww

        p.in_formula=False

    # Background boundaries and the substrate shared by policy, registry, ledger and verifier.
    p.rect(72,294,473,807,'@map-ice','#9DC7DD',30,2.8,'15 12')
    p.path('M674 294 H2233 Q2251 294 2251 313 V647 Q2251 667 2232 667 H1641 Q1622 667 1622 686 V1124 Q1622 1143 1604 1143 H675 Q654 1143 654 1123 V315 Q654 294 674 294Z','#9DC4E1',2.7,'@map-sky')
    head(310,267,'USER AND PROPOSER',51)
    head(1460,267,'ChainShield CORE VERIFICATION',53)

    # Broad teal flow, with the same diagonal hand-off as the original plate.
    arrow('M513 480 H662',692,480,0,aqua,14,37,42)
    arrow('M260 594 V757',260,790,90,aqua,13,37,40)
    arrow('M696 524 L382 766',354,789,142,aqua,13,37,39)
    arrow('M419 938 H890',923,938,0,aqua,14,36,42)
    # Registry and projection identify what the sandbox executes and reads.
    arrow('M1378 586 V655 Q1378 677 1355 677 H1160 Q1138 677 1138 701 V756',1138,789,90,navy,6,32,33)
    arrow('M1918 585 V682 Q1918 707 1893 707 H1292 Q1269 707 1269 732 V756',1269,790,90,navy,7,32,35)
    # Carry the fixed policy around the projection inputs, without crossing the evidence arrows.
    arrow('M1089 335 V328 Q1089 307 1110 307 H2255 Q2278 307 2278 331 V687 Q2278 707 2258 707 H2235 Q2215 707 2215 720 V723',2215,742,90,navy,5,23,26)
    arrow('M1365 938 H1648',1681,938,0,navy,10,36,40)
    # Only the eligibility check has a pass branch. A rejection enters repair via its witness.
    arrow('M2391 938 H2413',2441,938,0,green,11,31,35)
    arrow('M2557 850 V597',2557,567,-90,green,8,32,36)
    arrow('M2060 1088 V1158',2060,1192,90,red,12,38,40)
    arrow('M1832 1284 H1667',1633,1284,180,navy,10,34,36)
    arrow('M1089 1284 H993',959,1284,180,navy,10,34,36)
    # Retry joins the same candidate input before replay, at the same checkpoint.
    arrow('M858 1192 V971',858,938,-90,aqua,11,36,38)
    p.circle(858,938,7.5,aqua,aqua,1)
    arrow('M1361 1375 V1410',1361,1432,90,red,7,25,29)
    arrow('M261 1157 V1105',261,1073,-90,aqua,12,33,38)
    p.line(2428,691,2691,691,navy,2.4,'12 10')

    # Left-hand wallet, proposer, and external tool cards.
    card(99,337,416,263,'ice','#9DAAB4',19)
    head(307,396,'User Intent',46)
    p.icon('walletBlue',117,412,131,122);p.icon('userShield',382,422,119,116)
    arrow('M259 480 H355',387,480,0,aqua,13,36,42)
    p.text(124,574,'Digital wallet',41,c=ink)
    body(164,701,'Request',46)
    card(99,790,324,283,'ice','#919FA9',18)
    p.icon('bot',196,802,130,121)
    head(261,965,'Proposer',48);body(260,1019,'(LLM / Script)',46)
    card(151,1157,221,120,'ice','#68A7B0',17)
    head(262,1212,'External',44);head(262,1255,'tools',44)
    head(677,874,'Proposal',49);formula(677,920,[('a',0)],46)
    body(650,1002,'operation, amount,',48);body(650,1050,'role, venue',48)

    # Three information-rich cards at the upper edge of the blue envelope.
    card(692,336,441,336,'butter','#CDB777',20)
    head(882,394,'Confirmed intent I',47,347)
    p.icon('lock',1058,340,58,69);p.line(712,411,1112,411,'#B7B4A1',2.3)
    for yy,line in zip((453,492,530,569,608,648),
        ('Scope and roles','Exact in / exact out','Amount bounds','Transfer tolerance','Positive credit flag','Residual cap')):
        p.circle(718,yy-13,4.5,ink,ink,.4);p.text(734,yy,line,39,c=ink,limit=383)
    formula(1084,648,[('ℓ',0),('max',1)],33)
    body(2053,727,'Fixed intent I',32,258)
    card(1170,336,418,250,'butter','#CCB679',19)
    head(1379,390,'Adapter Registry',49,378)
    head(1379,465,'Token & venue ABIs',40,370)
    p.line(1192,481,1565,481,'#B5B4A3',2.4)
    body(1379,523,'Bind call to code',39)
    body(1379,563,'Predicate keys',39)
    card(1624,337,590,249,'ice','#93A9BA',19)
    head(1919,390,'State-Diff Ledger',48);head(1919,433,'(Before / After)',43)
    formula(1919,483,[('B',0),('A',1),('(w), B',0),('B',1),('(w), B',0),('A',1),('(p), B',0),('A',1),('(p′)',0)],38)
    formula(1919,527,[('L',0),('A',1),('(w,s),  L',0),('A',1),('(w,v',0),('a',1),(')',0)],41)
    body(1919,565,'Venue allowance on routes',36,550)

    # One observation and one eligibility decision for the initial call and every retry.
    card(923,790,442,321,'mint','#779C91',20)
    head(1144,851,'Isolated EVM Replay',49,410)
    p.line(947,872,1341,872,'#A6B7AB',2.1)
    p.lines(956,928,['Read state S','Execute a call','Read state and status','Restore state S'],39,49,c=ink,limit=382)
    body(1516,898,'Effects',39,260)
    body(1516,990,'and status z',37,245)
    p.icon('scales',1474,1002,84,69)
    card(1681,742,710,346,'pale','#C4D0C5',25)
    head(2036,812,'Eligibility Check',54,653)
    body(2036,860,'Check all terms of intent I',38,654)
    for x,w,lines in [(1700,188,('Scope','G(I, a)')),(1938,184,('z = ok','Valid E')),(2170,199,('All active',None))]:
        p.path(f'M{x+38} 889 H{x+w-38} Q{x+w-31} 889 {x+w-28} 895 L{x+w-2} 945 Q{x+w+1} 952 {x+w-2} 959 L{x+w-28} 1007 Q{x+w-31} 1014 {x+w-38} 1014 H{x+38} Q{x+31} 1014 {x+28} 1007 L{x+2} 959 Q{x-1} 952 {x+2} 945 L{x+28} 895 Q{x+31} 889 {x+38} 889Z',navy,3.5,'@map-hex')
        body(x+w/2,943,lines[0],40,w-24)
        if lines[1]: body(x+w/2,989,lines[1],39,w-24)
        else: formula(x+w/2,988,[('h',0),('j',1),(' ≥ 0',0)],37)
    for x in (1912,2147):
        p.path(f'M{x-9} 965 L{x} 944 L{x+9} 965',navy,3.8)
    p.text(1700,1062,'Tests',49,c=ink)
    formula(2125,1061,[('h',0),('d',1),(', h',0),('c',1),(', h',0),('s',1),(', h',0),('a',1),(', h',0),('v',1),(', h',0),('u',1),(', h',0),('ℓ',1),(', h',0),('+',1)],31)
    card(2441,850,233,172,'forest','#294B3B',19,3)
    head(2557,926,'Eligible',49,col='#FFFFFF');head(2557,978,'candidate',47,col='#FFFFFF')
    body(2422,877,'Pass',48)
    p.icon('signer',2483,352,151,136)
    head(2557,550,'External Signer',46,284)
    body(2394,679,'Signing boundary',49,329)
    body(2215,1151,'Check fails',37,244)

    # Rejection is recoverable. Blocked is terminal; Next can never certify eligibility.
    card(1832,1192,457,183,'rose','#A53239',18,3)
    head(2060,1244,'Violation Witness',46,398)
    formula(2060,1301,[('(f, x, rel, b)',0)],40)
    body(2060,1352,'Field, value, test, bound',49,437)

    card(1089,1181,544,194,'deep','#273B51',19,3)
    head(1361,1231,'Bounded Repair',49,495,'#FFFFFF')
    for yy,st in [(1275,'Fix a field or reroute.'),(1316,'Skip tried calls and certified'),(1354,'matches for a failed check.')]:
        p.center(1361,yy,st,34,c='#FFFFFF',limit=507)
    body(1732,1252,'Failure',48,181)
    body(1024,1202,'Retry',48,130)
    body(1024,1251,'left',48,130)
    card(645,1192,314,178,'violet','#77849B',18,2.6)
    p.icon('bot',665,1222,98,97)
    head(854,1257,'Revised',42,174);head(854,1303,'candidate',49,190)
    body(803,1350,'New call',32,276)
    body(730,1177,'Retry from S',49,229)

    card(965,1432,792,59,'rose','#B85C59',17,2.5)
    head(1361,1475,'Stop if no budget or new call remains',34,751)
    cut=196
    p.art=['<g transform="translate(0 -196)">',*p.art,'</g>']
    p.txt=['<g transform="translate(0 -196)">',*p.txt,'</g>']
    p.pdftext=[(x,y-cut,s,z,f,b,c) for x,y,s,z,f,b,c in p.pdftext]
    p.export('system_map')




def checklist(p,x,y,repaired):
    w=377;col=[x,x+91,x+195,x+292,x+w];hh=27;rh=36
    p.rect(x,y,w,hh,'@blue',N,0,1.5)
    for j,(field,seen,required,status) in enumerate([('Debit','100 A','100 A','PASS'),('Receipt','100 B' if repaired else '90 B','≥ 98 B','PASS' if repaired else 'FAIL')]):
        yy=y+hh+j*rh
        p.rect(x,yy,w,rh,'@green' if repaired or j==0 else '@red',N,0,1.2)
        for i,string in enumerate((field,seen,required,status)):
            p.center((col[i]+col[i+1])/2,yy+25,string,23,b=i in (0,3),c=(T if status=='PASS' else RED) if i==3 else BLACK)
    for i,name in enumerate(('Check','Observed','Required','Result')):
        p.center((col[i]+col[i+1])/2,y+21,name,21,b=True)
        if i:p.line(col[i],y,col[i],y+hh+2*rh,N,1.1)


def repair():
    p=Plate(681)
    p.center(568,32,'Step 1 · Failure detection in an isolated swap',30,b=True)
    p.center(1163,48,'Postcondition checklist',27,b=True)
    p.icon('intentdoc',15,81,100,125)
    p.rect(127,85,251,105,'#F0F0F2','none',7)
    p.text(137,112,'Confirmed intent',25,True)
    p.line(139,136,159,136,RED,3,arrow=True);p.text(167,144,'Spend exactly 100 A',22)
    p.line(139,164,159,164,T,3,arrow=True);p.text(167,172,'Receive ≥ 98 B',24)
    p.icon('wallet',388,110,76,71);p.center(424,207,'Wallet',22)
    p.line(468,146,506,146,N,4,arrow=True)
    p.icon('person',511,110,61,69);p.center(542,207,'User',22)
    p.center(675,84,'Isolated swap',25,b=True)
    p.center(675,124,'100 A',25);p.line(596,138,747,138,RED,5,arrow=True)
    p.line(747,166,596,166,T,5,arrow=True);p.center(675,196,'90 B',25)
    p.icon('contract',766,103,66,79);p.center(800,205,'Discount venue',20)
    p.line(852,145,926,145,N,4,arrow=True)
    checklist(p,977,65,False)
    p.rect(977,165,377,151,'@red',N,3)
    p.text(989,197,'8 B shortfall',25,True,c=RED);p.text(989,227,'Receipt',20)
    # True 0–98 base: the missing 8 B occupies 8/98 of the gauge.
    left=994;length=215; yy=248; stop=left+length*90/98;end=left+length
    p.rect(left,yy,stop-left,16,N,'none',0);p.rect(stop,yy,end-stop,16,'#DA8273','none',0)
    p.line(left,272,end+7,272,N,1)
    for xx,ss,dy in [(left,'0',19),(stop-4,'90',38),(end+3,'98',19)]:
        p.line(xx,268,xx,278,N,1);p.center(xx,272+dy,ss,24)
    p.line(1223,177,1223,309,'#D2ABAC',1)
    p.icon('contract',1261,179,46,57);p.circle(1287,241,12,RED,RED);p.center(1287,247,'!',19,b=True,c='#FFFFFF')
    p.center(1288,275,'FAIL',24,b=True,c=RED);p.center(1288,299,'Witness',20)
    for x,title,rows in [(379,'Wallet balances',('A   100,000 → 99,900','B   0 → 90')),(659,'Receipt witness',('Observed   90 B','Required   ≥ 98 B'))]:
        p.path(f'M{x} 239 H{x+111} l12 -14 l12 14 H{x+251} Q{x+256} 239 {x+256} 244 V312 H{x} Z',N,1.7,'white')
        p.text(x+9,261,title,18,True)
        if title=='Wallet balances':
            for yy,tok,fill,amount in [(279,'A',RED,'100,000 → 99,900'),(303,'B',T,'0 → 90')]:
                p.circle(x+17,yy-1,10,fill,N,.8);p.center(x+17,yy+7,tok,21,b=True,c='#FFFFFF',limit=16)
                p.text(x+32,yy+6,amount,18)
        else:
            p.text(x+9,285,rows[0],24);p.text(x+9,309,rows[1],24)
    p.center(658,340,'Read state, simulate, then restore the checkpoint.',21)
    p.line(15,347,1358,347,N,1.1)
    p.center(579,384,'Step 2 · Bounded route repair',30,b=True)
    p.center(1163,385,'Postcondition checklist',26,b=True);p.center(1163,411,'(repaired)',22,b=True)
    p.center(135,428,'Original transaction',25,b=True)
    p.center(403,428,'Localized field edit',25,b=True)
    p.center(764,428,'Fresh replay',25,b=True)
    # Stacked proposal pages and the two paths of the local edit.
    for dx,dy in [(-6,6),(-3,3),(0,0)]:
        p.path(f'M{34+dx} {458+dy} h154 l31 29 v91 h-185 Z',N,2.2,'@paper')
    p.path('M188 458 v29 h30',N,1.8)
    p.lines(42,497,['Swap 100 A','Recipient: wallet','Venue: discount'],21,27)
    p.path('M222 526 H275 C308 526 304 481 350 481',N,4,arrow=True)
    p.path('M274 526 C306 526 308 557 350 557',N,4,arrow=True)
    p.circle(366,481,8,RED,N,2);p.circle(366,557,8,'white',N,2)
    p.line(366,493,366,544,N,1.4,'5 4')
    p.path('M499 441 Q493 481 458 481 H378',N,1.6,dash='5 4',arrow=True)
    p.line(377,557,590,557,N,4,arrow=True)
    p.path('M307 583 H356 l10 -12 l10 12 H548 V621 H307 Z','#9F865E',1.4,'@cream')
    p.center(428,609,'discount → standard',22)
    p.icon('wallet',603,495,75,78);p.center(642,600,'Wallet',20)
    p.line(686,534,730,534,N,3,arrow=True);p.icon('contract',738,492,65,83);p.center(771,599,'Standard venue',20)
    p.line(825,510,949,510,RED,5,arrow=True);p.center(887,493,'100 A',23)
    p.line(949,548,825,548,T,5,arrow=True);p.center(887,579,'100 B',23)
    checklist(p,977,434,True)
    p.text(980,573,'Spent 100 A',22);p.text(980,603,'Received 100 B',22)
    p.icon('passStamp',1209,545,150,76)
    p.center(688,661,'Change the venue and replay under the original confirmed intent.',24)
    p.export('architecture')


def marker(p,x,y,idx,col,r=5):
    if idx==0:p.path(f'M{x} {y-r-1}l{r+1} {r+1}l{-r-1} {r+1}l{-r-1} {-r-1}Z',col,2.3,'white')
    if idx==1:p.rect(x-r,y-r,2*r,2*r,'white',col,0,2.2)
    if idx==2:p.path(f'M{x} {y-r-1}l{r+1} {2*r+1}h{-2*r-2}Z',col,2.3,'white')
    if idx==3:p.circle(x,y,r,'white',col,2.3)
    if idx==4:p.circle(x,y,r,col,col,1.7)


def pruning():
    import matplotlib as mpl
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    study = data('pruning_study/summary.json')
    evidence = data('review_evidence.json')
    ordered = evidence['order_controls']
    budgets = sorted(study, key=int)
    labels = ['Fixed order', 'Pruning', 'Rate ranking', 'Rank + prune']
    colors = ['#344E68', '#27857D', '#BD8640', '#776897']
    hatches = ['', '///', '..', 'xx']
    counts = [[study[k][m]['qualified'] for k in budgets] for m in ('fixed','prune')]
    counts += [[ordered[k][m] for k in budgets] for m in ('quote_catalogs','rank_then_prune_catalogs')]
    full = budgets[-1]
    costs = [study[full][m]['replays'] for m in ('fixed','prune')]
    costs += [ordered[full][m] for m in ('quote_replays','rank_then_prune_replays')]
    coverage = evidence['enabled_keys_of_eight']
    keys = sorted(map(int, coverage))
    means = [coverage[str(n)]['mean_replays'] for n in keys]
    style = {'font.family':'DejaVu Sans','font.size':9.1,'axes.labelsize':9.1,
             'axes.spines.top':False,'axes.spines.right':False,'svg.fonttype':'none',
             'pdf.fonttype':42,'axes.edgecolor':'#586877','hatch.linewidth':0.45}
    with mpl.rc_context(style):
        fig, (a,b,c) = plt.subplots(1,3,figsize=(7.05,2.93),
                                    gridspec_kw={'width_ratios':[1.25,.8,1]})
        fig.subplots_adjust(left=.063,right=.986,bottom=.22,top=.73,wspace=.56)
        for ax in (a,b,c):
            ax.set_axisbelow(True)
            ax.grid(axis='y',color='#D9E0E4',linewidth=.55)
            ax.tick_params(length=2.5,pad=2)
        positions = np.arange(len(budgets))
        for i, ys in enumerate(counts):
            a.bar(positions+(i-1.5)*.21,ys,.203,color=colors[i],edgecolor='white',
                  linewidth=.32,hatch=hatches[i])
        a.set(xticks=positions,xticklabels=budgets,yticks=[0,16,32,48,64],
              ylim=(0,72),xlabel='Retry budget K',ylabel='Catalogs found')
        a.text(.50,.965,'K = 3:  '+ ' / '.join(str(v[budgets.index('3')]) for v in counts),
               transform=a.transAxes,ha='center',va='top',fontsize=9.0,color='#344E68')
        for i, value in enumerate(costs):
            b.bar(i,value,.70,color=colors[i],edgecolor='white',hatch=hatches[i])
            b.text(i,value+6,str(value),ha='center',fontsize=9.0)
        b.set(xticks=range(4),xticklabels=['F','P','R','R+P'],yticks=[0,100,200,300],
              ylim=(0,300),xlabel='Search policy',ylabel='Logical replays')
        c.plot(keys,means,color=colors[1],lw=1.7,marker='o',ms=4.4)
        for n,y in zip(keys,means):
            c.annotate(f'{y:.0f}' if n in (0,8) else f'{y:.1f}',(n,y),
                       xytext=(1,6),textcoords='offset points',ha='center',fontsize=9.0)
        c.set(xticks=keys,yticks=[150,200,250],xlim=(-.9,8.9),ylim=(145,286),
              xlabel='Enabled keys (of 8)',ylabel='Mean replays')
        for ax,title in zip((a,b,c),['a   Discovery','b   Full budget','c   Key ablation']):
            ax.set_title(title,loc='left',fontweight='bold',fontsize=9.5,pad=5)
        handles=[Patch(facecolor=co,edgecolor='white',hatch=h,label=lab)
                 for co,h,lab in zip(colors,hatches,
                       ['Fixed order (F)','Pruning (P)','Rate ranking (R)','Rank + prune (R+P)'])]
        fig.legend(handles=handles,loc='upper center',ncol=4,frameon=False,
                   fontsize=9.0,handlelength=1.25,columnspacing=1.1)
        for fmt in ('pdf','svg','png'):
            fig.savefig(OUT/('pruning_budget.'+fmt),dpi=350)
        plt.close(fig)


def drift():
    p=Plate(674); d=data('block_drift/summary.json'); lags=sorted(d,key=int)
    p.center(102,30,'Preview at',25);p.center(102,58,'block anchor',25)
    p.icon('cube',18,70,137,150);p.icon('walletBlue',180,69,47,43);p.center(203,133,'Wallet',21)
    p.icon('bank',176,168,50,45);p.center(202,237,'Pool',21)
    p.line(149,114,177,93,'#ABB6C0',1.5);p.line(149,169,176,186,'#ABB6C0',1.5)
    p.line(231,94,265,117,'#ABB6C0',1.5);p.line(233,183,265,155,'#ABB6C0',1.5)
    p.center(327,66,'Fixed quote',23)
    p.path('M267 76 H363 l20 20 v109 H267 Z',N,1.7,'@paper');p.path('M363 76 v20 h20',N,1.3)
    p.icon('lock',251,131,27,35);p.lines(275,122,['Input','Original','floor'],24,28)
    p.center(327,233,'Held fixed',22)
    p.path('M392 141 H451 Q465 141 465 156 V251 Q465 265 451 265 H96 Q84 265 84 277 V296','#94A3B0',2,arrow=True)
    p.center(299,303,'Later blocks',23)
    p.path('M142 319 Q142 311 151 311 H435 Q444 311 444 319','#4B5864',1.5)
    for i,xx in enumerate((14,120,226,332,438)):
        p.icon('cube'+str(i+1),xx,332,91,94)
        if i!=4:p.line(xx+91,380,xx+106,380,N,2,arrow=True)
    p.path('M55 434 V449 Q55 457 65 457 H478 Q489 457 489 448 V434',N,1.3)
    p.center(272,488,'Read later pool reserves',22)
    p.path('M273 498 V521 Q273 533 284 533 H555 Q567 533 567 522 V280 Q567 267 576 267 H579','#98A6B0',1.7,arrow=True)
    p.vertical(597,278,'Quotes meeting the floor (%)',25)
    left,right,top,bottom=670,1200,70,495
    xx=lambda v:left+(right-left)*math.log10(1+int(v))/math.log10(501)
    yy=lambda v:bottom-(bottom-top)*v/1.04
    for q in (0,.25,.5,.75,1):
        p.line(left,yy(q),right,yy(q),'#BAC0C5',1.1);p.text(left-10,yy(q)+7,f'{q:.0%}',18,anchor='end')
    for k in lags:
        p.line(xx(k),top,xx(k),bottom,'#D4D6D8',1);p.center(xx(k),bottom+25,k,20)
    p.line(left,top,left,bottom,N,1.6);p.line(left,bottom,right,bottom,N,1.6)
    series=[('50','#365B83',0,'10 5 2 5'),('25','#348782',1,'9 4 2 4'),('5','#C69545',2,'8 5'),('0','#C46C66',3,'')]
    for bp,col,m,ls in series:
        rows=[d[k]['retained'][bp] for k in lags]
        coords=[(xx(k),yy(row['anchor_bootstrap95'][0])) for k,row in zip(lags,rows)]
        coords+=list(reversed([(xx(k),yy(row['anchor_bootstrap95'][1])) for k,row in zip(lags,rows)]))
        p.art.append('<polygon points="'+' '.join(f'{x:.2f},{y:.2f}' for x,y in coords)+f'" fill="{col}" opacity=".13"/>')
    for idx,(bp,col,m,ls) in enumerate(series):
        vals=[d[k]['retained'][bp]['k']/d[k]['n'] for k in lags]
        pts=[(xx(k),yy(v)) for k,v in zip(lags,vals)]
        p.path('M'+' L'.join(f'{x:.2f} {y:.2f}' for x,y in pts),col,3.1,dash=ls)
        for x,y in pts:marker(p,x,y,m,col,5.4)
        legend_y=64+idx*26
        p.line(1219,legend_y,1260,legend_y,col,3,ls);marker(p,1239,legend_y,m,col,5);p.text(1268,legend_y+6,bp+' bp',19)
        end=pts[-1][1]
        p.text(1212,end+6,f"{bp} bp: {d[lags[-1]]['retained'][bp]['k']}/288",19,c=col)
    p.lines(738,210,['After 1 block','276/288 at 0 bp'],20,23)
    p.line(751,185,xx(1)+3,yy(276/288)+5,N,1.6,arrow=True)
    p.mathline(941,556,[('Blocks after preview  (log',0),('10',1),('(1 + k) scale)',0)],20)
    p.rect(10,594,541,70,'#F6F6F5',N,0,1.2)
    p.lines(22,619,['24 anchors × 4 paths × 3 inputs = 288 quotes per lag.','Input and original output floor held fixed.'],18,27)
    p.rect(634,594,731,70,'#F6F6F5',N,0,1.2)
    p.lines(647,619,['95% intervals resample the 24 block anchors.','Each point compares a recalculated quote with its original floor.'],18,27)
    p.export('block_drift')


def ticket(p,x,y,lines):
    w,h=92,42
    p.path(f'M{x+4} {y} h{w-8} l4 4 -3 4 3 4 -3 4 3 4 -3 4 3 4 -3 4 3 4 -4 6 h{-w+8} l-4 -4 3 -4 -3 -4 3 -4 -3 -4 3 -4 -3 -4 3 -4 -3 -4 Z',N,1.3,'@gold')
    p.center(x+w/2,y+17,lines[0],24,b=True);p.center(x+w/2,y+40,lines[1],24)


def spender():
    p=Plate(697); d=data('spender_grouping/summary.json')['results']
    sens=data('policy_sensitivity/summary.json')['spender_allowance']
    rec=[json.loads(s) for s in (RESULTS/'spender_grouping/observations.jsonl').read_text().splitlines()]
    cases=[('original','7','Mixed approvals'),('finite_usdc','3','Finite USDC'),('both_max_weth','7','Both maximum')]
    for j,(case,k,title) in enumerate(cases):
        x=5+459*j
        p.rect(x,4,449,359,'@panel','none',13)
        p.text(x+9,35,f'Scenario {j+1} · {title}',25,True,limit=429)
        if j!=1:
            p.icon('navyWallet',x+9,125,59,65);p.center(x+40,211,'WETH9',18)
            for u,yy in enumerate((84,188)):
                p.path(f'M{x+72} 156 Q{x+87} 156 {x+87} {yy+36} Q{x+87} {yy+22} {x+103} {yy+22}',N,1.7,arrow=True)
                typ='Max.' if j==2 or u==0 else 'Exact'
                ticket(p,x+106,yy,(typ,'approval'))
                p.line(x+200,yy+21,x+221,yy+21,N,1.8,arrow=True)
                p.icon('router',x+222,yy-4,49,48)
                p.center(x+245,yy+62,['SwapRouter','SwapRouter02'][u],24)
                # Both deployed routers have four fee tiers.
                for k2 in range(4):
                    py=yy-17+18*k2
                    p.line(x+272,yy+21,x+306,py+8,N,1.1)
                    p.icon('pool',x+309,py,20,16)
                    if j==2:
                        p.line(x+333,py+8,x+354,py+8,N,.9,arrow=True)
                        p.icon('wallet',x+357,py,21,16)
                if j==0:p.lines(x+338,yy+15,['Max.','remains'] if u==0 else ['Zero','residual'],24,25,b=True)
            if j==2:p.center(x+342,274,'Both stay at max.',24,limit=210)
            p.path(f'M{x+13} 289 q0 -10 10 -10 M{x+13} 289 v51 q0 9 10 9',N,1.3)
            if j==0:p.lines(x+25,302,['Both rules find a route in 36/36 orders.','Their residual classes agree here.'],24,30,limit=414)
            else:p.lines(x+25,302,['One residual key spans both routers.','All routes exceed the zero cap.'],24,30,limit=414)
        else:
            p.icon('usdcWallet',x+11,79,68,59);p.center(x+47,160,'USDC',19)
            p.line(x+83,109,x+108,109,N,2,arrow=True);ticket(p,x+113,87,('Finite','approval'))
            p.line(x+207,109,x+234,109,N,2,arrow=True);p.icon('router',x+237,82,53,52)
            p.center(x+264,70,'Router',19,b=True)
            p.lines(x+300,84,['Four tiers hit','the target.','One uses all.'],24,26,limit=148)
            sample=sorted((r for r in rec if r['family']==case and r['size']==10**15),key=lambda r:int(r['route']))
            for idx,r in enumerate(sample):
                xp=x+76+91*idx;ok=r['eligible'];col=T if ok else '#BD934F'
                p.path(f'M{x+264} 137 C{x+264} 167 {xp} 151 {xp} 180',col,2.3)
                if idx==1:p.icon('pool',xp-17,178,34,31)
                else:
                    fill='#D6A75A' if idx==2 else '#288D87'
                    p.circle(xp,194,17,fill,'#476A69',1.5)
                    p.circle(xp,194,13,fill,'#FFEDCE' if idx==2 else '#A6DCD5',1.2)
                    p.center(xp,201,'$',19,b=True,c='#FFFFFF',f='s')
                p.center(xp,224,f"{int(r['route'])/10000:g}%",17,b=True)
                p.center(xp,245,'zero' if ok else '> 0',17,c=T if ok else N,b=True)
            p.center(x+226,270,'Fee tier and residual allowance',24)
            p.lines(x+13,298,['Spender alone misses 54/72 orders.','Adding starting allowance also misses 54.','Without a key, replay the next tier.'],24,27,limit=424)
            assert sens['qualified']==18
    p.text(8,399,'Experimental comparison',28,True)
    for j,(case,k,title) in enumerate(cases):
        x=5+j*459; group=d[case][k];n=group['fixed']['orders']
        p.center(x+221,433,f'{title} ({n} orders)',23,b=True)
        left=x+99;right=x+316;top=461;bottom=571
        for tick in (0,100,200,300):
            xx=left+(right-left)*tick/300;p.line(xx,top,xx,bottom,'#BFC6C8',1);p.center(xx,bottom+21,str(tick),16)
        p.line(left,bottom,right,bottom,N,1.4);p.center(x+388,455,'Found',24,b=True)
        for i,(mode,txt,col) in enumerate([('fixed','Fixed','#2C465F'),('spender','Spender','#CFAB59'),('certificate','Certified','#338887')]):
            row=group[mode];y=top+4+i*34;w=(right-left)*row['replays']/300
            p.text(left-7,y+17,txt,16,anchor='end')
            p.rect(left,y,w,23,col,'none',0)
            p.text(left+w-3 if w>121 else left+w+5,y+17,str(row['replays']),17,anchor='end' if w>121 else 'start',c='#FFFFFF' if w>121 else N)
            if j==1 and mode!='fixed':p.rect(x+343,y-1,94,28,'#F5CEBF' if mode=='spender' else '#C3DEDA','none',1)
            p.center(x+393,y+21,f"{row['qualified']}/{n}",18,b=j==1)
        p.center((left+right)/2,616,'Logical replay count',20)
    p.line(10,632,1365,632,N,1.2)
    p.text(12,655,'Pinned block 26,499,917 · Three trade sizes per setting · WETH9: K = 7 · USDC: K = 3.',20,b=True)
    p.text(12,682,'Fractions count orderings. The residual certificate applies at the checked state and implementation.',24)
    p.export('spender_comparison')


if __name__=='__main__':
    system()
    repair()
    pruning()
    spender()
    drift()
