import assert from 'node:assert/strict';
import {GENERATED_SLIDE_LAYOUT,layoutGeneratedSlidePages} from './generation-runtime.mjs';

const text=(id,left,top,width,content,height=40)=>({id,type:'text',left,top,width,height,rotate:0,
  content:`<p style="font-size:24px">${content}</p>`,defaultFontName:'Arial',defaultColor:'#000'});
const title={...text('title',50,50,900,''),content:'<p style="font-size:32px">双倒数作图</p>'};
const picture=(id,left,top,width,height,pixels=[1200,800])=>({id,type:'image',left,top,width,height,rotate:0,fixedRatio:true,
  src:'data:image/svg+xml,'+encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${pixels[0]}" height="${pixels[1]}"><!--${id}--></svg>`)});
const {margin,edge,width,height}=GENERATED_SLIDE_LAYOUT;
const beside=(a,b)=>a.left+a.width<=b.left||b.left+b.width<=a.left;

/** Every element once, inside the page, none on top of another. */
function pagesOf(elements) {
  const pages=layoutGeneratedSlidePages({type:'slide',elements});
  const shown=pages.flatMap(page=>page.elements).filter(element=>!element.id.startsWith('title'));
  assert.deepEqual(shown.map(element=>element.id).sort(),elements.filter(element=>element.id!=='title').map(element=>element.id).sort());
  for(const page of pages) for(const [index,a] of page.elements.entries()) {
    assert(a.left>=margin-0.01&&a.left+a.width<=width-margin+0.01&&a.top>=edge-0.01&&a.top+a.height<=height-edge+0.01,`${a.id} leaves the page`);
    for(const b of page.elements.slice(index+1)) assert(beside(a,b)||a.top+a.height<=b.top+0.01||b.top+b.height<=a.top+0.01,`${a.id} covers ${b.id}`);
  }
  // Laid out a second time (after a correction) nothing moves to another page.
  const again=layoutGeneratedSlidePages({type:'slide',elements:pages[0].elements});
  assert.equal(again.length,1);
  return pages;
}
const long='横轴截距等于负的一除以表观 Km，抑制剂浓度升高时它向原点移动。';

{ // The model sets the text beside the picture but gives its boxes too little height.
  const [page,...more]=pagesOf([title,text('a',50,150,420,long),picture('figure',510,150,440,330),text('b',50,200,420,long),text('c',50,250,420,long)]);
  assert.equal(more.length,0,'The picture stays with its explanation');
  const by=Object.fromEntries(page.elements.map(element=>[element.id,element]));
  assert(by.figure.width>=320);
  assert(by.figure.left>by.a.left+by.a.width-1,'The picture keeps its side');
  assert(by.a.top<by.b.top&&by.b.top<by.c.top);
  assert.equal(by.a.content,text('a',0,0,0,long).content);
  assert(Math.abs(by.figure.width/by.figure.height-1.5)<1e-6);
}
{ // A picture on the left stays on the left.
  const [page]=pagesOf([title,picture('figure',50,150,440,330),text('a',510,150,440,long+long),text('b',510,220,440,long)]);
  const by=Object.fromEntries(page.elements.map(element=>[element.id,element]));
  assert(by.figure.left<by.a.left);
}
{ // A wide scheme is larger under its text than beside it.
  const pages=pagesOf([title,text('a',50,150,900,long),picture('scheme',50,190,900,220,[1600,400]),text('b',50,380,900,'读图时先看截距。')]);
  assert.equal(pages.length,1);
  const by=Object.fromEntries(pages[0].elements.map(element=>[element.id,element]));
  assert(by.scheme.width>=700&&by.a.top<by.scheme.top&&by.scheme.top<by.b.top);
}
{ // A caption belongs to its picture.
  const [page,...more]=pagesOf([title,text('a',50,150,420,long),picture('figure',510,150,440,290),text('caption',510,450,440,'图 3  三条直线交于纵轴'),text('b',50,210,420,long)]);
  assert.equal(more.length,0);
  const by=Object.fromEntries(page.elements.map(element=>[element.id,element]));
  assert(by.caption.top>=by.figure.top+by.figure.height-0.01&&by.caption.left>by.a.left+by.a.width-1);
}
{ // More text than one page holds: the picture takes what fits, the rest follows in order.
  const texts=Array.from({length:7},(_,index)=>text(`t${index}`,50,150+index*40,420,`${index+1}. ${long}${long}`));
  const pages=pagesOf([title,picture('figure',510,150,440,330),...texts]);
  assert(pages.length>=2);
  assert(pages[0].elements.some(element=>element.id==='figure')&&pages[0].elements.some(element=>element.id==='t0'));
  assert.deepEqual(pages.flatMap(page=>page.elements).map(element=>element.id).filter(id=>/^t\d/.test(id)),texts.map(element=>element.id));
}
{ // Two pictures, each with its own explanation.
  const pages=pagesOf([title,picture('one',50,150,300,200),text('a',400,150,500,long),picture('two',50,360,300,200),text('b',400,360,500,long)]);
  const home=id=>pages.findIndex(page=>page.elements.some(element=>element.id===id));
  assert.equal(home('one'),home('a'));
  assert.equal(home('two'),home('b'));
}
{ // A whole page of a book is as high as the slide allows and still has its text beside it.
  const [page]=pagesOf([title,picture('sheet',50,150,250,350,[1190,1684]),text('a',320,150,600,long),text('b',320,200,600,long)]);
  const sheet=page.elements.find(element=>element.id==='sheet');
  assert(sheet.height>=300);
}
console.log('PASS: pictures stay with their text, keep side, shape and caption; nothing is lost or covered');
