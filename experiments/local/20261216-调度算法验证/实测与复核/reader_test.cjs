// Optional UI smoke test using Playwright with a local browser, never contacts external sites.
const { chromium } = require("playwright")
const { pathToFileURL, fileURLToPath } = require("node:url")
const { existsSync } = require("node:fs")
const { join } = require("node:path")
const os = require('node:os')
const assert=require('node:assert/strict')
async function main(){
 const executablePath=process.env.SOC_CHROMIUM || undefined
 const b=await chromium.launch({headless:true,executablePath})
 const failed=[]
 try{
  const p=await b.newPage({viewport:{width:1240,height:930},colorScheme:"light",offline:true})
  p.on('pageerror',err=>failed.push(String(err)))
  p.on('request',req=>{if(!req.url().startsWith('file:'))failed.push(req.url())})
  await p.goto(pathToFileURL(join(__dirname,"实验结果查询.html")).href)
  const t=async x=>p.locator(x).textContent({timeout:2000})
  console.log(await t('#point'))
  if(failed.length)throw Error(failed.join(','))
  assert.match(await t('#point'),/151.*0、2.*16/)
  assert.match(await t('#answer'),/固定 24.*54,179/)
  assert.equal(await p.locator('tr.live').count(),1)
  await p.screenshot({path:join(os.tmpdir(),'soc-4144-table.png'),fullPage:true})
  let seen=0,tests=0
  const n=await p.locator('#tabs button').count()
  const refs=new Set()
  for(let i=0;i<n;i++){
   await p.locator('#tabs button').nth(i).click()
   const total=await p.locator('#condition option').count()
   for(let j=0;j<total;j++){
    await p.selectOption('#condition',String(j))
    for(let s of ['5','10','20','100']){
     await p.selectOption('#budget',s)
     const report=await p.evaluate(()=>{
       const data=JSON.parse(document.querySelector('#data').textContent)
       const idx=Array.from(document.querySelectorAll('#tabs button')).findIndex(b=>b.getAttribute('aria-pressed')=='true')
       const c=data.tabs[idx].choices[+document.querySelector('#condition').value].rows
       const good=c.filter(r=>!r.control&&r.cpu.every(x=>x>=.90)&&r.lost.every(x=>x===0)&&r.low*100<=400*Number(document.querySelector('#budget').value))
       const win=good.filter(r=>r.tile===Math.max(...good.map(v=>v.tile))).map(r=>r.k)
       const actual=[...document.querySelectorAll('.best')].map(tr=>tr.dataset.case)
       return [win.sort(),actual.sort()]
     })
     assert.deepEqual(report[0],report[1]);tests++
    }
    for(let o of ['low','core','throughput','source'])await p.selectOption('#order',o)
    const cs=await p.evaluate(()=>{
      const errors=[]
      const sources=new Set()
      const detail=JSON.parse(document.querySelector('#data').textContent).runs
      const rows=[...document.querySelectorAll('#rows tr')]
      for(const tr of rows){
       tr.querySelector('button').click()
       for(const a of document.querySelectorAll('a[href]'))sources.add(a.href)
       const raw=detail[tr.dataset.case]
       if(raw.widths && raw.widths.some(Boolean) && !document.querySelector('#device').textContent.includes(raw.widths.join("、")))errors.push(tr.dataset.case)
       if(document.querySelectorAll('#cpus tr').length!==4||!document.querySelector('#pointer').textContent.includes(tr.dataset.case))errors.push(tr.dataset.case)
       const slider=document.querySelector('#when')
       for(const q of [0,150,399]){
          slider.value=q;slider.dispatchEvent(new Event("input"))
          const text=document.querySelector('#point').textContent
          if(!text.includes('第 '+(q+1)+' 段')||text.match(/NaN|undefined/))errors.push(tr.dataset.case)
          if(raw.gate&&!text.includes('暂停 NPU 0 共 '+5*parseInt(raw.gate[0][q],21)+' μs、NPU 1 共 '+5*parseInt(raw.gate[1][q],21)+' μs'))errors.push(tr.dataset.case)
       }
      }
      return [rows.length,errors,Array.from(sources)]
    })
    assert.deepEqual(cs[1],[]);seen+=cs[0]
    for(const u of cs[2])refs.add(u)
   }
  }
  for(const u of refs){
    const url=new URL(u)
    assert.equal(url.protocol,"file:")
    const file=fileURLToPath(url)
    assert.ok(existsSync(file),"Missing reference "+file)
  }
  console.log("Verified",refs.size,"local links")
  for(const w of [1280,880,390,320]){
    await p.setViewportSize({width:w,height:850})
    const dims=await p.evaluate(()=>[document.documentElement.scrollWidth,document.documentElement.clientWidth])
    assert.equal(dims[0],dims[1])
    assert.ok(await p.locator('#mainTable').evaluate(t=>t.scrollWidth<=t.parentElement.clientWidth+1))
  }
  await p.emulateMedia({colorScheme:"dark"})
  await p.screenshot({path:join(os.tmpdir(),'soc-4144-mobile.png'),fullPage:true})
  await p.setViewportSize({width:1250,height:1000})
  await p.emulateMedia({colorScheme:"light"})
  await p.goto(pathToFileURL(join(__dirname,"单次干预对照.html")).href)
  await p.selectOption('#core','1')
  const pulse=await p.evaluate(()=>{
    let count=0
    const errors=[],links=new Set()
    const el=id=>document.getElementById(id)
    const choose=(id,x)=>{const e=el(id);e.value=x;e.dispatchEvent(new Event('change'))}
    const d=JSON.parse(el('pulseData').textContent)
    for(const [key,entry] of Object.entries(d)){
      choose('load',key)
      for(const [t,items] of Object.entries(entry.entries)){
        choose('onset',t)
        for(const [w,frame] of Object.entries(items)){
          choose('width',w)
          for(const policy of (entry.stage==='44A'?['b','r']:['b'])){
            choose('borrow',policy)
            for(let i=0;i<4;i++){
              choose('core',String(i))
              const chosen=el('matrix').querySelector('tr.picked')
              const actual=Array.from(chosen.querySelectorAll('td'),e=>e.textContent.replaceAll(',',''))
              const z=frame.counts[i]
              const verdict='direction_'+policy
              const keys=entry.stage==='43B'?['u','a','b01']:['u','a',policy+'0',policy+'1','b01']
              if(!keys.every((k,j)=>String(z[k])===actual[j])||chosen.querySelector('th').textContent!=='CPU '+i)errors.push([key,t,w,i,policy,'count'])
              const answer=el('finding').textContent
              if(!answer.includes('CPU '+i)||/NaN|undefined/.test(document.body.textContent.split('<script')[0].slice(0,950)))errors.push([key,t,w,i,policy,'display'])
              if(el('delivery').hidden!==(!Object.keys(frame.service).length))errors.push([key,t,w,i,policy,'traffic'])
              if(el('bankPanel').hidden!==el('delivery').hidden||el('swapInfo').hidden!==(entry.stage!=='44B'))errors.push([key,t,w,i,'read-panel'])
              if(Boolean(el('pending').textContent)!==keys.some(k=>Boolean(frame.residual[k])))errors.push([key,t,w,i,'residual'])
              if(z[verdict]&&!(z[verdict]==='tie'?answer.includes('难以区分'):answer.includes('挡 NPU '+z[verdict])))errors.push([key,t,w,i,policy,'verdict'])
              if(!el('delivery').hidden){
                const m=[...el('traffic').querySelectorAll('tbody tr')]
                if(m.length!==4)errors.push([key,t,w,i,'service rows'])
                const ns=m.map(row=>Array.from(row.querySelectorAll('td'),cell=>Number(cell.textContent.replaceAll(',',''))))
                if(ns.some(data=>data[6]!==data.slice(0,5).reduce((s,x)=>s+x,0)))errors.push([key,t,w,i,'traffic totals'])
                const measurements=[...el('readings').querySelectorAll('tbody tr')]
                if(measurements.length!==4)errors.push([key,t,w,i,'read rows'])
                const cols=keys.slice(1)
                for(const [j,row] of measurements.entries()){
                  const cmp=frame.reads[cols[j]][i]
                  const nums=Array.from(row.querySelectorAll('td'),cell=>cell.textContent.replaceAll(',',''))
                  if(nums[0]!==String(cmp?.[0]||0)||nums[5]!==(!cmp?'—':(cmp[4]/cmp[0]/1000).toFixed(2)+' ns'))errors.push([key,t,w,i,'reading',j])
                }
              }
              for(const link of document.querySelectorAll('a'))if(!link.closest('[hidden]'))links.add(link.href)
              count++
            }
          }
        }
      }
    }
    return {count,links:[...links],errors}
  })
  assert.deepEqual(pulse.errors.slice(0,10),[])
  for(const link of pulse.links)assert.ok(existsSync(fileURLToPath(link)),link)
  console.log('Verified',pulse.count,'pulse selections and',pulse.links.length,'links')
  if(await p.locator('option[value="HDn"]').count()){
    await p.selectOption('#load','HDn')
    await p.selectOption('#core','0')
    await p.selectOption('#onset','1500')
    assert.match(await t('#pending'),/仍有旧请求/)
    assert.match(await t('#swapInfo'),/方向翻转/)
    await p.selectOption('#onset','6500')
    assert.match(await t('#swapInfo'),/5.624/)
    assert.equal(await t('#pending'),'')
    await p.screenshot({path:join(os.tmpdir(),'soc-4144-bank.png'),fullPage:true})
    for(const w of [740,390,320]){
      await p.setViewportSize({width:w,height:920})
      const dim=await p.evaluate(()=>[document.documentElement.scrollWidth,document.documentElement.clientWidth])
      assert.equal(dim[0],dim[1])
    }
    await p.setViewportSize({width:1250,height:1000})
  }
  await p.selectOption('#load','D')
  await p.selectOption('#onset','5000')
  await p.selectOption('#width','50')
  await p.selectOption('#core','1')
  assert.match(await t('#meaning'),/27,475/)
  await p.screenshot({path:join(os.tmpdir(),'soc-4144-pulse.png'),fullPage:true})
  for(const w of [1280,740,390,320]){
    await p.setViewportSize({width:w,height:860})
    const dims=await p.evaluate(()=>[document.documentElement.scrollWidth,document.documentElement.clientWidth])
    assert.equal(dims[0],dims[1])
  }
  await p.emulateMedia({colorScheme:'dark'})
  await p.screenshot({path:join(os.tmpdir(),'soc-4144-pulse-mobile.png'),fullPage:true})
  await p.emulateMedia({colorScheme:'light'})
  await p.setViewportSize({width:1360,height:970})
  await p.goto(pathToFileURL(join(__dirname,"实验报告.html")).href)
  const ids=await p.locator('article').evaluateAll(nodes=>nodes.map(v=>v.id))
  assert.ok(ids.length>=33)
  const book=await p.evaluate(()=>({
      pictures:Array.from(document.querySelectorAll('img')).map(a=>a.naturalWidth),
      urls:[...new Set(Array.from(document.links).map(a=>a.href).filter(u=>!u.includes('#')))],
      tables:document.querySelectorAll('article table').length
  }))
  assert.ok(book.tables>24 && book.pictures.length>=17 && book.pictures.every(n=>n>=500))
  for(const link of book.urls)assert.ok(existsSync(fileURLToPath(link)),link)
  const direct=await p.locator("article a[href*='实验结果查询.html#']").evaluateAll(a=>[...new Set(a.map(x=>x.href))])
  assert.ok(direct.length>=8)
  const inspect=await b.newPage({viewport:{width:1230,height:970},offline:true})
  inspect.on('pageerror',e=>failed.push(String(e)))
  inspect.on('request',req=>{if(!req.url().startsWith('file:'))failed.push(req.url())})
  for(const url of direct){
    const [key,segment]=new URL(url).hash.slice(1).split('/')
    await inspect.goto(url)
    await inspect.waitForFunction(([k,n])=>document.querySelector("tr.live")?.dataset.case===k && document.querySelector("#point").textContent.startsWith("第 "+n+" 段"),[key,segment],{timeout:4000})
    const msg=await inspect.locator("#point").textContent()
    if(key==="e75HDn-bank")assert.match(msg,/定向限制 0/)
    if(key==="e75HDn-active")assert.match(msg,segment==='3'?/定向限制 0/:/无法区分，轮换/)
    if(key==="e75HDn-fixed28")assert.match(await inspect.locator('#cpus').textContent(),/86\.880%/)
    if(key==="e75SDn-fixed28")assert.match(await inspect.locator('#cpus').textContent(),/90\.682%/)
    if(key==="e75HDn-bank")await inspect.screenshot({path:join(os.tmpdir(),'soc-4144-direct.png')})
  }
  await inspect.close()
  console.log('Verified direct case and time links',direct.length)
  await p.locator("a[data-page='s43b']").click()
  assert.equal(await p.locator('article:visible').getAttribute('id'),'s43b')
  await p.locator("#notes summary").click()
  await p.locator("a[data-page='p16']").click()
  assert.equal(await p.locator('article:visible').getAttribute('id'),'p16')
  const widths=[1360,740,390,320]
  const failedCases=await p.evaluate(async(ids)=>{
     const f=[]
     for(const id of ids){
         history.replaceState(null,'','#'+id)
         window.dispatchEvent(new Event('hashchange'))
         const node=document.getElementById(id)
         if(node.hidden || document.querySelectorAll('article:not([hidden])').length!==1 || document.querySelector('#pick').value!==id
          ||document.querySelector("aside a[aria-current]").dataset.page!==id || !node.querySelector('h1'))f.push(id)
     }
     return f
  },ids)
  assert.deepEqual(failedCases,[])
  for(const w of widths){
   await p.setViewportSize({width:w,height:970})
   const over=await p.evaluate((ids)=>{
     const f=[]
     for(const id of ids){
      history.replaceState(null,'','#'+id)
      window.dispatchEvent(new Event('hashchange'))
      const dx=document.documentElement.scrollWidth-document.documentElement.clientWidth
      if(dx>0)f.push([id,dx])
     }
     return f
   },ids)
   assert.deepEqual(over,[])
   if(w<=740)await p.selectOption('#pick',ids[0])
   else await p.locator("a[data-page='"+ids[0]+"']").click()
   await p.waitForSelector('#'+ids[0]+':visible')
   if(w===1360||w===390)await p.screenshot({path:join(os.tmpdir(),'soc-4144-book-'+w+'.png')})
  }
  await p.emulateMedia({colorScheme:'dark'})
  await p.selectOption('#pick','s43a')
  await p.waitForSelector('#s43a:visible')
  await p.screenshot({path:join(os.tmpdir(),'soc-4144-book-dark.png')})
  console.log('Offline book verified',ids.length,'chapters',book.urls.length,'local targets',book.pictures.length,'images',book.tables,'tables, widths',widths)
  assert.deepEqual(failed,[])
  console.log('Offline UI checks passed, rows',seen,'budget tests',tests,'views',n,'sample screenshots',os.tmpdir())
 }finally{await b.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
