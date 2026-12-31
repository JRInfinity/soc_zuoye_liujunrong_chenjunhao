/* Optional high-resolution image export. SVG remains the editable source. */
const fs = require('node:fs')
const path = require('node:path')
const sharp = require('sharp')
const dst = path.join(__dirname,'图表')
async function render(){
  const match=process.argv.slice(2)
  const entries=fs.readdirSync(dst).filter(name=>name.endsWith('.svg')&&(!match.length||match.some(x=>name.startsWith(x+'-'))))
  if(!entries.length)throw new Error('No selected SVG file')
  for(const name of entries){
    const p=path.join(dst,name)
    const {width,height}=await sharp(p).metadata()
    const to=p.replace(/\.svg$/i,'.png')
    const m=await sharp(p,{density:144}).png({compressionLevel:9}).toFile(to)
    if(m.width!==width*2 || m.height!==height*2) throw new Error('Wrong dimensions '+name)
    console.log(name,m.width,m.height,m.size)
  }
}
render().catch(e=>{console.error(e);process.exitCode=1})
