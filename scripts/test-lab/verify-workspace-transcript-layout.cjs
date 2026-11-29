/* Real shipped UI, synthetic history only. Regression checks, not a benchmark. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=process.argv.includes('--output')?path.resolve(process.argv[process.argv.indexOf('--output')+1]):null;
if(output)fs.mkdirSync(output,{recursive:true});
const checks=[];
const check=(name,value)=>{assert.ok(value,name);checks.push(name);};
const frames=page=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
const history=()=>Array.from({length:150},(_,i)=>({role:i%2?'assistant':'user',text:i%2?
  `LAB-OLD-MARKER-${String(i).padStart(3,'0')}\n\n| 항목 | 값 | 상태 |\n| --- | --- | --- |\n${Array.from({length:12},(_,j)=>`| 합성 ${j} | ${j*3} | 확인 |`).join('\n')}\n\n\`\`\`python\n# TEST-CODE-${i}\nprint('확인')\n\`\`\`\n\n${'자료를 확인했습니다. '.repeat(28)}`:
  `합성 요청 ${i}` }));
async function bottom(page){
  await page.waitForFunction(()=>{const e=document.querySelector('#work-area');return e.scrollHeight-e.clientHeight-e.scrollTop<=4;});
  await frames(page);
  return page.evaluate(()=>{const e=document.querySelector('#work-area');return {top:e.scrollTop,height:e.scrollHeight,viewport:e.clientHeight,gap:e.scrollHeight-e.clientHeight-e.scrollTop};});
}
async function test(browser,width,color){
 const f=await fixture(browser),{page}=f;
 try{
  if(process.argv.includes('--baseline-css'))await page.addStyleTag({content:'#conversation .rich-table-scroll{content-visibility:visible!important;contain-intrinsic-block-size:none!important}'});
  await page.setViewportSize({width,height:900});
  if(color==='dark'){await page.locator('#appearance-toggle').click();await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');}
  f.rows[0].messages=history();f.rows[1].messages=[{role:'user',text:'다른 업무 요청'},{role:'assistant',text:'다른 업무 결과'}];
  await page.evaluate(id=>selectSession(id),f.rows[0].id);
  await bottom(page);
  check(`${width}/${color}: complete transcript remains`,await page.locator('#conversation>.message').count()===150);
  const flags=await page.evaluate(()=>{
   const nodes=[...document.querySelectorAll('#conversation>.message')];
   return {older:getComputedStyle(nodes[1].querySelector('.rich-table-scroll')).contentVisibility,last:getComputedStyle(nodes.at(-1).querySelector('.rich-table-scroll')).contentVisibility,user:getComputedStyle(nodes[0]).contentVisibility};
  });
  check(`${width}/${color}: only older large table optimized`,(process.argv.includes('--baseline-css')||flags.older==='auto')&&flags.last==='visible'&&flags.user==='visible');
  const tableBoundary=await page.evaluate(()=>{
   const article=document.querySelectorAll('#conversation>.message')[1],large=article.querySelector('.rich-table-scroll');
   const td=large.querySelector('td'),cell=getComputedStyle(td),cap=parseFloat(getComputedStyle(large).maxHeight);
   const minimum=12*(parseFloat(cell.lineHeight)+parseFloat(cell.paddingTop)+parseFloat(cell.paddingBottom));
   const holder=document.createElement('div');article.append(holder);
   WorkspaceRichContent.table(holder,{columns:['빈 항목'],rows:Array.from({length:12},()=>[''])});
   const empty=holder.querySelector('.rich-table-scroll');
   const result={minimum,cap,largeHeight:large.getBoundingClientRect().height,emptyHeight:empty.getBoundingClientRect().height,emptyOptimized:getComputedStyle(empty).contentVisibility};
   holder.remove();large.focus();result.focused=getComputedStyle(large).contentVisibility;large.blur();return result;
  });
  check(`${width}/${color}: fixed cap has proven height and empty tables stay natural`,tableBoundary.minimum>tableBoundary.cap&&tableBoundary.largeHeight===tableBoundary.cap&&tableBoundary.emptyHeight<tableBoundary.cap&&tableBoundary.emptyOptimized==='visible');
  check(`${width}/${color}: focused table is fully laid out`,tableBoundary.focused==='visible');
  const copy=await page.evaluate(()=>{
   const range=document.createRange();range.selectNodeContents(document.querySelector('#conversation'));
   const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
   const text=selection.toString();selection.removeAllRanges();return text;
  });
  check(`${width}/${color}: selectable complete old/new text`,copy.includes('LAB-OLD-MARKER-001')&&copy.includes('LAB-OLD-MARKER-149')&&copy.includes('TEST-CODE-41'));
  await page.evaluate(()=>WorkspaceStream.jump());await bottom(page);
  const found=await page.evaluate(()=>window.find('LAB-OLD-MARKER-041',false,false,true));
  check(`${width}/${color}: find reaches older contained message`,found);
  // Headless window.find selects a match but does not scroll the nested area
  // (also true without containment). Reveal the selected match explicitly;
  // this checks text availability and subsequent layout/reading stability.
  await page.evaluate(()=>getSelection().anchorNode.parentElement.scrollIntoView({block:'center'}));
  await frames(page);await page.waitForTimeout(120);
  const match=await page.evaluate(()=>{
   const s=getSelection(),r=s.rangeCount?s.getRangeAt(0).getBoundingClientRect():null,a=document.querySelector('#work-area').getBoundingClientRect();
   return {text:s.toString(),visible:r&&r.bottom>a.top&&r.top<a.bottom,following:WorkspaceStream.isFollowing(),rect:r&&{top:r.top,bottom:r.bottom},area:{top:a.top,bottom:a.bottom},top:document.querySelector('#work-area').scrollTop};
  });
  if(!match.visible)console.log('find diagnostic',JSON.stringify(match));
  check(`${width}/${color}: found match stays visible`,match.text==='LAB-OLD-MARKER-041'&&match.visible);
  await page.evaluate(()=>getSelection().removeAllRanges());
  // Create the live block before taking the reading anchor. The existing
  // 150-message cap evicts one old node on creation in both baseline and fix;
  // this check isolates later streaming growth rather than that eviction.
  await page.evaluate(()=>{renderDelta({messageId:'layout-stream',index:0,text:'응답 시작'});WorkspaceStream.flush();});await frames(page);
  await page.locator('#conversation>.message').nth(41).scrollIntoViewIfNeeded();
  const area=await page.locator('#work-area').boundingBox();await page.mouse.move(area.x+area.width/2,area.y+area.height/2);await page.mouse.wheel(0,-240);await frames(page);
  const before=await page.evaluate(()=>{
   window.__readingAnchor=document.querySelectorAll('#conversation>.message')[41];
   return {top:document.querySelector('#work-area').scrollTop,anchorTop:__readingAnchor.getBoundingClientRect().top,following:WorkspaceStream.isFollowing()};
  });
  check(`${width}/${color}: upward reading pauses follow`,before.following===false);
  await page.evaluate(()=>{for(let i=0;i<12;i++)renderDelta({messageId:'layout-stream',index:0,text:'새 응답 '.repeat(30)});WorkspaceStream.flush();});
  await frames(page);await page.waitForTimeout(150);
  const after=await page.evaluate(()=>({top:document.querySelector('#work-area').scrollTop,anchorTop:__readingAnchor.getBoundingClientRect().top,following:WorkspaceStream.isFollowing(),text:document.querySelector('.message.streaming')?.textContent||''}));
  if(Math.abs(before.anchorTop-after.anchorTop)>2)console.log('reading diagnostic',JSON.stringify({before,after:{...after,text:after.text.slice(0,60)}}));
  check(`${width}/${color}: streaming preserves reading position`,Math.abs(before.anchorTop-after.anchorTop)<=2&&after.following===false&&after.text.includes('새 응답'));
  await page.evaluate(()=>{
   const n=document.querySelectorAll('#conversation>.message')[41].querySelector('.message-body p');
   const r=document.createRange();r.selectNodeContents(n);const s=getSelection();s.removeAllRanges();s.addRange(r);
  });
  const selected=await page.evaluate(()=>getSelection().toString());
  await page.evaluate(()=>{renderDelta({messageId:'layout-stream',index:0,text:'선택 중 추가 응답'});WorkspaceStream.flush();});await frames(page);
  check(`${width}/${color}: active text selection survives stream`,await page.evaluate(t=>getSelection().toString()===t,selected));
  await page.evaluate(()=>getSelection().removeAllRanges());
  await page.locator('#latest-response').click();await bottom(page);
  check(`${width}/${color}: latest resumes following`,await page.evaluate(()=>WorkspaceStream.isFollowing()));
  await page.evaluate(()=>{renderDelta({messageId:'layout-stream',index:0,text:'\n'+('추가 출력\n'.repeat(100))});WorkspaceStream.flush();});await bottom(page);
  check(`${width}/${color}: following settles at real bottom`,(await bottom(page)).gap<=4);
  await page.emulateMedia({media:'print'});
  check(`${width}/${color}: printing lays out every table`,await page.locator('#conversation .rich-table-scroll').first().evaluate(n=>getComputedStyle(n).contentVisibility==='visible'));
  await page.emulateMedia({media:'screen'});
  await page.evaluate(id=>selectSession(id),f.rows[1].id);await bottom(page);
  check(`${width}/${color}: task switch clears old transcript`,await page.locator('#conversation>.message').count()===2);
  await page.evaluate(id=>selectSession(id),f.rows[0].id);await bottom(page);
  check(`${width}/${color}: switch back restores history and bottom`,await page.locator('#conversation>.message').count()===150);
  if(output)await page.screenshot({path:path.join(output,`transcript-${width}-${color}.png`)});
 }finally{await f.finish();}
}
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{await test(browser,1440,'light');await test(browser,800,'dark');}
 finally{await browser.close();}
 const result={passed:checks.length,checks,scope:'Synthetic browser functional regression. No production input or performance claim.'};
 if(output)fs.writeFileSync(path.join(output,'transcript-layout-regression.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify(result));
})().catch(error=>{console.error(error);process.exitCode=1;});
