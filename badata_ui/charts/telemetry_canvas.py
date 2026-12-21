"""Scalable Orbit plots with a shared screen-space hit map."""
from math import ceil, cos, sin, radians, sqrt
from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QPolygonF
from PySide6.QtWidgets import QWidget, QSizePolicy, QRubberBand

from badata_ui.catalog.unit.profiles import local as L
from badata.i18n.display_formats import metric_number as fmt
from badata_ui.theme import current_appearance

DARK = ('#ffac61','#65c7ff','#ff8179','#79d6a3','#f2d174','#b7a1f5','#74d7d7')
LIGHT = ('#ad4904','#106999','#b32631','#15754a','#876300','#6642b5','#006d75')


def value(v):
    if v is None:
        return '—'
    return fmt(v) if isinstance(v,(float,int)) else str(v)


class Canvas(QWidget):
    cursor = Signal(str,float)
    reading = Signal(str)
    selected = Signal(int)

    def __init__(self):
        super().__init__()
        self.placeholder=''
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setMinimumSize(300,220)
        self.band=QRubberBand(QRubberBand.Rectangle,self)
        self.set_plot(None)

    def set_plot(self,g):
        self.plot=g
        self.hidden=set()
        self.focus=None
        self.marker=None
        self.anchor=None
        self.lock=False
        self.zoom=None
        self.area=None
        self.origin=None
        self.hits=[]
        self.legend=[]
        self.update()

    def paintEvent(self,event):
        p=QPainter(self)
        try:
            self.draw(p)
        finally:
            p.end()

    def text(self,x,y,w,s,align=Qt.AlignLeft):
        if w<=0:
            return
        self.pen(self.ink)
        self.p.drawText(QRectF(x,y-11,w,22),align|Qt.AlignVCenter,
                        self.p.fontMetrics().elidedText(str(s),Qt.ElideRight,int(w)))

    def pen(self,color,width=1,style=Qt.SolidLine):
        self.p.setPen(QPen(QColor(color),width,style))

    def line(self,x,y,X,Y):
        self.p.drawLine(QPointF(x,y),QPointF(X,Y))

    def color(self,i):
        return self.colors[i%len(self.colors)]

    def draw(self,p):
        g=self.plot
        self.p=p
        self.legend,self.hits=[],[]
        self.area=None
        dark=current_appearance().theme=='dark'
        self.ink='#e2eaf1' if dark else '#142634'
        self.colors=DARK if dark else LIGHT
        self.grid='#35434c' if dark else '#ced5d9'
        p.fillRect(self.rect(),QColor('#121d25' if dark else '#f4f7f8'))
        p.setRenderHint(QPainter.Antialiasing)
        w,h=self.width(),self.height()
        if not g:
            self.pen(self.grid)
            for k in range(1,8):
                self.line(w*k/8,15,w*k/8,h-15)
                self.line(15,h*k/8,w-15,h*k/8)
            self.text(14,h/2,w-28,self.placeholder,Qt.AlignCenter)
            return
        self.text(10,15,w-20,' / '.join(filter(None,[g.source,g.y,g.x])))
        if g.kind=='grid' and g.rows and any(v is not None for _,row in g.rows for v in row):
            self.draw_grid(w,h)
            return
        if not g.series:
            self.text(12,h/2,w-24,L('当前条件下无可用数据','No data for these settings'),Qt.AlignCenter)
            return
        x,top=10,37
        for i,(title,_) in enumerate(g.series):
            width=min(max(75,p.fontMetrics().horizontalAdvance(title)+29),max(120,w*.46))
            if x+width>w and top<h*.22:
                x,top=10,top+22
            if x+width>w:
                self.text(w-38,top,36,'+'+str(len(g.series)-i))
                break
            self.legend.append((QRectF(x,top-10,width,20),i))
            p.fillRect(QRectF(x,top-4,9,9),QColor(self.grid if i in self.hidden else self.color(i)))
            self.text(x+14,top,width-17,title)
            x+=width
        rect=QRectF(65,top+19,w-83,h-top-48)
        series=[(i,t,pts) for i,(t,pts) in enumerate(g.series) if i not in self.hidden]
        if not series:
            return
        if g.kind=='polar':
            self.polar(rect,series)
        elif g.kind in ('bars','interval','waterfall'):
            self.bars(rect,series)
        else:
            self.curves(rect,series)
        if self.marker is not None:
            self.pen(self.color(0),2)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(self.marker,5,5)

    def draw_grid(self,w,h):
        g=self.plot
        rows,cols=len(g.rows),len(g.columns)
        if not cols:
            return
        values=[v for _,row in g.rows for v in row if v is not None]
        peak=max((abs(v) for v in values),default=1) or 1
        left=min(w*.28,136)
        cw,ch=(w-left-9)/cols,(h-66)/rows
        for i,k in enumerate(g.columns):
            if i%max(1,int(48/cw))==0:
                self.text(left+i*cw,42,max(cw,46),value(k))
        for j,(label,row) in enumerate(g.rows):
            y=57+j*ch
            if ch>=16 or j%max(1,int(18/ch))==0:
                self.text(6,y+ch/2,left-10,label)
            for i,v in enumerate(row):
                box=QRectF(left+i*cw,y,max(1,cw-1),max(1,ch-1))
                text=g.labels.get(v,value(v))
                color=QColor(self.grid if v is None else self.color(v-1 if g.labels else 2 if v<0 else 1))
                color.setAlphaF(.28 if v is None else .65 if g.labels else .09+.62*abs(v)/peak)
                self.p.fillRect(box,color)
                if cw>=32 and ch>=17:
                    self.text(box.left(),box.center().y(),cw,value(v),Qt.AlignCenter)
                self.hits.append((box.center(),f'{label} / {value(g.columns[i])} · {text}',None,g.columns[i],v))
        if self.focus is not None and g.domain and cols>1:
            k=min(range(cols),key=lambda i:abs(g.columns[i]-self.focus))
            self.pen(self.color(0),2)
            self.p.drawRect(QRectF(left+cw*k,56,cw,h-65))

    def polar(self,r,series):
        center=QPointF(self.width()/2,r.center().y())
        radius=min(r.height()*.42,self.width()*.26)
        peak=max([v for _,_,pts in series for _,v in pts[:3] if v is not None]+[1])
        for k in range(1,5):
            self.pen(self.grid)
            self.p.drawEllipse(center,radius*k/4,radius*k/4)
        for i,title,pts in series:
            c=QColor(self.color(i))
            c.setAlphaF(.2)
            for j,ang in enumerate((90,0,270,180)):
                key,v=pts[(0,1,2,1)[j]]
                if v is None:
                    continue
                rad=radius*v/peak
                path=QPainterPath()
                path.moveTo(center)
                path.arcTo(QRectF(center.x()-rad,center.y()-rad,rad*2,rad*2),ang-44,88)
                path.closeSubpath()
                self.p.fillPath(path,c)
                self.pen(self.color(i),1.5)
                self.p.drawPath(path)
                dot=center+QPointF(cos(radians(ang))*rad,-sin(radians(ang))*rad)
                self.hits.append((dot,f'{title} · {key} {value(v)}',None,key,v))
                if i==series[0][0]:
                    pos=center+QPointF((radius+34)*cos(radians(ang)),-(radius+10)*sin(radians(ang)))
                    self.text(pos.x()-34,pos.y(),68,key,Qt.AlignCenter)
        self.text(8,self.height()-12,self.width()-16,'  '.join(t+' ↑ '+value(pts[3][1]) for _,t,pts in series))

    def scale(self,r,lo,hi,vertical=False):
        n=max(2,min(7,int((r.height() if vertical else r.width())/(40 if vertical else 78))))
        for k in range(n+1):
            frac=k/n
            label=f'{lo+(hi-lo)*frac:.4g}'
            self.pen(self.grid)
            if vertical:
                y=r.bottom()-frac*r.height()
                self.line(r.left(),y,r.right(),y)
                self.text(2,y,r.left()-9,label,Qt.AlignRight)
            else:
                x=r.left()+frac*r.width()
                self.line(x,r.top(),x,r.bottom())
                self.text(min(x-28,self.width()-64),r.bottom()+14,60,label,Qt.AlignCenter)

    def bars(self,r,series):
        g=self.plot
        intervals=g.kind=='interval'
        rows=[]
        for i,title,pts in series:
            last=0
            for j,pt in enumerate(pts):
                key,v,*more=pt
                if v is None:
                    continue
                start=key if intervals else last if g.kind=='waterfall' and j<len(pts)-1 else 0
                rows.append((i,title if intervals else str(key),start,v,title,more))
                last=v
        if not rows:
            return
        count=len(series) if intervals else len(rows)
        band=r.height()/count
        r.setLeft(min(self.width()*.39,190))
        low=min([0]+[min(row[2:4]) for row in rows])
        high=100 if g.y=='P / 100' else max([0]+[max(row[2:4]) for row in rows])
        low,high=self.zoom or (low,high if high>low else low+1)
        self.area=(r,low,high)
        X=lambda x:r.left()+r.width()*(x-low)/(high-low)
        self.scale(r,low,high)
        order={i:j for j,(i,_,_) in enumerate(series)}
        for j,(i,key,a,b,title,more) in enumerate(rows):
            y=r.top()+band*((order[i] if intervals else j)+.5)
            color=self.color(2 if b<a else i)
            if (not intervals and j%max(1,ceil(15/band))==0 or
                    intervals and band>=14 and (not j or rows[j-1][0]!=i)):
                self.text(6,y,r.left()-12,key)
            if min(a,b)>high or max(a,b)<low:
                continue
            left,right=max(r.left(),X(min(a,b))),min(r.right(),X(max(a,b)))
            size=max(1,min(19,band*.58))
            self.p.fillRect(QRectF(left,y-size/2,max(2,right-left),size),QColor(color))
            tip=title+' · '+(f'{value(a)} → {value(b)}' if intervals else f'{key}  {value(b)}')
            if g.kind=='waterfall' and a:
                tip+=f'  Δ {b-a:+.4g}'
            if more:
                tip+=' · '+str(more[0])
            self.hits.append((QPointF((left+right)/2,y),tip,None,a,b))
            if not intervals and band>=16:
                self.text(min(right+4,r.right()-51),y,60,value(b))
        self.crosshair()

    def curves(self,r,series):
        kind=self.plot.kind
        points=[pt for _,_,pts in series for pt in pts if pt[1] is not None]
        if not points:
            return
        lo,hi=min(t[0] for t in points),max(t[0] for t in points)
        top=max(t[1] for t in points)
        if self.plot.y.endswith('%'):
            top=max(100,top)
        bottom=min(0,min(t[1] for t in points))
        if kind=='stack':
            top=max(sum(pt[1] or 0 for pt in group) for group in zip(*(pts for _,_,pts in series)))
        if kind=='ellipse':
            length=max(abs(lo),abs(hi),abs(top),abs(bottom),.001)
            lo,bottom,hi,top=-length,-length,length,length
            size=min(r.height(),r.width())
            r=QRectF(r.center()-QPointF(size/2,size/2),r.center()+QPointF(size/2,size/2))
        lo,hi=self.zoom or (lo,hi if hi>lo else lo+1)
        self.area=(r,lo,hi)
        X=lambda x:r.left()+r.width()*(x-lo)/(hi-lo)
        self.scale(r,lo,hi)
        if kind!='tracks':
            self.scale(r,bottom,top if top>bottom else bottom+1,True)
        totals={}
        biggest=max([pt[4] for pt in points if len(pt)>4]+[1])
        for j,(i,title,pts) in enumerate(series):
            section=QRectF(r)
            a,b=bottom,top
            if kind=='tracks':
                section.setTop(r.top()+j*r.height()/len(series))
                section.setHeight(r.height()/len(series)-5)
                vals=[pt[1] for pt in pts if pt[1] is not None]
                a,b=min(vals),max(vals)
                self.text(3,section.top()+7,57,f'{b:.3g}')
                self.text(3,section.bottom()-7,57,f'{a:.3g}')
                self.pen(self.grid)
                self.line(r.left(),section.bottom(),r.right(),section.bottom())
            Y=lambda y:section.bottom()-section.height()*(y-a)/(b-a if b>a else 1)
            col=QColor(self.color(i))
            self.p.save()
            self.p.setClipRect(section.adjusted(-3,-3,3,3))
            path=QPainterPath()
            prev=None
            scatter=kind in ('scatter','bubble')
            frontier=kind=='scatter' and title==L('性能前沿','Frontier')
            for k,pt in enumerate(pts):
                x,y,*rest=pt
                if y is None:
                    prev=None
                    continue
                dot=QPointF(X(x),Y(y))
                if lo<=x<=hi:
                    tip=f'{title} · {value(x)} / {value(y)}'
                    if rest:
                        tip+=' · '+str(rest[0])
                    self.hits.append((dot,tip,rest[1] if len(rest)>1 else None,x,y))
                if scatter and not frontier:
                    radius=3+10*sqrt(max(0,pt[4])/biggest) if kind=='bubble' else 3
                    fill=QColor(col)
                    fill.setAlpha(130)
                    self.p.setBrush(fill)
                    self.pen(col)
                    if len(pts)==1:
                        self.pen(self.color(0),2)
                        self.p.drawPolygon(QPolygonF([dot+QPointF(dx,dy) for dx,dy in ((0,-7),(7,0),(0,7),(-7,0))]))
                    else:
                        self.p.drawEllipse(dot,radius,radius)
                elif kind=='stack':
                    base=totals.get(x,0)
                    totals[x]=base+y
                    width=max(1,r.width()/len(pts)*.84)
                    self.p.fillRect(QRectF(X(x)-width/2,Y(base+y),width,Y(base)-Y(base+y)),col)
                    if lo<=x<=hi:
                        self.hits[-1]=(QPointF(X(x),Y(base+y/2)),*self.hits[-1][1:])
                else:
                    if prev is None:
                        path.moveTo(dot)
                    else:
                        if kind=='step':
                            path.lineTo(dot.x(),prev.y())
                        path.lineTo(dot)
                    if len(pts)<45:
                        self.p.setBrush(col)
                        self.pen(col)
                        self.p.drawEllipse(dot,2.5,2.5)
                    prev=dot
            self.pen(col,2,Qt.DashLine if i%2 else Qt.SolidLine)
            self.p.setBrush(Qt.NoBrush)
            self.p.drawPath(path)
            self.p.restore()
        self.crosshair()

    def crosshair(self):
        r,lo,hi=self.area
        for x,style in ((self.focus,Qt.SolidLine),(self.anchor,Qt.DashLine)):
            if x is not None and lo<=x<=hi:
                pos=r.left()+r.width()*(x-lo)/(hi-lo)
                self.pen(self.color(0),1,style)
                self.line(pos,r.top(),pos,r.bottom())

    def read(self,pt):
        if not self.hits:
            return
        dot,text,uid,x,y=min(reversed(self.hits),key=lambda hit:(hit[0]-pt).manhattanLength())
        self.marker=dot
        if self.plot.kind=='tracks' and isinstance(x,(float,int)):
            samples=[]
            for i,(title,points) in enumerate(self.plot.series):
                if i not in self.hidden and points:
                    sample=min(points,key=lambda p:abs(p[0]-x))
                    samples.append(title.split(' · ')[-1]+' '+value(sample[1]))
            text=f'T + {x:.3f} s   '+'   /   '.join(samples)
        if self.anchor is not None and isinstance(x,(int,float)):
            text+=f' · Δx {x-self.anchor:+.4g}'
            if self.anchor_y is not None and y is not None:
                text+=f' · Δy {y-self.anchor_y:+.4g}'
        self.reading.emit(text)
        if isinstance(x,(float,int)) and self.plot.kind not in ('bars','waterfall'):
            self.focus=x
            if self.plot.domain:
                self.cursor.emit(self.plot.domain,x)
        self.update()
        return uid,x,y

    def mouseMoveEvent(self,e):
        if self.origin is not None:
            self.band.setGeometry(QRectF(self.origin,e.position()).normalized().toRect())
        elif not self.lock:
            self.read(e.position())

    def mousePressEvent(self,e):
        self.marker=None
        if e.button()==Qt.RightButton:
            self.lock=False
            self.anchor=self.zoom=self.focus=None
            self.update()
            return
        for rect,i in self.legend:
            if rect.contains(e.position()):
                self.hidden.symmetric_difference_update({i})
                self.update()
                return
        self.origin=e.position()
        self.band.setGeometry(QRectF(self.origin,self.origin).toRect())
        self.band.show()

    def mouseReleaseEvent(self,e):
        if self.origin is None:
            return
        origin,self.origin=self.origin,None
        self.band.hide()
        if self.area and abs(origin.x()-e.position().x())>8:
            r,lo,hi=self.area
            a,b=sorted((origin.x(),e.position().x()))
            if min(b,r.right())-max(a,r.left())>5:
                self.zoom=tuple(lo+(v-r.left())/r.width()*(hi-lo) for v in (max(a,r.left()),min(b,r.right())))
        else:
            hit=self.read(e.position())
            if hit:
                uid,x,y=hit
                if e.modifiers() & Qt.ShiftModifier and isinstance(x,(int,float)):
                    self.anchor,self.anchor_y=x,y
                    self.lock=False
                elif uid is not None:
                    self.selected.emit(uid)
                else:
                    self.lock=not self.lock
        self.update()

    def mouseDoubleClickEvent(self,e):
        for box,i in self.legend:
            if box.contains(e.position()):
                self.hidden=set(range(len(self.plot.series)))-{i}
                self.update()
                return
        self.zoom=None
        self.hidden.clear()
        self.update()

    def wheelEvent(self,e):
        self.marker=None
        if not self.area or not e.angleDelta().y():
            e.ignore()
            return
        r,lo,hi=self.area
        f=min(1,max(0,(e.position().x()-r.left())/r.width()))
        span=(hi-lo)*(.8 if e.angleDelta().y()>0 else 1.25)
        pivot=lo+f*(hi-lo)
        if 1e-5<span<1e8:
            self.zoom=(pivot-span*f,pivot+span*(1-f))
            self.update()
        e.accept()

