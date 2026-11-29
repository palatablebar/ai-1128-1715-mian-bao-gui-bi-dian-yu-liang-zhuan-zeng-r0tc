function make(tag,cls,text){
  const element=document.createElement(tag);
  if(cls) element.className=cls;
  if(text!=null) element.textContent=text;
  return element;
}
function short(row){ return row.key.split('-').at(-1); }
function dot(row,state,text,select){
  const button=make('button','chart-mark '+state,text);
  button.type='button';
  button.dataset.plotKey=row.key;
  button.setAttribute('aria-label',row.key+' '+row.cohort);
  button.title=row.key+' · '+row.cohort;
  button.addEventListener('click',()=>select(row.key));
  return button;
}
function bar(amount,cls){
  const span=make('span',cls);
  span.style.width=`${Math.max(0,Math.min(1,amount))*100}%`;
  return span;
}
export function draw(target,rows,preview,select){
  target.replaceChildren();
  if(!rows.length){ target.append(make('p','empty','当前筛选没有可绘制单据。')); return; }
  const limit=Math.max(1,...rows.map(row=>row.upper));
    const outcome=make('div','donation-stacks');
    for(const [cohort,batch] of Map.groupBy(rows,row=>row.cohort)){
      const pile=make('article','counter-stack'); pile.append(make('h3','',cohort));
      for(const row of batch){
        const postcard=dot(row,row.status,short(row),select);
        postcard.append(make('strong','',Math.round(row.forecast)+' 件')); pile.append(postcard);
      }
      outcome.append(pile);
    }
    target.append(outcome);
}
