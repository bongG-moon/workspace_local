/* Real shipped UI with synthetic HTTP responses. No user data or Claude calls. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=process.argv.includes('--output')?path.resolve(process.argv[process.argv.indexOf('--output')+1]):null;
if(output)fs.mkdirSync(output,{recursive:true});
const checks=[];
const check=(name,value)=>{assert.ok(value,name);checks.push(name);};
const frames=page=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
const history=count=>Array.from({length:count*2},(_,i)=>({role:i%2?'assistant':'user',text:i%2?
  `확인한 결과 ${i}\n\n${'업무 자료의 차이를 검토했습니다. '.repeat(30)}`:
  `${Math.floor(i/2)+1}번째 요청: 생산 자료를 비교해 주세요. ${i===2?'<img src=x onerror=alert(1)>':''}`}));
const snapshot=page=>page.evaluate(()=>WorkspaceConversationNav.snapshot());
async function bottom(page){await page.waitForFunction(()=>{const a=document.querySelector('#work-area');return a.scrollHeight-a.clientHeight-a.scrollTop<=4;});await frames(page);}
async function capture(page,name){if(output)await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});}
async function test(browser){
 const f=await fixture(browser),{page}=f;
 try{
  check('home has no navigation',!(await snapshot(page)).visible);
  f.rows[0].messages=history(75);f.rows[1].messages=history(3);f.rows[1].messages[0].text='다른 업무의 첫 요청';
  await page.evaluate(id=>selectSession(id),f.rows[0].id);await bottom(page);
  let state=await snapshot(page);
  check('150 message cap is unchanged',await page.locator('#conversation>.message').count()===150);
  check('one entry per request and only active requests observed',state.requests===75&&state.observed===75&&state.visible&&!state.compact);
  check('one stable mark per request with viewport-bounded visible height',state.groups===75&&state.visibleCapacity===await page.locator('.conversation-nav-rail').evaluate(n=>Math.floor(n.clientHeight/14))&&await page.locator('.conversation-nav-tick').evaluateAll(nodes=>nodes.every(n=>n.getBoundingClientRect().height===14)));
  check('rail fills the stable region from its top to its bottom',await page.locator('.conversation-nav-rail').evaluate(n=>{
    const r=n.getBoundingClientRect(),p=n.parentElement.getBoundingClientRect();return Math.abs(r.top-p.top)<1&&Math.abs(r.bottom-p.bottom)<1;
  }));
  const reads=()=>f.calls.filter(call=>['/api/session','/api/progress','/api/requests'].includes(call.path)).length;
  const initialReads=reads();
  await page.locator('.conversation-nav-rail').evaluate(n=>n.scrollTop=0);await frames(page);
  const keyboardChatTop=await page.locator('#work-area').evaluate(n=>n.scrollTop);
  await page.locator('.conversation-nav-tick').first().focus();await page.keyboard.press('End');await frames(page);
  check('rail End reveals last mark without scrolling the chat',await page.locator('.conversation-nav-tick').last().evaluate(n=>{
    const r=n.getBoundingClientRect(),p=n.parentElement.getBoundingClientRect();return n===document.activeElement&&r.top>=p.top-1&&r.bottom<=p.bottom+1;
  })&&await page.locator('#work-area').evaluate(n=>n.scrollTop)===keyboardChatTop);
  await page.keyboard.press('Home');await frames(page);
  check('rail Home reveals earliest retained mark without changing the chat',await page.locator('.conversation-nav-tick').first().evaluate(n=>n===document.activeElement)&&await page.locator('#work-area').evaluate(n=>n.scrollTop)===keyboardChatTop);
  await page.keyboard.press('Escape');
  await page.locator('.conversation-nav-tick').first().hover();
  await page.locator('.conversation-nav-preview').waitFor({state:'visible'});
  check('hover shows plain request preview',await page.locator('.conversation-nav-preview').isVisible()&&await page.locator('.conversation-nav-preview img').count()===0);
  check('tooltip pairs request title with bounded answer excerpt',await page.locator('.conversation-nav-preview-title').innerText()==='1번째 요청: 생산 자료를 비교해 주세요.'&&
    (await page.locator('.conversation-nav-preview-answer').innerText()).includes('확인한 결과 1')&&(await page.locator('.conversation-nav-preview-answer').innerText()).length<=320);
  await page.locator('.conversation-nav-tick').nth(1).click();await frames(page);
  check('mark directly selects a request without a group dialog',await page.locator('.conversation-nav-panel').isHidden());
  const jump=await page.evaluate(()=>({following:WorkspaceStream.isFollowing(),top:document.querySelector('#work-area').scrollTop,docTop:scrollY,
   text:document.activeElement.textContent,delta:document.activeElement.getBoundingClientRect().top-document.querySelector('#work-area').getBoundingClientRect().top}));
  check('request jump scrolls only the work area and pauses following',!jump.following&&jump.top>0&&jump.docTop===0&&Math.abs(jump.delta-12)<2&&jump.text.includes('2번째 요청'));
  await page.waitForFunction(()=>WorkspaceConversationNav.snapshot().current===1);
  check('hover and request jump add no session/progress/request read',reads()===initialReads);
  check('current request is highlighted',await page.locator('.conversation-nav-tick[aria-current="location"]').count()===1);
  await capture(page,'nav-wide-light');
  const workBox=await page.locator('#work-area').boundingBox();
  await page.mouse.move(workBox.x+workBox.width/2,workBox.y+workBox.height/2);
  for(const delta of [2600,-1700]){
   await page.mouse.wheel(0,delta);await page.waitForTimeout(100);await frames(page);
   const expected=await page.evaluate(()=>{const top=document.querySelector('#work-area').getBoundingClientRect().top+13;
    return Math.max(0,[...document.querySelectorAll('#conversation>.message.user')].findLastIndex(n=>n.getBoundingClientRect().top<=top));});
   check(`wheel ${delta>0?'down':'up'} updates exact current request`,(await snapshot(page)).current===expected);
  }
  // The denser rail keeps separate hit boxes and follows the middle request.
  await page.locator('.conversation-nav-tick').nth(37).scrollIntoViewIfNeeded();
  await page.locator('.conversation-nav-tick').nth(37).click();await frames(page);
  await page.mouse.move(workBox.x+workBox.width/2,workBox.y+workBox.height/2);
  await page.waitForTimeout(160);await frames(page);
  check('middle request stays visible with both overflow edges faded',(await snapshot(page)).current===37&&(await snapshot(page)).earlier&&(await snapshot(page)).later&&await page.locator('.conversation-nav-tick').nth(37).evaluate(n=>{
    const r=n.getBoundingClientRect(),p=n.parentElement.getBoundingClientRect();return r.top>=p.top&&r.bottom<=p.bottom;
  }));
  check('denser rail retains 28px hit width with no overlapping request targets',await page.locator('.conversation-nav-tick').evaluateAll(nodes=>nodes.every((n,i)=>{
    const r=n.getBoundingClientRect();return r.width===28&&r.height===14&&(!i||nodes[i-1].getBoundingClientRect().bottom<=r.top);
  })));
  for(const theme of ['light','dark']){
    await page.evaluate(value=>document.documentElement.dataset.theme=value,theme);await frames(page);
    check(theme+' selected line remains longest while nearby lines taper',await page.locator('.conversation-nav-tick').evaluateAll(nodes=>{
      const current=nodes.findIndex(n=>n.hasAttribute('aria-current'));
      const width=i=>parseFloat(getComputedStyle(nodes[i].firstElementChild).width);
      return Math.abs(width(current)-22)<.1&&Math.abs(width(current+1)-12.8)<.1&&Math.abs(width(current+2)-9)<.1&&Math.abs(width(current+3)-6.4)<.1&&Math.abs(width(current+4)-5)<.1;
    }));
    await capture(page,'nav-middle-'+theme);
  }
  await page.evaluate(()=>document.documentElement.dataset.theme='light');await frames(page);
  // Create the streaming node before measuring: the existing 150-message
  // bound evicts one old message, independently of conversation navigation.
  await page.evaluate(()=>{renderDelta({messageId:'nav-stream',index:0,text:'응답 시작'});WorkspaceStream.flush();});await frames(page);
  await page.locator('.conversation-nav-tick').nth(3).click();await frames(page);
  const before=await page.evaluate(()=>{
   globalThis.__navAnchor=document.activeElement;globalThis.__navTick=document.querySelector('.conversation-nav-tick');
   globalThis.__navMutations=0;globalThis.__navWatch=new MutationObserver(rows=>__navMutations+=rows.length);
   __navWatch.observe(document.querySelector('.conversation-nav-rail'),{childList:true,subtree:true});
   return {anchorTop:__navAnchor.getBoundingClientRect().top,areaTop:document.querySelector('#work-area').scrollTop};
  });
  await page.evaluate(()=>{for(let i=0;i<50;i++)renderDelta({messageId:'nav-stream',index:0,text:'추가 답변 '.repeat(10)});WorkspaceStream.flush();});await frames(page);
  const after=await page.evaluate(()=>({anchorTop:__navAnchor.getBoundingClientRect().top,following:WorkspaceStream.isFollowing(),mutations:__navMutations,
   sameTick:__navTick===document.querySelector('.conversation-nav-tick'),selected:document.activeElement===__navAnchor}));
  check('streaming preserves reading location and focus',Math.abs(before.anchorTop-after.anchorTop)<2&&!after.following&&after.selected);
  check('token deltas do not rebuild rail buttons',after.mutations===0&&after.sameTick);
  await page.evaluate(()=>__navWatch.disconnect());
  await page.locator('#latest-response').click();await bottom(page);
  check('existing latest button resumes following',await page.evaluate(()=>WorkspaceStream.isFollowing()));
  check('latest response highlights last request',(await snapshot(page)).current===(await snapshot(page)).requests-1);
  await page.locator('#help').click();await frames(page);
  check('modal detaches request observation',!(await snapshot(page)).visible&&(await snapshot(page)).observed===0);
  await page.evaluate(()=>document.querySelector('dialog[open]').close());await frames(page);
  check('closing modal restores navigation',(await snapshot(page)).visible&&(await snapshot(page)).observed>0);
  // Pressing a mark and trimming oldest messages must retain the pointer's
  // concrete target until release, then synchronize the new bounded list.
  const target=page.locator('.conversation-nav-tick').nth(4);await target.scrollIntoViewIfNeeded();const rect=await target.boundingBox();
  const intended=await target.getAttribute('aria-label');await page.mouse.move(rect.x+rect.width/2,rect.y+rect.height/2);await page.mouse.down();
  await page.evaluate(()=>{globalThis.__trimTarget=document.activeElement;renderMessage({role:'user',text:'추가 요청으로 가장 오래된 기록이 정리됩니다.'});});await frames(page);
  check('pressed mark remains mounted during trim',await target.isVisible());
  await page.mouse.up();await frames(page);
  check('trim never redirects click to a neighboring request',await page.evaluate(text=>document.activeElement.classList.contains('user')&&document.activeElement.textContent.includes(text.split('요청으로 이동: ')[1]),intended));
  check('trim keeps existing 150 cap',await page.locator('#conversation>.message').count()===150);
  const removedChoice=page.locator('.conversation-nav-tick').first();await removedChoice.scrollIntoViewIfNeeded();const removedRect=await removedChoice.boundingBox();
  await page.mouse.move(removedRect.x+removedRect.width/2,removedRect.y+removedRect.height/2);await page.mouse.down();
  await page.evaluate(()=>{globalThis.__removedRequest=document.querySelector('#conversation>.message.user');globalThis.__jumpCalls=0;
   globalThis.__originalPause=WorkspaceStream.pause;WorkspaceStream.pause=()=>{__jumpCalls++;__originalPause();};
   renderMessage({role:'user',text:'교체 요청 A'});renderMessage({role:'assistant',text:'교체 응답 A'});
  });await frames(page);await page.mouse.up();await frames(page);
  check('evicted pressed target is cancelled without jumping to a different request',await page.evaluate(()=>!__removedRequest.isConnected&&__jumpCalls===0));
  await page.evaluate(()=>{WorkspaceStream.pause=__originalPause;});
  await page.locator('.conversation-nav-tick').first().click();
  await page.evaluate(id=>selectSession(id),f.rows[1].id);await frames(page);await bottom(page);
  check('switch closes old list and observes only new task',(await snapshot(page)).requests===3&&(await snapshot(page)).observed===3&&await page.locator('.conversation-nav-panel').isHidden());
  check('short histories stay compact in the center of the stable region',await page.locator('.conversation-nav-rail').evaluate(n=>{
    const r=n.getBoundingClientRect(),p=n.parentElement.getBoundingClientRect();return r.height===42&&Math.abs((r.top+r.bottom)/2-(p.top+p.bottom)/2)<1;
  }));
  await page.locator('.conversation-nav-tick').first().click();await frames(page);
  check('single request mark jumps directly',await page.evaluate(()=>document.activeElement.textContent.includes('다른 업무의 첫 요청')));
  await page.evaluate(()=>{
   const last=document.querySelector('#conversation>.message.assistant:last-child');
   last.querySelector('.message-body').textContent='확인했습니다.';
  });await frames(page);
  await page.locator('.conversation-nav-tick').last().click();await frames(page);
  check('short final answer keeps final request selected at the scroll end',
    (await snapshot(page)).current===2&&await page.evaluate(()=>{
      const area=document.querySelector('#work-area');
      return area.scrollHeight-area.clientHeight-area.scrollTop<=2&&document.activeElement.classList.contains('user')&&document.activeElement===document.querySelectorAll('#conversation>.message.user')[2];
    }));
  await page.locator('.conversation-nav-tick').first().click();await frames(page);
  check('leaving the scroll end restores exact request selection',(await snapshot(page)).current===0);
  await page.evaluate(id=>selectSession(id),f.rows[1].id);await frames(page);
  check('same-task reload replaces targets safely',(await snapshot(page)).requests===3&&(await snapshot(page)).observed===3);
  let releaseTransition;
  const transitionGate=new Promise(resolve=>{releaseTransition=resolve;});
  const failedUrl='**/api/session?id='+f.rows[0].id;
  await page.route(failedUrl,async route=>{await transitionGate;await route.fulfill({status:503,json:{error:'격리 전환 실패'}});});
  const duringTransition=await page.evaluate(id=>{
   globalThis.__transitionPause=WorkspaceStream.pause;globalThis.__transitionPauseCalls=0;
   WorkspaceStream.pause=()=>{__transitionPauseCalls++;__transitionPause();};
   globalThis.__navTransition=selectSession(id).then(()=>true,()=>false);
   // Invoke before the next RAF hides the control. It must already honor the
   // existing task lock, rather than act on the still-selected old task.
   document.querySelector('.conversation-nav-tick').click();
   return {locked:document.querySelector('#task-view').inert,pauseCalls:__transitionPauseCalls};
  },f.rows[0].id);
  check('task transition immediately blocks old navigation action',duringTransition.locked&&duringTransition.pauseCalls===0);
  await frames(page);
  check('pending task transition hides navigation and releases observation',!(await snapshot(page)).visible&&(await snapshot(page)).observed===0);
  releaseTransition();await page.evaluate(()=>__navTransition);await frames(page);
  check('failed transition restores old navigation without stealing focus',(await snapshot(page)).sessionId===f.rows[1].id&&(await snapshot(page)).requests===3&&(await snapshot(page)).visible&&
   await page.evaluate(()=>!document.querySelector('#task-view').inert&&!document.activeElement.closest('.conversation-nav')));
  await page.evaluate(()=>{WorkspaceStream.pause=__transitionPause;});await page.unroute(failedUrl);
  await page.evaluate(ids=>Promise.all(ids.map(id=>selectSession(id))),[f.rows[0].id,f.rows[1].id,f.rows[0].id]);await frames(page);
  check('rapid switch ends with only the winning task', (await snapshot(page)).sessionId===f.rows[0].id&&(await snapshot(page)).requests===75);
  // Recovery reconstructs DOM nodes. The index must follow those nodes rather
  // than retain an array-index target from the old render.
  await page.evaluate(()=>restoreEventSnapshot({...active,seq:active.seq+1,messages:active.messages.map(m=>({...m}))},active.id));await frames(page);
  check('event recovery observes the replacement requests',(await snapshot(page)).requests===75&&(await snapshot(page)).observed===75);
  await page.evaluate(()=>{globalThis.__choiceAnchor=document.createElement('article');__choiceAnchor.className='message user';__choiceAnchor.hidden=true;document.querySelector('#conversation').append(__choiceAnchor);});await frames(page);
  check('unconfirmed choice placeholder is excluded',(await snapshot(page)).requests===75);
  await page.evaluate(()=>{__choiceAnchor.hidden=false;__choiceAnchor.dataset.navPreview='확정된 디자인 선택';__choiceAnchor.textContent='확정된 디자인 선택';WorkspaceConversationNav.refresh();});await frames(page);
  check('confirmed choice appears on its single explicit refresh',(await snapshot(page)).requests===76);
  await page.evaluate(()=>__choiceAnchor.remove());await frames(page);
  await page.setViewportSize({width:800,height:900});await frames(page);
  check('narrow chat uses compact list control',(await snapshot(page)).compact&&await page.locator('.conversation-nav-compact').isVisible()&&await page.locator('.conversation-nav-rail').isHidden());
  const keyboardReads=reads();
  await page.locator('.conversation-nav-compact').click();
  check('compact list includes all mounted requests',await page.locator('.conversation-nav-item').count()===75);
  check('compact touch list keeps at least 36px targets',await page.locator('.conversation-nav-item').evaluateAll(nodes=>nodes.every(n=>n.getBoundingClientRect().height>=36)));
  await page.locator('.conversation-nav-item').first().focus();await page.keyboard.press('ArrowDown');
  check('arrow keys stay scoped to request list',await page.locator('.conversation-nav-item').nth(1).evaluate(n=>n===document.activeElement));
  await page.keyboard.press('Enter');await frames(page);
  check('keyboard activates exact request',await page.evaluate(()=>document.activeElement.textContent.includes('2번째 요청')));
  await page.locator('.conversation-nav-compact').click();await page.keyboard.press('End');
  check('keyboard end keeps focused option visible without moving chat',await page.locator('.conversation-nav-item').last().evaluate(n=>{const box=n.getBoundingClientRect(),list=n.parentElement.getBoundingClientRect();return n===document.activeElement&&box.top>=list.top-1&&box.bottom<=list.bottom+1;}));
  await page.keyboard.press('Escape');
  await page.locator('.conversation-nav-compact').click();await page.keyboard.press('Escape');
  check('escape closes list and returns focus',await page.locator('.conversation-nav-panel').isHidden()&&await page.locator('.conversation-nav-compact').evaluate(n=>n===document.activeElement));
  check('compact list and keyboard navigation add no session/progress/request read',reads()===keyboardReads);
  await page.locator('#appearance-toggle').click();await frames(page);await page.locator('.conversation-nav-compact').click();
  check('no HTML is interpreted in request previews',await page.locator('.conversation-nav-panel img').count()===0);
  await capture(page,'nav-narrow-dark');await page.keyboard.press('Escape');
  await page.evaluate(()=>document.querySelector('.app').classList.add('mini-mode'));await frames(page);
  check('compact application mode hides and detaches navigation',!(await snapshot(page)).visible&&(await snapshot(page)).observed===0);
  await page.evaluate(()=>document.querySelector('.app').classList.remove('mini-mode'));await frames(page);
  for(const name of ['catalog-open','extension-open']){
   await page.evaluate(n=>document.querySelector('.app').classList.add(n),name);await frames(page);
   check(name+' detaches navigation',!(await snapshot(page)).visible&&(await snapshot(page)).observed===0);
   await page.evaluate(n=>document.querySelector('.app').classList.remove(n),name);await frames(page);
  }
  await page.evaluate(()=>showHome());await frames(page);
  check('return home clears observation',!(await snapshot(page)).visible&&(await snapshot(page)).observed===0);
 }finally{await f.finish();}
}
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{await test(browser);}finally{await browser.close();}
 const result={passed:checks.length,checks,scope:'Shipped UI with synthetic history. Not a production input-loss measurement.'};
 if(output)fs.writeFileSync(path.join(output,'conversation-nav-regression.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify(result));
})().catch(error=>{console.error(error);process.exitCode=1;});
