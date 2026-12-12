const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const origin = process.env.PORTFOLIO_TEST_ORIGIN || 'http://127.0.0.1:5098';
if (!['127.0.0.1', 'localhost'].includes(new URL(origin).hostname)) throw new Error('Use an isolated local test server');
const cases = ['legalbot','elan','rag-chromadb-cache','faq-assistant','multimodal-ai-assistant','telegram-bot','telegram-rag-bot','kpi-pulse','autosfera-ai','psychologist-landing','corporate-site'];
(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM_BIN || undefined, args: ['--no-sandbox','--disable-dev-shm-usage'] });
  const errors = [];
  for (const width of [1366,390]) {
    const p = await b.newPage({viewport:{width,height:900}});
    p.setDefaultTimeout(7500); await p.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    for (const slug of cases) {
      try {
        const response = await p.goto(origin+'/cases/'+slug+'/',{waitUntil:'domcontentloaded'});
        assert.equal(response.status(),200);
        const main = p.locator('.case-hero');
        const href = await main.getByRole('link',{name:'Открыть демо'}).getAttribute('href');
        const contact = await main.getByRole('link',{name:'Обсудить проект'}).getAttribute('href');
        assert.equal(new URL(contact,origin).searchParams.get('project'),slug);
        const images = p.locator('.portfolio-gallery-grid img');
        assert.equal(await images.count(),3);
        for (const im of await images.all()) {
          await im.scrollIntoViewIfNeeded();
          await im.evaluate(img=>img.decode());
        }
        await main.getByRole('link',{name:'Смотреть видео'}).click();
        const video = p.locator('#portfolio-video video');
        await video.evaluate(video=>new Promise((resolve,reject)=>{
          if (video.readyState >= 1) return resolve();
          video.addEventListener('loadedmetadata',resolve,{once:true});
          video.addEventListener('error',()=>reject(Error('video playback error '+video.error?.code)),{once:true});
          setTimeout(()=>reject(Error('video metadata timed out')),4000);
        }));
        const playback = await video.evaluate(async v=>{await v.play(); const started=v.readyState>=2&&!v.paused;v.pause();return [started,v.duration,v.videoWidth,v.textTracks.length]});
        assert.ok(playback[0]&&playback[1]>=34.8&&playback[1]<61&&playback[2]>=1280&&playback[3]===1,JSON.stringify(playback));
        assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),'case overflow');
        const demo = new URL(new URL(href,origin).pathname,origin);
        assert.equal((await p.goto(demo.href,{waitUntil:'domcontentloaded'})).status(),200);
        const post = [];const record=r=>{if(r.method()==='POST')post.push(r.url())};p.on('request',record);
        if (['elan','corporate-site'].includes(slug)) {
          await p.locator('[data-demo-time]').selectOption({label:'Суббота, 12:00'});
          await p.locator('[data-demo-confirm]').click();
          assert.match(await p.locator('[data-portfolio-booking] output').innerText(),/Суббота.*Ничего не отправлено/);
        } else if (slug !== 'psychologist-landing') {
          const scenario=p.locator('[data-demo-select]');
          const count=await scenario.locator('option').count();
          for(let i=0;i<count;i++){
            await scenario.selectOption(String(i));await p.locator('[data-demo-run]').click();
            assert.ok(await p.locator('[data-demo-result]').isVisible());
            assert.ok((await p.locator('[data-demo-output]').innerText()).length>10);
          }
          await p.locator('[data-demo-reset]').click();
          assert.ok(!await p.locator('[data-demo-result]').isVisible());
          if(slug==='kpi-pulse'){
            await p.locator('#kpi-period').selectOption('0');
            assert.ok(await p.locator('[data-kpi-panel="0"]').isVisible());
          }
        } else {
          assert.equal(await p.locator('form[action="/contact/"]').count(),1);
        }
        assert.equal(post.length,0);p.off('request',record);
        assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),'demo overflow');
        console.log(width,slug,'PASS',playback[1].toFixed(2),demo.pathname);
      } catch(e) {errors.push([width,slug,e.message]);console.log(width,slug,'FAIL',e.message.slice(0,1600));}
    }
    await p.close();
  }
  await b.close();if(errors.length)process.exitCode=1;
})().catch(e=>{console.error(e);process.exitCode=1});
