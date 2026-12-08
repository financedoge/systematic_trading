const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {pathToFileURL,fileURLToPath}=require('node:url');
const {chromium}=require('C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1123-915-0_26.1123.915.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright');
const dir=path.dirname(__dirname), phase=process.argv[2]||'preliminary';
const html=path.join(dir,'index.html'),out=__dirname;
const hash=p=>crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true,chromiumSandbox:true});
 const result={checked_at:new Date().toISOString(),phase,html_sha256:hash(html),browser:await browser.version(),playwright:'1.62.1',views:[],artifacts:{},local_links:[],missing_links:[],external_links:[],visual_inspection:'pending'};
 try{
 for(const [name,width,height] of [['desktop',1440,1000],['mobile',390,844]]){
  const context=await browser.newContext({viewport:{width,height},deviceScaleFactor:1,isMobile:name==='mobile'});
  await context.route(/^https?:/,r=>r.abort());
  const page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(pathToFileURL(html).href,{waitUntil:'load'});
  await page.evaluate(async()=>{await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode().catch(()=>{})));});
  const assess=()=>page.evaluate(()=>({viewport:innerWidth,documentWidth:document.documentElement.scrollWidth,bodyWidth:document.body.scrollWidth,height:document.documentElement.scrollHeight,
    brokenImages:[...document.images].filter(i=>!i.complete||i.naturalWidth===0).map(i=>i.getAttribute('src')),
    images:[...document.images].map(i=>({src:i.getAttribute('src'),width:i.naturalWidth,height:i.naturalHeight})),
    uncontrolledOverflow:[...document.querySelectorAll('main,main>*,.note')].filter(e=>e.getBoundingClientRect().right>innerWidth+1||e.getBoundingClientRect().left< -1).map(e=>({tag:e.tagName,cls:e.className,text:e.textContent.slice(0,120),right:e.getBoundingClientRect().right})),
    details:document.querySelectorAll('details').length}));
  const collapsed=await assess();
  const top=path.join(out,`${phase}-${name}-top.png`);await page.screenshot({path:top});result.artifacts[path.basename(top)]=hash(top);
  const firstImage=page.locator('img').first();await firstImage.scrollIntoViewIfNeeded();const chart=path.join(out,`${phase}-${name}-comparison.png`);await page.screenshot({path:chart});result.artifacts[path.basename(chart)]=hash(chart);
  await page.evaluate(()=>document.querySelectorAll('details').forEach(d=>d.open=true));
  const expanded=await assess();
  await page.getByRole('heading',{name:'Risk budgets after feasibility constraints and caps',exact:true}).scrollIntoViewIfNeeded();
  const groupShot=path.join(out,`${phase}-${name}-group-risk.png`);await page.screenshot({path:groupShot});result.artifacts[path.basename(groupShot)]=hash(groupShot);
  await page.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight));
  const footerShot=path.join(out,`${phase}-${name}-footer.png`);await page.screenshot({path:footerShot});result.artifacts[path.basename(footerShot)]=hash(footerShot);
  if(name==='desktop'){
   const weakest=page.locator('img[src="weakest-evaluation.png"]');await weakest.scrollIntoViewIfNeeded();
   const shot=path.join(out,`${phase}-desktop-weakest.png`);await page.screenshot({path:shot});result.artifacts[path.basename(shot)]=hash(shot);
   const links=await page.locator('a[href]').evaluateAll(as=>as.map(a=>({href:a.href,text:a.textContent,raw:a.getAttribute('href')})));
   const ids=await page.locator('[id]').evaluateAll(es=>es.map(e=>e.id));
   for(const link of links){
    const url=new URL(link.href);
    if(url.protocol==='file:'){
     const target=fileURLToPath(url);const exists=fs.existsSync(target);
     const anchorOk=!url.hash||path.resolve(target)!==path.resolve(html)||ids.includes(decodeURIComponent(url.hash.slice(1)));
     const item={...link,path:target,exists,anchorOk};result.local_links.push(item);if(!exists||!anchorOk)result.missing_links.push(item);
    }else result.external_links.push(link);
   }
  }
  result.views.push({name,width,height,collapsed,expanded,pageErrors:errors});
  await context.close();
 }
 result.artifacts['../weakest-evaluation.png']=hash(path.join(dir,'weakest-evaluation.png'));
 result.machine_checks_pass=result.views.every(v=>[v.collapsed,v.expanded].every(s=>s.documentWidth<=s.viewport+1&&s.brokenImages.length===0&&s.uncontrolledOverflow.length===0)&&v.pageErrors.length===0)&&result.missing_links.length===0;
 fs.writeFileSync(path.join(out,`${phase}-qa.json`),JSON.stringify(result,null,2)+'\n');
 console.log(JSON.stringify({phase,html_sha256:result.html_sha256,machine_checks_pass:result.machine_checks_pass,views:result.views.map(v=>({name:v.name,collapsedWidth:v.collapsed.documentWidth,expandedWidth:v.expanded.documentWidth,height:v.expanded.height,brokenImages:v.expanded.brokenImages,overflow:v.expanded.uncontrolledOverflow,pageErrors:v.pageErrors})),localLinks:result.local_links.length,missingLinks:result.missing_links},null,2));
 }finally{await browser.close();}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
