"use strict";
/* Boot loader: fetches the sky catalogue and star data, then loads the app's scripts in order.
   Each script is a plain (non-module) script that shares the page's global scope. */
(function(){
  const VERSION='5.8';
  const SCRIPTS=["js/core/util.js", "js/core/data.js", "js/data/knowledge.js", "js/core/state.js", "js/core/astro.js", "js/render/colors.js", "js/render/projection.js", "js/render/background2d.js", "js/render/draw-helpers.js", "js/render/globe.js", "js/render/webgl.js", "js/render/render.js", "js/ui/hud.js", "js/ui/format.js", "js/ui/info.js", "js/ui/interaction.js", "js/ui/search.js", "js/ui/controls.js", "js/sensors/orientation.js", "js/sensors/camera.js", "js/live/net.js", "js/live/satellites.js", "js/live/exoplanets.js", "js/science/astrophysics.js", "js/science/smallbodies.js", "js/live/references.js", "js/live/gaia.js", "js/core/scheduler.js", "js/pro/workspace.js", "js/pro/palette.js", "js/pro/planner.js", "js/pro/equipment.js", "js/pro/surveys.js", "js/pro/lab.js", "js/pro/events.js", "js/pro/space3d.js", "js/ui/quickstart.js", "js/ui/autolocate.js", "js/main.js"];
  const $=id=>document.getElementById(id);
  function fail(msg){const e=$('err');e.style.display='block';e.textContent=msg;$('loading').style.display='none'}
  if(!window.Astronomy){fail('The astronomy engine could not load, so positions cannot be computed. Check the internet connection and reload the page.');return}
  const v='?v='+VERSION;
  const note=t=>{const s=$('loading').querySelector('small');if(s)s.textContent=t};
  // Retries a download a few times with a growing pause: phone networks drop requests, and a
  // GitHub Pages deployment can briefly interrupt a request while it swaps in a new version.
  function get(url,kind,tries){return new Promise((resolve,reject)=>{let n=0;
    const go=()=>fetch(url,{cache:n?'reload':'default'}).then(r=>{if(!r.ok)throw new Error(url.split('?')[0]+' '+r.status);return kind==='json'?r.json():r.arrayBuffer()})
      .then(resolve,e=>{if(++n>=tries)return reject(e);note('Connection hiccup, retrying… ('+n+')');setTimeout(go,800*n)});go()})}
  Promise.all([
    get('data/catalog.json'+v,'json',4),
    get('data/stars.bin'+v,'bin',4),
    get('data/stars_pm.bin'+v,'bin',3).catch(()=>null) // optional: proper motions
  ]).then(([cat,stars,pm])=>{
    window.SKYDATA=cat;window.SKYSTARS_BUF=stars;window.SKYSTARS_PM=pm;note('Starting the planetarium…');
    let i=0;const next=()=>{if(i>=SCRIPTS.length)return;const s=document.createElement('script');s.src=SCRIPTS[i++]+v;s.async=false;s.onload=next;s.onerror=()=>fail('Could not load '+s.src+'. Reload the page.');document.body.appendChild(s)};
    next();
  }).catch(e=>fail(location.protocol==='file:'?'Could not load the sky data: browsers block data files on pages opened straight from disk. Use the hosted site instead.':'Could not load the sky data ('+e.message+') after several tries. Check your internet connection and reload the page.'));
})();
