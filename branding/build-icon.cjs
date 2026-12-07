// Optional developer step. The ICO and PNG are already included in the source release.
const fs = require('node:fs'), path=require('node:path'), sharp=require('sharp')
const dir=__dirname
async function render() {
  const svg=fs.readFileSync(path.join(dir,'midway.svg'),'utf8')
  const sizes=[16,20,24,32,40,48,64,96,128,256]
  const pngs=[]
  for (const s of [...sizes,512]) {
    const text=s<32?svg.replace(/<g id="detail">.*?<\/g>/s,''):svg
    const p=await sharp(Buffer.from(text),{density:180}).resize(s,s).png({compressionLevel:9}).toBuffer()
    if(s===512) fs.writeFileSync(path.join(dir,'midway.png'),p)
    else pngs.push(p)
  }
  const hdr=Buffer.alloc(6+16*sizes.length)
  hdr.writeUInt16LE(1,2); hdr.writeUInt16LE(sizes.length,4)
  let at=hdr.length
  for(const [i,s] of sizes.entries()) {
    const off=6+i*16
    hdr[off]=hdr[off+1]=s===256?0:s
    hdr.writeUInt16LE(1,off+4);hdr.writeUInt16LE(32,off+6)
    hdr.writeUInt32LE(pngs[i].length,off+8);hdr.writeUInt32LE(at,off+12)
    at+=pngs[i].length
  }
  fs.writeFileSync(path.join(dir,'midway.ico'), Buffer.concat([hdr,...pngs]))
}
render().catch(err=>{console.error(err);process.exitCode=1})
