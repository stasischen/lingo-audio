"""Build a self-contained private trial page with existing recordings embedded."""
import argparse
import base64
import hashlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('timings', type=Path)
    parser.add_argument('voice_dir', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = json.loads(args.timings.read_text())
    for row in data['examples']:
        raw = (args.voice_dir / row['clip']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row['sha256']:
            raise ValueError(f"recording changed: {row['id']}")
        row['mp3'] = base64.b64encode(raw).decode()
    args.output.write_text(HTML.replace('__DATA__', json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')))


HTML = '''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>例句句塊 30 句試聽</title>
<style>body{font:16px system-ui,sans-serif;max-width:900px;margin:auto;padding:24px;color:#243e35;background:#f7f6ef}h1{font-size:25px}article{background:white;padding:16px;margin:12px 0;border:1px solid #d6dfd6;border-radius:12px}button{font:inherit;margin:4px;padding:9px 12px;border:1px solid #b0c8b5;border-radius:7px;background:#eef5ef;color:#254d37;cursor:pointer}button:disabled{color:#777;background:#eee;border-color:#ddd;cursor:default}small{color:#666}button.playing{background:#428260;color:white}p{line-height:1.55}</style>
<h1>例句句塊 30 句試聽</h1><p>點整句或句塊試聽原錄音。灰色句塊未通過獨立辨識檢查，沒有播放。機器辨識合格仍需確認有無切到前後字。</p><p id="stats"></p><main></main>
<script>
const data=__DATA__;
const chunks=data.examples.flatMap(row=>row.chunks);
document.querySelector('#stats').textContent=`${data.examples.length} 句，${chunks.filter(c=>c.status==='machine-pass').length} / ${chunks.length} 句塊通過機器檢查`;
let current;
async function play(row,chunk,button){
 if(current){const old=current; current=null; old.button.classList.remove('playing'); await old.context.close().catch(()=>{});}
 const context=new AudioContext(); const token={context,button}; current=token;
 button.classList.add('playing');
 try{await context.resume(); const bytes=Uint8Array.from(atob(row.mp3),c=>c.charCodeAt(0));
 const buffer=await context.decodeAudioData(bytes.buffer); if(current!==token)return;
 const source=context.createBufferSource();source.buffer=buffer;source.connect(context.destination);
 source.onended=()=>{if(current!==token)return;current=null;button.classList.remove('playing');context.close();};
 if(chunk)source.start(0,chunk.startMs/1000,(chunk.endMs-chunk.startMs)/1000);else source.start();
 }catch{if(current===token){current=null;button.classList.remove('playing');context.close().catch(()=>{});}}
}
for(const row of data.examples){const article=document.createElement('article');const title=document.createElement('p');title.textContent=row.text;title.lang='ko';article.append(title);
 const full=document.createElement('button');full.textContent='▶ 整句';full.onclick=()=>play(row,null,full);article.append(full);
 for(const chunk of row.chunks){const b=document.createElement('button');b.lang='ko';b.textContent=chunk.text;b.disabled=chunk.status!=='machine-pass';b.title=chunk.status==='machine-pass'?'獨立辨識通過':`無法確認：${chunk.heard||'對齊不足'}`;b.onclick=()=>play(row,chunk,b);article.append(b);}
 const detail=document.createElement('p');const meta=document.createElement('small');meta.textContent=row.id+' · '+row.chunks.filter(c=>c.status==='machine-pass').length+'/'+row.chunks.length;detail.append(meta);article.append(detail);document.querySelector('main').append(article);}
</script></html>'''

if __name__ == '__main__':
    main()
