import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {GENERATED_SLIDE_LAYOUT,layoutGeneratedSlidePages} from './generation-runtime.mjs';

// ADR 0059: a page keeps the arrangement it was written in, and a page that is a little too full
// gets smaller distances and letters before it gets a second page with one line on it.
const katex=createRequire(new URL('../../upstream/OpenMAIC/package.json',import.meta.url))('katex');
const {margin,edge,width,height}=GENERATED_SLIDE_LAYOUT;
const text=(id,left,top,wide,lines,high=40)=>({id,type:'text',left,top,width:wide,height:high,rotate:0,
  content:[lines].flat().map(line=>`<p style="font-size:24px">${line}</p>`).join(''),defaultFontName:'',defaultColor:'#333'});
const formula=(id,left,top,wide,latex)=>({id,type:'latex',left,top,width:wide,height:60,rotate:0,latex,color:'#000',fixedRatio:true,
  html:katex.renderToString(latex,{displayMode:true,strict:false})});
const title={...text('title',60,50,880,''),content:'<p style="font-size:32px"><strong>计算表观 Km 与 Ki</strong></p>'};
const letters=element=>Math.max(...[...JSON.stringify(element).matchAll(/font-size:\s*(\d+)px/g)].map(found=>+found[1]));

function pagesOf(elements) {
  const pages=layoutGeneratedSlidePages({type:'slide',elements});
  const shown=pages.flatMap(page=>page.elements).filter(element=>!element.id.startsWith('title'));
  assert.deepEqual(shown.map(element=>element.id).sort(),elements.slice(1).map(element=>element.id).sort());
  for(const page of pages) for(const [index,a] of page.elements.entries()) {
    assert(a.left>=margin-0.01&&a.left+a.width<=width-margin+0.01&&a.top>=edge-0.01&&a.top+a.height<=height-edge+0.01,`${a.id} leaves the page`);
    for(const b of page.elements.slice(index+1)) assert(a.left+a.width<=b.left+0.01||b.left+b.width<=a.left+0.01||a.top+a.height<=b.top+0.01||b.top+b.height<=a.top+0.01,`${a.id} covers ${b.id}`);
  }
  // After a correction the page is laid out again: nothing may move or grow by that.
  for(const page of pages) {
    const again=layoutGeneratedSlidePages({type:'slide',elements:page.elements});
    assert.equal(again.length,1);
    assert.deepEqual(again[0].elements.map(letters=>[letters.id,letters.content]),page.elements.map(letters=>[letters.id,letters.content]));
  }
  return pages;
}
const by=page=>Object.fromEntries(page.elements.map(element=>[element.id,element]));

{ // Two columns whose boxes were estimated too low stay two columns, each under its own heading.
  const [page,...more]=pagesOf([title,
    text('left','60',130,420,'<strong>由米氏方程反求</strong>'),text('right',520,130,420,'<strong>竞争性抑制求 Ki</strong>'),
    formula('f1',60,180,420,'K_{m,app}=40\\left(\\frac{100}{57}-1\\right)'),formula('f2',520,180,420,'K_{m,app}=K_m\\left(1+\\frac{[I]}{K_i}\\right)'),
    text('check',60,230,420,['[S]=20、v=40：约 30 mmol/L','[S]=80、v=73：约 30 mmol/L']),formula('f3',520,240,420,'K_i=\\frac{2}{30/15-1}=2'),
    text('result',60,320,880,'结果：表观 Km 约 30 mmol/L，Ki 约 2 mmol/L。')].map(element=>({...element,left:+element.left})));
  assert.equal(more.length,0);
  const on=by(page);
  for(const id of ['f1','check']) assert(Math.abs(on[id].left-on.left.left)<1&&on[id].top>on.left.top);
  for(const id of ['f2','f3']) assert(Math.abs(on[id].left-on.right.left)<1&&on[id].top>on.right.top);
  assert(on.right.left>on.left.left+on.left.width&&on.result.top>Math.max(on.check.top,on.f3.top)&&on.result.width===900);
}
{ // One line too much does not get a page of its own.
  const lines=(id,top)=>text(id,60,top,880,['横轴截距等于负的一除以表观 Km，抑制剂浓度升高时它向原点移动，直线变陡。','纵轴截距等于一除以 Vmax，竞争性抑制时不变。']);
  const pages=pagesOf([title,lines('a',130),lines('b',230),lines('c',330),text('d',60,430,880,'读斜率时至少取五个点，并核对两个截距。')]);
  assert.equal(pages.length,1);
  assert(letters(by(pages[0]).a)>=20);
  assert.equal(new Set(pages[0].elements.slice(1).map(letters)).size,1,'All letters of a page have one size');
}
{ // What fits keeps its 24 px, and Latin letters are not counted as wide as Chinese ones.
  const [page,...more]=pagesOf([title,text('a',60,130,430,'Km,app = [S](Vmax/v − 1)'),text('b',510,130,430,'Ki = [I]/(Km,app/Km − 1)')]);
  assert.equal(more.length,0);
  assert.equal(letters(by(page).a),24);
  assert(by(page).a.height<=70,'One line of formula text is measured as one line');
}
{ // Twice as much as a page holds: two pages, both filled, no heading at the end of the first.
  const block=(id,top)=>[text(`h${id}`,60,top,880,`<strong>第 ${id} 步</strong>`),text(`t${id}`,60,top+40,880,['先由课堂数据求出表观 Km，再把它代入竞争性抑制的关系式，逐项写出数值和单位。','核对另外两组数据，结果应当接近。'])];
  const pages=pagesOf([title,...block(1,130),...block(2,230),...block(3,330),...block(4,430)]);
  assert.equal(pages.length,2);
  for(const page of pages) {
    const ids=page.elements.map(element=>element.id);
    assert(!/^h/.test(ids.at(-1)),'A heading stands above its text');
    for(const id of ids.filter(id=>/^t\d/.test(id))) assert(ids.includes(`h${id.slice(1)}`));
    assert(page.elements.length>=4);
  }
  assert.deepEqual(pages.flatMap(page=>page.elements).map(element=>element.id).filter(id=>/^t\d/.test(id)),['t1','t2','t3','t4']);
}
{ // A table keeps its place beside the text and gets the same letters.
  const cell=(id,value)=>({id,text:value,colspan:1,rowspan:1});
  const table={id:'table',type:'table',left:490,top:145,width:450,height:250,rotate:0,outline:{width:1,color:'#999',style:'solid'},cellMinHeight:30,colWidths:[1,1,1],
    data:Array.from({length:6},(_,row)=>[cell(`a${row}`,row?`${row*5}`:'[S]'),cell(`b${row}`,row?`${row*11}`:'v'),cell(`c${row}`,row?`0.0${row}`:'1/v')])};
  const [page,...more]=pagesOf([title,text('why',60,145,405,['低 [S] 对应较大的 1/[S]；v 越小，误差对 1/v 的影响越明显。']),table,
    text('note',60,400,405,'倒数误差近似与 1/v² 成正比。'),text('caption',490,407,450,'课堂数据：五组点整体读趋势。'),text('end',60,500,880,'<strong>至少取五点；同时核对截距与斜率。</strong>')]);
  assert.equal(more.length,0);
  const on=by(page);
  assert(on.table.left>on.why.left+on.why.width-1&&on.caption.top>=on.table.top+on.table.height-0.01&&on.end.top>on.caption.top);
}
console.log('PASS: pages keep columns, headings and letters; one line too much gets no page of its own');
