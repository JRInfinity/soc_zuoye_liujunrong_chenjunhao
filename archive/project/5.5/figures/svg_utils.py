#!/usr/bin/env python3
"""Portable SVG primitives for plots of actual simulated ROI time.

This module deliberately contains no experiment-specific input assumptions.
Values and exact interval bounds must be supplied by the caller.
"""
import html
import math
from pathlib import Path

FONT='Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'
def escape(value):return html.escape(str(value),quote=True)

class SVG:
    def __init__(self,width,height,title,subtitle=''):
        self.width,self.height=width,height
        self.parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',f'<g font-family="{FONT}">']
        self.rect(0,0,width,height,'#f4f7fa')
        self.text(34,44,title,24,'#112e46','font-weight="700"')
        if subtitle:self.text(34,72,subtitle,13,'#597284')
    def rect(self,x,y,w,h,fill,extra=''):
        if w<0 or h<0:raise ValueError('negative rectangle size')
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{escape(fill)}" {extra}/>')
    def text(self,x,y,value,size=13,color='#203b50',extra=''):
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{escape(color)}" {extra}>{escape(value)}</text>')
    def line(self,x1,y1,x2,y2,color='#dce5ec',width=1,extra=''):
        self.parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{escape(color)}" stroke-width="{width}" {extra}/>')
    def circle(self,x,y,r,fill,tooltip=''):
        suffix=f'<title>{escape(tooltip)}</title>' if tooltip else ''
        self.parts.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{escape(fill)}">{suffix}</circle>')
    def save(self,path):
        Path(path).write_text('\n'.join(self.parts+['</g></svg>'])+'\n',encoding='utf-8')

class Axis:
    """Actual ROI times supplied in a common unit, without rescaling by row index."""
    def __init__(self,t0,t1,x0,x1):
        if t1<=t0 or x1<=x0:raise ValueError('invalid axis bounds')
        self.t0,self.t1,self.x0,self.x1=t0,t1,x0,x1
    def x(self,time):
        if not self.t0<=time<=self.t1:raise ValueError(f'time {time} outside visible ROI')
        return self.x0+(time-self.t0)*(self.x1-self.x0)/(self.t1-self.t0)
    def draw(self,svg,y,ticks,unit_label='ROI 时间'):
        svg.line(self.x0,y,self.x1,y,'#95aebb')
        for value,label in ticks:
            x=self.x(value);svg.line(x,y,x,y+5,'#95aebb')
            svg.text(x,y+20,label,11,'#607b8d','text-anchor="middle"')
        svg.text(self.x1,y+40,unit_label,12,'#607b8d','text-anchor="end"')

def band(svg,axis,lo,hi,y,height,fill,tooltip=''):
    if hi<=lo:raise ValueError('empty or reversed interval')
    x0=axis.x(lo);x1=axis.x(hi)
    title=f'<title>{escape(tooltip)}</title>' if tooltip else ''
    svg.parts.append(f'<rect x="{x0}" y="{y}" width="{x1-x0}" height="{height}" fill="{escape(fill)}" rx="2">{title}</rect>')

def event(svg,axis,time,y0,y1,label,color='#ca7450',text_y=None):
    x=axis.x(time);svg.line(x,y0,x,y1,color,1,'stroke-dasharray="4 3"')
    if label:svg.text(x+4,text_y if text_y is not None else y0-5,label,11,color)

def steps(svg,axis,windows,y0,y1,min_value,max_value,color='#247f9a'):
    """Draw observed piecewise-constant windows; gaps/NA are never connected.

    windows is an iterable of (start,end,value), ordered and non-overlapping.
    Value must already be a verified real measurement. Values outside the
    displayed y-range are rejected instead of silently clipping.
    """
    if max_value<=min_value:raise ValueError('invalid value bounds')
    previous_end=None; previous_y=None
    for start,end,value in windows:
        if end<=start or (previous_end is not None and start<previous_end):raise ValueError('overlapping or empty windows')
        x0,x1=axis.x(start),axis.x(end)
        if value is None:
            previous_end=end;previous_y=None;continue
        v=float(value)
        if not math.isfinite(v) or not min_value<=v<=max_value:raise ValueError(f'value out of bounds: {value}')
        y=y1-(v-min_value)*(y1-y0)/(max_value-min_value)
        if previous_y is not None and previous_end==start:svg.line(x0,previous_y,x0,y,color,1.4)
        svg.line(x0,y,x1,y,color,1.8)
        previous_end=end;previous_y=y
