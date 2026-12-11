(function(){
  var token=document.body.dataset.token||(document.querySelector('meta[name=boc-token]')||{}).content;
  function post(path,body){return fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Token':token},body:JSON.stringify(body||{})}).then(function(r){return r.json()})}
  function val(id){var e=document.getElementById(id);return e?e.value:''}
  function $(id){return document.getElementById(id)}
  function form(){var f=[].slice.call(document.querySelectorAll('input[name=feature]:checked')).map(function(c){return c.value});
    return {provider:val('provider'),model:val('model'),budget:val('budget'),workers:val('workers'),features:f}}
  var est=$('estimate'),start=$('start'),stop=$('stop');
  if(est)est.onclick=function(){est.disabled=true;post('/api/estimate',form()).then(function(r){est.disabled=false;var b=$('est');b.hidden=false;
    b.innerHTML=r.error?'<span class="err">'+r.error+'</span>':'<b>'+r.calls.toLocaleString()+'</b> requests ('+r.pseudocode_calls.toLocaleString()+' pseudocode, '+r.grade_calls.toLocaleString()+' grades, '+r.chapter_calls+' chapters) · '+r.input_tokens.toLocaleString()+' tokens in, '+r.output_tokens.toLocaleString()+' out · '+(r.billed?'about <b>$'+r.cost_usd.toFixed(2)+'</b>':'no per-token bill (login mode), but it is slow and limited by your plan')+' · '+r.already_done.toLocaleString()+' already done and kept'})};
  if(start)start.onclick=function(){if(window.localStorage)localStorage.setItem('boc-provider',val('provider'));post('/api/run',form()).then(function(r){if(r.error){$('log').textContent=r.error}})};
  if(stop)stop.onclick=function(){post('/api/cancel')};
  function paint(e,running){if(!$('stage'))return;var total=e.total||0,done=e.done||0;
    $('stage').textContent=(running?'Working: ':'')+(e.stage||'idle');$('count').textContent=total?done+' of '+total:'';
    $('cost').textContent='$'+(e.cost||0).toFixed(2);$('cache').textContent=(e.cache_hits||0)+' reused from earlier runs';
    $('bar').style.width=total?Math.round(done/total*100)+'%':'0%'}
  function poll(){fetch('/api/status').then(function(r){return r.json()}).then(function(s){paint(s.event,s.running);
    var g=$('grades');if(g)g.innerHTML='<span class="d under">'+s.grades.UNDER+' under</span><span class="d best">'+s.grades.BEST+' best</span><span class="d over">'+s.grades.OVER+' over</span>';
    var l=$('log');if(l)l.textContent=s.messages.join('\n')}).catch(function(){})}
  if($('stage')){try{var es=new EventSource('/api/events');es.onmessage=function(m){paint(JSON.parse(m.data),true)}}catch(x){}setInterval(poll,2500);poll()}
  document.addEventListener('click',function(ev){var b=ev.target.closest('.regrade');if(!b)return;b.disabled=true;b.textContent='Grading…';
    post('/api/regrade',{unit:b.dataset.unit,provider:(window.localStorage&&localStorage.getItem('boc-provider'))||'claude-cli',second:b.dataset.second==='1'}).then(function(r){b.textContent=r.error?r.error:'Done';if(!r.error)setTimeout(function(){location.reload()},600)})});
})();
