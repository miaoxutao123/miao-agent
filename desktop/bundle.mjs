import { build } from 'esbuild'
import { copyFile } from 'node:fs/promises'
await build({
  entryPoints:['src/main.tsx'], bundle:true, minify:true, target:'es2022',
  outfile:'dist/app.js', define:{'process.env.NODE_ENV':'"production"'}
})
await copyFile('index.html', 'dist/index.html')
await copyFile('src/microphone.js','dist/microphone.js')
