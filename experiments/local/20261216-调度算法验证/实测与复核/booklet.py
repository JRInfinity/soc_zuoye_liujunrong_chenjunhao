"""Build one offline reading copy from the project's own controlled Markdown subset."""
from checks import *
from html import escape
from pathlib import PurePosixPath
import re,posixpath

SEQUENCE=(
    ('overview','README.md','主要发现'),
    ('method','实验平台和计量方法.md','实验平台与验收'),
    ('s41','4.1-*.md','4.1　切换中的 CPU 进度'),
    ('s42d','4.2D-*.md','4.2D　响应与采样周期'),
    ('s42m','4.2M-*.md','4.2M　等待统计校正'),
    ('s42v','4.2V-*.md','4.2V　独立输入'),
    ('s43a','4.3A-*.md','4.3A　停发与排空'),
    ('s43b','4.3B-*.md','4.3B　同窗对照'),
    ('s43c','4.3C-*.md','4.3C　主动探测与代价'),
    ('s43d','4.3D-*.md','4.3D　采样停止条件'),
    ('s44a','4.4A-*.md','4.4A　单台暂停与补位'),
    ('s44b','4.4B-*.md','4.4B　地址互换'),
    ('s44c','4.4C-*.md','4.4C　在线定向限速'),
    ('common','跨批-*.md','跨批检验'),
    ('guide','复算与数据字典.md','查询与复算'),
    ('archive','台式机归档与重现.md','原件与重现'),
)

def files():
    selected=[]
    for k,pattern,title in SEQUENCE:
        names=sorted(HERE.glob(pattern))
        if not names:
            require(k in ('overview','s44c','archive'),'missing',k)
        else:
            require(len(names)==1,k)
            selected.append((k,names[0].name,title))
    for name in sorted((HERE/'过程').glob('[0-9][0-9]-*.md')):
        selected.append(('p'+name.name[:2],name.relative_to(HERE).as_posix(),name.stem.replace('-','　',1)))
    require(len(set(n[0] for n in selected))==len(selected) and len(selected)>25)
    return selected

INK=re.compile(r'(!?)\[([^\]]+)\]\(([^)]+)\)|`([^`]+)`|\*\*(.+?)\*\*')
def markup(raw,doc,byfile):
    # All HTML comes from known tags; never pass through embedded markup or URLs.
    pieces=[];at=0
    for m in INK.finditer(raw):
        pieces.append(escape(raw[at:m.start()]))
        at=m.end()
        img,title,href,code,bold=m.groups()
        if code is not None:
            pieces.append('<code>'+escape(code)+'</code>')
        elif bold is not None:
            pieces.append('<strong>'+markup(bold,doc,byfile)+'</strong>')
        else:
            base,mark,fragment=href.partition('#')
            path=posixpath.normpath(posixpath.join(posixpath.dirname(doc),base))
            require(not path.startswith(('/','..')) and all(t not in path for t in (':','\\','?','#','%')),doc,path)
            if mark:
                require(not img and path=='实验结果查询.html' and re.fullmatch('[a-zA-Z0-9_-]+/[1-9][0-9]{0,2}',fragment),href)
            target=escape(path+mark+fragment,quote=True)
            label=escape(title,quote=True)
            if img:
                require(path.endswith('.png'),path)
                pieces.append(f'<a class="art" href="{target}" target="_blank" rel="noopener"><img src="{target}" alt="{label}"></a>')
            elif path in byfile:
                pieces.append(f'<a href="#{byfile[path]}">{label}</a>')
            else:
                pieces.append(f'<a href="{target}">{label}</a>')
    pieces.append(escape(raw[at:]))
    return ''.join(pieces)

