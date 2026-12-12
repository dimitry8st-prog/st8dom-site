/* Browser acceptance on a local Flask instance or https://st8dom.ru only. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const origin = process.env.PORTFOLIO_TEST_ORIGIN || 'http://127.0.0.1:5098';
if (!['127.0.0.1','localhost','st8dom.ru'].includes(new URL(origin).hostname)) throw new Error('Unexpected origin');
const changed = new Set(['kpi-pulse','life-os','meeting-360','medbot-ai','lingua-360','sar-gpt-analyzer','onboardflow-ai']);
(async () => {
 const b = await chromium.launch({executablePath:process.env.CHROMIUM_BIN||undefined,args:['--no-sandbox','--disable-dev-shm-usage']});
 let passed=0;
 try {
  for (const width of [1366,390]) {
   const p=await b.newPage({viewport:{width,height:860}}); p.setDefaultTimeout(9500);
   let posts=0;
   await p.route('**/*',route=>{
     const req=route.request(), url=new URL(req.url());
     if(url.origin!==origin) return route.abort();
     if(!['GET','HEAD'].includes(req.method())){posts++;return route.abort();}
     return route.continue();
   });
   assert.equal((await p.goto(origin+'/projects/',{waitUntil:'domcontentloaded'})).status(),200);
   const cards=p.locator('.portal-project-card');
   assert.equal(await cards.count(),18);
   assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'catalog overflow');
   assert.doesNotMatch(await p.locator('main').innerText(),/репозитор|github/i);
   const demoLinks=[];
   for (const card of await cards.all()){
    const name=await card.locator('h2').innerText();
    const detail=await card.getByRole('link',{name:'Подробнее'}).getAttribute('href');
    const demo=new URL(await card.getByRole('link',{name:'Открыть демо',exact:true}).getAttribute('href'),origin).pathname;
    const slug=detail.split('/').filter(Boolean).at(-1);
    const cover=card.locator('img'); await cover.scrollIntoViewIfNeeded(); await cover.evaluate(i=>i.decode());
    const trigger=card.getByRole('button',{name:/Смотреть видео/});
    assert.ok(await trigger.getAttribute('data-video-caption-src'),slug + ': captions missing');
    const voicePath = await trigger.getAttribute('data-video-voice-src');
    const voiceLoaded = voicePath ? p.waitForResponse(r => r.url() === new URL(voicePath,origin).href && r.status() < 400) : null;
    await trigger.click();
    const dialog=p.locator('#project-video-modal'); assert.ok(await dialog.isVisible(),slug);
    const player=dialog.locator('video');
    await player.evaluate(v=>new Promise((resolve,reject)=>{
      if(v.readyState>=1) return resolve();
      v.addEventListener('loadedmetadata',resolve,{once:true});
      v.addEventListener('error',()=>reject(Error('video error '+v.error?.code)),{once:true});
      setTimeout(()=>reject(Error('metadata timed out')),8000);
    }));
    await p.waitForFunction(()=>Array.from(document.querySelector('#project-video-modal video').textTracks[0].cues||[]).some(x=>/[А-Яа-яЁё]/.test(x.text)),{},{timeout:9500});
    assert.ok(await player.evaluate(v=>v.duration>20 && v.videoWidth>0),slug);
    await p.waitForFunction(()=>document.querySelector('#project-video-modal video').currentTime>0.08);
    if(voiceLoaded) await voiceLoaded;
    else await p.waitForFunction(()=>document.querySelector('#project-video-modal video').webkitAudioDecodedByteCount>0);
    if(changed.has(slug)){
      const duration=await player.evaluate(v=>v.duration);
      assert.ok(duration>=34.8&&duration<=60.6,slug+': duration '+duration);
      assert.ok(await player.evaluate(v=>v.videoWidth>=1280),slug);
    }
    await dialog.getByRole('button',{name:'Закрыть видео'}).click();
    assert.ok(!await dialog.isVisible());
    demoLinks.push({slug, name, detail, demo});
   }
   const filter=p.getByRole('button',{name:'Медицина', exact:true}).filter({visible:true}).last();
   await filter.click();
   assert.ok(await cards.filter({visible:true}).count()<18);
   await p.getByRole('button',{name:'Все 18',exact:true}).click();
   assert.equal(await cards.filter({visible:true}).count(),18);
   for(const {slug,detail,demo} of demoLinks){
    assert.equal((await p.goto(origin+detail,{waitUntil:'domcontentloaded'})).status(),200,slug);
    assert.ok(await p.locator('h1').first().isVisible(),slug);
    assert.equal(await p.locator('a[href*="github.com"]').count(),0,slug);
    if(changed.has(slug)) {
      const images=p.locator('.portfolio-gallery-grid img');assert.equal(await images.count(),3,slug);
      for(const img of await images.all()){
        await img.scrollIntoViewIfNeeded();
        await img.evaluate(i=>i.decode());
        assert.deepEqual(await img.evaluate(i=>[i.naturalWidth,i.naturalHeight]),[1200,800],slug);
      }
    }
    assert.equal((await p.goto(origin+demo,{waitUntil:'domcontentloaded'})).status(),200,slug);
    assert.ok(await p.locator('h1').first().isVisible(),slug);
    assert.equal(await p.locator('a[href*="github.com"]').count(),0,slug);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),slug+' demo overflow');
    if(changed.has(slug)){
      const run=p.locator('[data-demo-run]');
      await run.click();assert.ok(await p.locator('[data-demo-result]').isVisible(),slug);
      await p.locator('[data-demo-reset]').click();assert.ok(!await p.locator('[data-demo-result]').isVisible(),slug);
    }
    passed++;
   }
   assert.equal(posts,0);
   await p.close();
   console.log(width+': 18 cards, cases and demos verified; seven galleries and all catalog players checked');
  }
 } finally { await b.close(); }
 assert.equal(passed,36);
})().catch(err=>{console.error(err); process.exitCode=1;});
