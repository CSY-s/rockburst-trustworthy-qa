const corpusRender=render;
render=async function(){await corpusRender();
 if(step===0){
  const section=document.createElement('section');section.className='card';section.innerHTML=`<h3>找资料 · 七类全文库</h3><p>原有资料与补充全文统一展示。英文原文可用中文术语检索；待OCR和规范待复核资料仅供浏览。</p><div class="toolbar"><input id="library-query" placeholder="搜索题名或编号"><select id="library-category">${options()}</select><select id="library-status"><option value="">全部状态</option><option value="available">可本地检索</option><option value="needs_review">待OCR／复核</option></select></div><p id="library-count"></p>`;
  const cards=[...document.querySelectorAll('#content>article.card')];$('#content').prepend(section);
  function filter(){let count=0;catalog.documents.forEach((d,i)=>{const yes=(d.title+' '+d.id).toLowerCase().includes($('#library-query').value.toLowerCase())&&(!$('#library-category').value||d.category===$('#library-category').value)&&(!$('#library-status').value||d.status===$('#library-status').value);cards[i].hidden=!yes;if(yes)count++});$('#library-count').textContent=`当前显示 ${count} / ${cards.length} 份资料`}
  for(const id of ['library-query','library-category','library-status'])$('#'+id).addEventListener('input',filter);filter();
  catalog.documents.forEach((d,i)=>{const m=d.metadata||{};const info=document.createElement('p');info.innerHTML=`<small>${E(m.document_type||'')} · ${E(m.parse_status||'原有解析')} · ${m.pages?E(m.pages)+'页':''} · 原编号 ${E((m.previous_ids||[]).join('、')||d.id)}</small> <a href="/api/documents/${encodeURIComponent(d.id)}/original" target="_blank" rel="noopener">打开PDF原件</a>`;cards[i].append(info)});
 }
 if(step===2){const section=document.createElement('section');section.className='card';section.innerHTML='<h3>新增案例全文 · 待结构化复核</h3><p>先查看全文和原文片段，再核对岩性、埋深、应力、措施与效果；这里不将论文标题当作已核实案例字段。</p>'+catalog.documents.filter(d=>d.category==='06'&&d.id.startsWith('RBSUP')).map(d=>`<article><h3>${E(d.title)}</h3><small>条件与效果尚未逐字段核对</small><div class="toolbar"><button data-document="${E(d.id)}">查看原文片段</button><a target="_blank" href="/api/documents/${E(d.id)}/original">打开案例全文</a></div></article>`).join('');$('#content').prepend(section)}
};
const corpusShowDocument=showDocument;
showDocument=async function(id,chunk){await corpusShowDocument(id,chunk);if(!$('#detail-body').textContent.trim())$('#detail-body').innerHTML=`<p>此文件为扫描件，尚无可靠正文；请打开原件查看，后续OCR核对后再进入检索。</p><a target="_blank" href="/api/documents/${encodeURIComponent(id)}/original">打开PDF原件</a>`};