def section(doc,byfile):
    s=(HERE/doc).read_text(encoding='utf-8-sig').strip().splitlines()
    require(s[0].startswith('# '),doc)
    mk=lambda t:markup(t.strip(),doc,byfile)
    out=[f'<h1>{mk(s[0][2:])}</h1>']
    i=1
    while i<len(s):
        l=s[i];i+=1
        if not l.strip():continue
        if l.startswith('```'):
            parts=[]
            while i<len(s) and s[i].strip()!='```':
                parts.append(s[i]);i+=1
            require(i<len(s),doc,'unterminated code')
            i+=1
            out.append('<pre><code>'+escape('\n'.join(parts))+'</code></pre>');continue
        if l.startswith('    '):
            out.append('<pre>'+escape(l.strip())+'</pre>');continue
        if l.startswith('## '):out.append('<h2>'+mk(l[3:])+'</h2>');continue
        if l.startswith('### '):out.append('<h3>'+mk(l[4:])+'</h3>');continue
        if l.startswith('|'):
            cells=lambda v:[x.strip() for x in v.strip().strip('|').split('|')]
            labels=cells(l)
            require(i<len(s) and s[i].startswith('|'),doc,l)
            ruler=cells(s[i]);i+=1
            require(len(labels)==len(ruler) and all(re.fullmatch(r':?-+:?',x) for x in ruler),doc,l)
            table=['<div class="wide" tabindex="0" role="region" aria-label="数据表"><table><thead><tr>']
            table.extend('<th scope="col">'+mk(x)+'</th>' for x in labels)
            table.append('</tr></thead><tbody>')
            while i<len(s) and s[i].startswith('|'):
                row=cells(s[i]);i+=1
                require(len(row)==len(labels),doc,row)
                table.append('<tr>')
                for j,(k,v) in enumerate(zip(row,ruler)):
                    tag='th scope="row"' if j==0 else 'td'
                    attr=' class="num"' if v.endswith(':') else ''
                    table.append(f'<{tag}{attr}>'+mk(k)+'</'+tag[:2]+'>')
                table.append('</tr>')
            out.append(''.join(table)+'</tbody></table></div>');continue
        typ='ul' if l.startswith('- ') else 'ol' if re.match(r'^\d+\. ',l) else ''
        if typ:
            pattern=r'^- (.+)$' if typ=='ul' else r'^\d+\. (.+)$'
            i-=1;out.append('<'+typ+'>')
            while i<len(s) and (e:=re.match(pattern,s[i])):
                out.append('<li>'+mk(e.group(1))+'</li>');i+=1
            out.append('</'+typ+'>');continue
        require(not l.startswith(('#','>','---','~~~','<')),doc,l)
        if l.startswith('!['):
            out.append('<figure>'+mk(l)+'</figure>')
        else:out.append('<p>'+mk(l)+'</p>')
    return '\n'.join(out)

def build():
    book=files()
    byfile={n:k for k,n,_ in book}
    top=[];extra=[];options=[];body=[]
    for i,(k,n,title) in enumerate(book):
        is_note=k.startswith('p')
        here=escape(title)
        link=f'<a data-page="{k}" href="#{k}">{here}</a>'
        (extra if is_note else top).append(link)
        options.append(f'<option value="{k}">{here}</option>')
        def jump(j,label):
            if j<0 or j>=len(book):return '<span></span>'
            ref,_,cap=book[j]
            return f'<a href="#{ref}">{label}　{escape(cap)}</a>'
        tag='实验登记' if is_note else '研究记录'
        body.append(f'<article id="{k}" data-md="{escape(n)}"><div class="meta"><span>{tag}  /  {i+1:02d}　{here}</span>'
         f'<a href="{escape(n)}" download>原始 Markdown</a></div>'+section(n,byfile)+
         '<div class="pager">'+jump(i-1,'上一节')+jump(i+1,'下一节')+'</div></article>')
    tpl=(HERE/'inputs/book.html').read_text(encoding='utf-8-sig')
    for tag,items in [('PAGES',top),('NOTES',extra),('OPTIONS',options),('TEXT',body)]:
        token='@@'+tag+'@@'
        require(tpl.count(token)==1)
        tpl=tpl.replace(token,'\n'.join(items))
    (HERE/'实验报告.html').write_bytes(tpl.encode())
    print('Reading copy:',len(top),'chapters and',len(extra),'dated design notes')
if __name__=='__main__':build()
