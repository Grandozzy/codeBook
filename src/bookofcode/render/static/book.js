(function(){
  var q=document.getElementById('q'),res=document.getElementById('results'),idx=window.BOOK_INDEX||[];
  if(q){q.addEventListener('input',function(){
    var t=q.value.trim().toLowerCase();if(t.length<2){res.hidden=true;return}
    var words=t.split(/\s+/),hits=[];
    for(var i=0;i<idx.length&&hits.length<30;i++){var e=idx[i],h=(e.t+' '+e.c+' '+e.s+' '+e.k).toLowerCase(),ok=true;
      for(var w=0;w<words.length;w++){if(h.indexOf(words[w])<0){ok=false;break}}if(ok)hits.push(e)}
    res.innerHTML=hits.map(function(e){return '<li><a href="'+e.u+'">'+esc(e.t)+'</a><small>'+esc(e.k)+' · '+esc(e.c)+(e.g?' · '+e.g.toLowerCase():'')+'</small></li>'}).join('')||'<li><small>No matches</small></li>';
    res.hidden=false});}
  function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
  document.querySelectorAll('.filters button').forEach(function(b){b.addEventListener('click',function(){
    var f=b.dataset.filter;document.querySelectorAll('.filters button').forEach(function(x){x.classList.toggle('on',x===b)});
    document.querySelectorAll('.unit').forEach(function(u){u.classList.toggle('hidden',f!=='ALL'&&u.dataset.grade!==f)})})});
})();
