/* Optional local UI test. Use Playwright and a Chromium browser. No network access. */
const fs = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const destination = process.argv[2]
const shot = async (page,name) => {
  if (destination) await page.screenshot({path:path.join(destination,name+'.png')})
}
const selector=id=>'#'+id
async function test(){
 const edge=process.env.SOC_BROWSER || ''
 const browser=await chromium.launch({headless:true,executablePath:fs.existsSync(edge)?edge:undefined,args:['--disable-background-networking','--no-first-run']})
 try{
  const page=await browser.newPage({viewport:{width:1480,height:1000},acceptDownloads:true})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  await page.route(/^https?:/,route=>route.abort())
  const local=pathToFileURL(path.join(__dirname,'实验结果查询.html')).href
  await page.goto(local)
  const choose=(key,value)=>page.locator(selector(key)).selectOption(value)
  const rows=()=>page.locator('#body tr[data-key]').count()
  const click=id=>page.locator(selector(id)).click()
  const tab=name=>page.locator('nav button[data-page="'+name+'"]').click()
  assert.equal(await rows(),12)
  assert.equal(await page.locator('#detail .id').innerText(),'confirm1-original-rt')
  await shot(page,'soc-grid')
  await page.locator('#ledger summary').click()
  assert.match(await page.locator('#ledger').innerText(),/690,409 = 27 \+ 495,630 \+ 20 × 9,738 − 8/)
  await page.locator('#ledger summary').click()
  await choose('ctl','双段确认')
  assert.equal(await rows(),4)
  await choose('pol','G')
  assert.equal(await rows(),2)
  await choose('ph','半行')
  assert.equal(await rows(),1)
  assert.match(await page.locator('#detail').innerText(),/confirm2-half-guard1024/)
  assert.match(await page.locator('#detail').innerText(),/12,552/)
  await click('failures')
  assert.equal(await rows(),0)
  await click('clear')
  const all=await rows()
  assert.ok(all>=34)
  await page.locator('th [data-col=total]').click()
  const observed=await page.locator('#body tr td:nth-child(5)').allTextContents()
  assert.equal(observed.length,all)
  const counts=observed.map(v=>Number(v.replaceAll(',','')))
  assert.ok(counts.every((n,i)=>i===0||counts[i-1]>=n))
  await choose('stage','1')
  await click('failures')
  assert.equal(await rows(),3)
  await page.locator('.rowname').last().click()
  assert.match(await page.locator('#detail').innerText(),/未通过/)
  const [download]=await Promise.all([page.waitForEvent('download',{timeout:8000}),click('download')])
  const csv=fs.readFileSync(await download.path(),'utf-8')
  assert.equal(csv.charCodeAt(0),0xfeff)
  assert.equal(csv.trimEnd().split('\n').length,4)
  await click('clear')
  const stages=await page.locator('#stage option').evaluateAll(xs=>xs.map(x=>x.value))
  const sizes={'1':14,'2':8,'3':12,'4A':32,'4S':36,'4B':8,'1B':20,'4C':48,'3B':49,'1C':4,'4E':16}
  for (const s of stages.filter(Boolean)) {
    await choose('stage',s)
    assert.equal(await rows(),sizes[s])
    if(s==='4B')assert.match(await page.locator('#detail').innerText(),/68 ms/)
    if(s==='1B'){
      await choose('warm','统一 RT')
      assert.equal(await rows(),18)
    }
    if(s==='4C'){
      await choose('grain','按行')
      assert.equal(await rows(),24)
      await choose('cycles','47')
      assert.equal(await rows(),12)
    }
    await click('clear')
  }
  const isFull=all===247
  if(isFull){
    assert.equal(stages.length,12)
    assert.match(csv,/台式机包内单跑目录/)
    assert.match(csv,/核3 混跑提交指令/)
    assert.match(csv,/runs\/phase-reversal-stage1\./)
    assert.ok(await page.evaluate(()=>new Set(source.map(r=>r.evidence)).size===247 &&
      new Set(source.map(r=>r.baseline_evidence)).size===11 && source.every(r=>
      ['evidence','baseline_evidence'].every(f=>/^r\/[0-9]{3}$/.test(r[f])) &&
      ['run','baseline_run'].every(f=>r[f].startsWith('runs/')) &&
      ['stats_sha256','baseline_stats_sha256'].every(f=>/^[a-f0-9]{64}$/.test(r[f])) &&
      [0,1,2,3].every(i=>Math.abs(r['mixInst'+i]/r['baseInst'+i]-r['cpu'+i+'_ratio'])<1e-14))))
    await choose('stage','3')
    await page.locator('#body .rowname').nth(await page.evaluate(()=>filtered.findIndex(r=>r.case==='confirm1-original-rt'))).click()
    await page.locator('#basisFiles summary').click()
    assert.match(await page.locator('#basisFiles').innerText(),/r\/028/)
    assert.match(await page.locator('#basisFiles').innerText(),/r\/349/)
    assert.match(await page.locator('#basisFiles').innerText(),/confirm1-original-rt\/attempt-02/)
    await page.locator('#basisFiles').scrollIntoViewIfNeeded()
    await shot(page,'soc-location')
    await click('clear')
    await choose('stage','2')
    await page.locator('#body .rowname').nth(await page.evaluate(()=>filtered.findIndex(r=>r.case==='original-original-rt'))).click()
    await page.locator('#basisFiles summary').click()
    assert.match(await page.locator('#basisFiles').innerText(),/r\/357/)
    assert.equal(await page.locator('#proof').count(),0)
    await click('clear')
    await choose('stage','4B')
    await page.locator('#basisFiles summary').click()
    for(const w of [320,390,810,1140,1480]){
      await page.setViewportSize({width:w,height:900})
      await page.locator('#basisFiles').scrollIntoViewIfNeeded()
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth<=1))
      if(w===320)await shot(page,'soc-location-phone')
    }
    await click('clear')
    await click('failures')
    assert.equal(await rows(),7)
    for (const b of await page.locator('#body .rowname').all()) {
      await b.click()
      assert.match(await page.locator('#lossReason').innerText(),/当前未达标用例减去对照/)
    }
    await click('clear')
    await choose('stage','4E')
    await choose('ph','原相位')
    await choose('pol','RT')
    assert.equal(await rows(),4)
    for (const b of await page.locator('#body .rowname').all()) {
      await b.click()
      assert.match(await page.locator('#warmEffect').innerText(),/\+9,304 块/)
      assert.match(await page.locator('#warmEffect').innerText(),/第 4 段/)
    }
    await click('clear')
    const maps=await page.evaluate(()=>controller.map((v,i)=>{
      if(!v)return null
      const core=[0,1,2,3].map(k=>Array.from(v.mask,c=>Number(Boolean(parseInt(c,16)&(1<<k)))).reduce((a,b)=>a+b,0))
      return v.mask.length===340 && v.low.every((num,k)=>num===core[k]) && Array.from(v.mask).filter(c=>c!=='0').length===source[i].low_slices
    }))
    assert.equal(maps.filter(Boolean).length,96)
    assert.ok(maps.every(x=>x!==false))
    await choose('stage','4A')
    await page.locator('#mem summary').click()
    assert.match(await page.locator('#mem').innerText(),/DRAM 读 .* 写 GB/)
    assert.match(await page.locator('#mem').innerText(),/同一核连续低段最长/)
    await click('clear')
    const allSegments=await page.evaluate(()=>thresholds.every(({bits,num,fixes},i)=>{
      const r=source[i]
      const data=Array.from(bits,x=>parseInt(x,16))
      const counts=[0,1,2,3].map(k=>data.filter(b=>b&(1<<k)).length)
      return bits.length===r.ms*10 && counts.every((q,j)=>q===num[j]) &&
        data.filter(Boolean).length===r.low_slices && counts.reduce((a,b)=>a+b)===r.low_core_slices &&
        fixes.length===(r.old_low_core_slices-r.low_core_slices)&&fixes.every(([s,k,a,b])=>s>0&&s<=bits.length&&!(data[s-1]&(1<<k))&&a*10===b*9)
    }))
    assert.ok(allSegments)
    await choose('stage','3')
    await choose('ctl','固定 24')
    await choose('ph','原相位')
    await choose('pol','RT')
    assert.equal(await rows(),1)
    await page.locator('#ipcAudit summary').click()
    await click('jumpFix')
    assert.match(await page.locator('#ipcRead').innerText(),/CPU 2 的 1,647 \/ 1,830/)
    assert.equal(await page.locator('#ipcJump').inputValue(),'230')
    await page.locator('#ipcJump').fill('1')
    await page.locator('#ipcJump').press('Enter')
    await click('jumpLow')
    assert.match(await page.locator('#ipcRead').innerText(),/低于 90% 的核为 CPU/)
    const [low]=await Promise.all([page.waitForEvent('download',{timeout:8000}),click('saveLow')])
    const contents=fs.readFileSync(await low.path(),'utf8').trim().split('\n')
    assert.equal(contents.length,341)
    assert.match(contents[230],/CPU2/)
    await shot(page,'soc-low')
    await click('clear')
    await choose('stage','4B')
    await page.locator('#ipcAudit summary').click()
    await page.locator('#ipcJump').fill('680')
    await page.locator('#ipcJump').press('Enter')
    assert.match(await page.locator('#ipcRead').innerText(),/67.9–68.0 ms/)
    const [longLow]=await Promise.all([page.waitForEvent('download',{timeout:8000}),click('saveLow')])
    assert.equal(fs.readFileSync(await longLow.path(),'utf8').trim().split('\n').length,681)
    await click('clear')
    await choose('stage','3')
    await page.locator('#origins summary').click()
    assert.match(await page.locator('#origins').innerText(),/共享缓存写回/)
    assert.ok(await page.evaluate(()=>controller.every(v=>!v||(['readers','writers'].every((k,i)=>{
      const total=v[k].reduce((a,b)=>a+b,0)
      return Math.abs(total/34e6-v[i?'write_GBps':'read_GBps'])<1e-7
    })&&v.waits.length===4&&v.waits.every(n=>n>0)))))
    await page.locator('#ipcAudit summary').click()
    await page.locator('#mem summary').click()
    for(const w of [320,390,810,1140,1480]){
      await page.setViewportSize({width:w,height:900})
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth<=1))
    }
    await click('clear')
    const seen=await page.evaluate(()=>source.map((r,i)=>[r.origin,!!jobs[i],reports[r.stage]]))
    assert.equal(seen.filter(x=>x[1]).length,243)
    assert.ok(seen.every(([a,b,c])=>!!c&&((a==='新仿真')===b)))
    await choose('stage','3')
    await page.locator('#proof summary').click()
    assert.match(await page.locator('#proof').innerText(),/退出码 0/)
    assert.equal(await page.locator('#proof code').count(),2)
    assert.ok((await page.locator('#proof code').allTextContents()).every(k=>/^[0-9a-f]{64}$/i.test(k)))
    await click('clear')
    const balances=await page.evaluate(()=>source.every((r,i)=>flows[i]!=null&&flows[i].slice(0,4).reduce((a,b)=>a+b,0)===r.grants&&flows[i][0]+flows[i][1]===20*r.total+flows[i][4]))
    assert.ok(balances)
    const links=await page.locator('a[href]').evaluateAll(ns=>ns.map(x=>x.getAttribute('href')))
    for(const item of links.filter(n=>!n.startsWith('#')))assert.ok(fs.existsSync(path.join(__dirname,item)),item)
  }
  const hasControls=stages.includes('4S')
  if(hasControls){
    await tab('pairs')
    const [plotData]=await Promise.all([page.waitForEvent('download',{timeout:8000}),page.getByRole('link',{name:'下载四种策略作图表'}).click()])
    const plotBytes=fs.readFileSync(await plotData.path())
    assert.ok(plotBytes.equals(fs.readFileSync(path.join(__dirname,'四种策略作图表.csv'))))
    assert.equal(plotBytes.toString('utf-8').trimEnd().split('\n').length,13)
    assert.equal(await page.getByRole('link',{name:'汇报取数指南'}).getAttribute('href'),'汇报取数指南.md')
    assert.equal(await page.locator('#pickGroup option').count(),20)
    for(let i=0;i<20;i++){
      await choose('pickGroup',String(i))
      assert.equal(await page.locator('#pairRows tr').count(),4)
      assert.equal(await page.locator('#decisionRows tr').count(),2)
      if(isFull){
        const list=await page.evaluate(()=>choice().idx.slice(0,2).map(i=>{
          const n=parseInt(controller[i].mask[Number(document.getElementById('pickStep').value)-1],16)
          return n?'CPU '+[1,2,4,8].map((v,k)=>(v&n)?String(k):'').filter(Boolean).join('、'):'无'
        }))
        assert.deepEqual(await page.locator('#decisionRows td:last-child').allTextContents(),list)
      }
      assert.match(await page.locator('#pairExplain').innerText(),/第一次决定不同/)
      const p=await page.locator('#decisionRows td:nth-child(7)').allTextContents()
      assert.equal(parseInt(p[0],10)-parseInt(p[1],10),4)
      await choose('pickBase','2')
      assert.match(await page.locator('#compareStatus').innerText(),/固定 24/)
      await choose('pickBase','3')
      assert.match(await page.locator('#compareStatus').innerText(),/固定 36/)
      await choose('pickBase','0')
      await click('pairNext')
      await click('pairPrev')
      await click('pairEnd')
      assert.match(await page.locator('#pairExplain').innerText(),/没有应用/)
      await click('pairFirst')
      assert.match(await page.locator('#pairExplain').innerText(),/第一次决定不同/)
    }
    await choose('pickGroup','0')
    assert.match(await page.locator('#compareStatus').innerText(),/139\.41%/)
    await shot(page,'soc-pairs')
    await tab('study')
  }
  if(stages.includes('4A')){
    await choose('stage','4A')
    assert.equal(await rows(),32)
    await choose('fps','90')
    assert.equal(await rows(),12)
    await choose('seed','2')
    assert.equal(await rows(),4)
    await choose('pol','G')
    await choose('ctl','双段确认')
    assert.equal(await rows(),1)
    assert.match(await page.locator('#detail').innerText(),/地址种子 2/)
  }
  if(stages.includes('4C')){
    await choose('stage','4C')
    assert.equal(await rows(),48)
    await choose('cycles','47')
    await choose('grain','按行')
    await choose('pol','RT')
    await choose('ph','半行')
    assert.equal(await rows(),3)
    await choose('ctl','双段确认')
    assert.equal(await rows(),1)
    assert.match(await page.locator('#detail').innerText(),/47 周期，按行/)
  }
  if(stages.includes('1B')){
    await choose('stage','1B')
    await choose('warm','统一 RT')
    assert.equal(await rows(),18)
  }
  if(stages.includes('1C')){
    await choose('stage','1C')
    assert.ok(await page.locator('#pol').isHidden())
    assert.match(await page.locator('#detail').innerText(),/G \+ RR 仲裁/)
    await choose('ph','半行')
    assert.equal(await rows(),2)
    await choose('ctl','RT 轨迹')
    assert.equal(await rows(),1)
  }
  if(stages.includes('3B')){
    await choose('stage','3B')
    for (const [k,n] of [['C2 原序',20],['同机会重排',20],['保持相邻变化',9]]) {
      await choose('ctl',k)
      assert.equal(await rows(),n)
    }
  }
  if(stages.includes('4E')){
    await choose('stage','4E')
    await choose('warm','整块')
    await choose('grain','按行')
    assert.equal(await rows(),4)
  }
  await click('clear')
  await tab('trace')
  await click('middle')
  assert.match(await page.locator('#event').innerText(),/\+84 块/)
  if(isFull){
    assert.ok(await page.locator('#obs').isVisible())
    assert.equal(await page.locator('#observedRows td').count(),18)
    assert.ok(!(await page.locator('#observedRows').innerText()).includes('NaN'))
    assert.ok(await page.evaluate(()=>Object.values(observations).every(z=>z.length===340&&z.every(x=>x.length===8&&x.slice(0,6).every(Number.isFinite)))))
  }
  await click('turn')
  assert.match(await page.locator('#event').innerText(),/-20 块/)
  await click('first')
  assert.match(await page.locator('#sliceRows').innerText(),/24 → 28/)
  assert.match(await page.locator('#sliceRows').innerText(),/1\.1235/)
  await click('end')
  assert.match(await page.locator('#event').innerText(),/-3,566 块/)
  await choose('phase','original')
  assert.match(await page.locator('#cursorLabel').innerText(),/第 3 段/)
  await click('turn')
  assert.match(await page.locator('#cursorLabel').innerText(),/第 232 段/)
  assert.match(await page.locator('#event').innerText(),/还剩 103 次机会/)
  await click('next')
  assert.match(await page.locator('#event').innerText(),/还剩 15 次机会/)
  await click('end')
  assert.match(await page.locator('#event').innerText(),/\+6,911 块/)
  await choose('phase','half')
  await shot(page,'soc-trace')
  await tab('graphs')
  const names=await page.locator('#chart option').allTextContents()
  assert.ok(names.length>=5)
  for(let i=0;i<names.length;i++){
    await choose('chart',{index:i})
    await page.locator('#art').evaluate(x=>x.decode())
    assert.ok(await page.locator('#art').evaluate(x=>x.naturalWidth>1000))
  }
  for(const width of [1366,1140,810,390,320]){
    await page.setViewportSize({width,height:880})
    for(const t of ['study','graphs','trace','method',...(hasControls?['pairs']:[])]){
      await tab(t)
      const extra=await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth)
      assert.ok(extra<=1,JSON.stringify({width,t,extra}))
      if(width===390&&t==='trace')await shot(page,'soc-phone')
    }
  }
  assert.deepEqual(errors,[])
  console.log(JSON.stringify({records:all,figures:names.length,filters:'ok',filteredCSVRows:3,plotCSVRows:12,timeline:'ok',compareInputs:hasControls?20:0,widths:[1480,1366,1140,810,390,320],pageErrors:errors}))
 }finally{await browser.close()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
