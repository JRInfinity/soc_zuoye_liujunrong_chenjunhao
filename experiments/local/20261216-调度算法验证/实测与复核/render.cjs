// Optional, offline PNG export. Use Node with the sharp package. Inputs remain editable SVG.
const {readdirSync}=require("node:fs")
const {join}=require("node:path")
const sharp=require("sharp")
const folder=join(__dirname,"图表")
async function main() {
  const ids=process.argv.slice(2)
  const names=readdirSync(folder).filter(n=>n.endsWith(".svg")&&(!ids.length||ids.includes(n.split("-")[0])))
  if(!names.length) throw Error("No matching plots")
  for(const file of names) {
    const src=join(folder,file)
    const target=src.slice(0,-4)+".png"
    const {width,height}=await sharp(src).metadata()
    const info=await sharp(src,{density:144}).png({compressionLevel:9}).toFile(target)
    if(width*2!==info.width||height*2!==info.height)throw Error(file)
    console.log(file,info.width,info.height,info.size)
  }
}
main().catch(e=>{console.error(e);process.exitCode=1})
