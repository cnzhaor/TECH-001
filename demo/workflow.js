"use strict";
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
const $ = id => document.getElementById(id);
const panel = $("workspace");
const topics = {product_type:"商品品类", appearance:"外观", product_dimensions:"本体尺寸",
  surface_appearance:"表面与细节", usage:"用途", material_composition:"材质成分",
  pack_quantity:"包装数量", performance_claims:"性能声明"};
const roleNames = {hero:"主图",detail:"细节图",dimensions:"尺寸图",scene:"场景图"};
const phases = [["导入商品",["import"]],["选 SKU 与实拍",["select","assets"]],["核对事实",["facts"]],
  ["审核分镜",["board","planned"]],["核对底图",["pending","review"]],["下载",["done"]]];
let state = null, working = false, poll, configuration = {};
const media = name => "/flow/"+state.id+"/"+name;
const msg = value => { $("feedback").textContent = value; };
async function api(path, data) {
  const options = data === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json"},
    body: data instanceof File ? data : JSON.stringify(data)};
  const r = await fetch(path, options);
  const json = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(json.message || "无法完成请求，请检查工作台连接。");
  return json;
}
function add(tag, text, parent=panel) { const el = node(tag,text); parent.append(el); return el; }
function button(text, fn, secondary=false, parent=panel) {
  const b = node("button",text,"button "+(secondary?"secondary":"primary"));
  b.type="button"; b.onclick = () => run(fn); parent.append(b); return b;
}
async function run(fn) {
  if (working) return;
  working=true; panel.inert=true; msg("");
  try { await fn(); } catch(e) { msg(e.message); }
  finally { working=false; panel.inert=false; }
}
function selectList(label, entries, parent=panel) {
  const l = add("label",label,parent), select = add("select",null,l);
  for(const [value, name] of entries) select.add(new Option(name, value));
  return select;
}
function link(text, href, parent=panel) {
  const a=add("a",text,parent); a.href=href; return a;
}
function photo(path, title, parent) {
  const f=add("figure",null,parent), a=link("",path,f), img=add("img",null,a);
  img.src=path; img.alt=title; img.loading="lazy"; a.target="_blank"; a.rel="noopener";
  add("figcaption",title,f); return img;
}
function adopt(s) {
  state=s; history.replaceState(null,"","#"+s.id);
  localStorage.setItem("tech001-flow",s.id); draw();
}
const step = async (action, data={}) => adopt(await api("/flow-action",{id:state.id,revision:state.revision,action,...data}));
async function refresh() {
  try { adopt(await api(media("state"))); }
  catch(e) { msg(e.message+" 正在重新连接。"); poll=setTimeout(refresh,2200); }
}
function back() {button("返回上一步调整",()=>step("back"),true);}
function newImport() {
  state=null; history.replaceState(null,"",location.pathname); draw();
}
function checkConnection(type) {
  if (!configuration[type]) {
    $("settings").open=true; $("settings").scrollIntoView({block:"center"});
    throw Error("请先填写下方的模型连接设置。");
  }
}
function billed(text, type, action) {
  checkConnection(type);
  if(window.confirm(text)) return action();
}
function importUI() {
  add("h2","导入 1688 商品");
  add("p","在 1688 商品详情页用题包采集插件导出 JSON，再选择导出文件。");
  link("打开采集插件说明 ↗","https://github.com/ndjefn/-/blob/main/tests/TECH-001/materials/collector/README.md").target="_blank";
  const actions=add("div",null); actions.className="flow-actions";
  const field=add("input",null,add("label","选择商品 JSON",actions)); field.type="file"; field.accept=".json,application/json";
  field.onchange=()=>run(async()=>{ const f=field.files[0]; if(!f)return;
    if(f.size>4*1024*1024)throw Error("文件超过 4 MiB，请按商品分别导出。");
    adopt(await api("/import",f)); });
  button("用示例商品开始",async()=>adopt(await api("/import-sample",{})),true,actions);
  const last=localStorage.getItem("tech001-flow");
  if(last)button("继续上次流程",async()=>adopt(await api("/flow/"+last+"/state")),true,actions);
}
function selectUI() {
  add("h2","选择商品和规格");
  const available=state.products.filter(p=>p.skus.length);
  const offer=selectList("商品",available.map(p=>[p.offer,p.name+" · "+p.offer]));
  const sku=selectList("规格（SKU）",[]);
  function update(){sku.replaceChildren(); for(const v of available[offer.selectedIndex].skus)
    sku.add(new Option(v.name+" · "+v.id,v.id));}
  offer.onchange=update; update();
  button("确认 SKU 并读取素材",()=>step("collect",{offer:offer.value,sku:sku.value}));
}
function assetsUI() {
  add("h2","选择同款实拍");
  add("p","已取得 "+state.downloaded+" / "+state.total+" 个素材。规格实拍已选，请再选 1 至 8 张能说明细节、尺寸和用途的详情图。");
  const grid=add("div",null); grid.className="flow-pics"; photo(media("sku"),"规格实拍",grid);
  const chosen=new Set();
  for(const i of state.details) {
    const tile=add("div",null,grid); photo(media("detail-"+i),"详情图 "+i,tile);
    const label=add("label",null,tile), c=add("input",null,label); c.type="checkbox"; label.append("采用此图");
    if(state.offer==="1018002071801" && state.sku==="6194052738830" && [20,18,11,14,15].includes(i)){
      c.checked=true; chosen.add(i);}
    c.onchange=()=>{if(c.checked)chosen.add(i);else chosen.delete(i);};
  }
  button("分析所选实拍",()=>{
    if(chosen.size<1||chosen.size>8)throw Error("请选择 1 至 8 张详情图。");
    return billed("将所选实拍和商品字段发给推理模型，使用测试额度。继续吗？","reason",
      ()=>step("analyze",{details:[...chosen]}));
  });
}
function factsUI() {
  add("h2","核对候选事实"); add("p","对照拼图与原始字段，勾选有直接依据的事实。");
  const evidence=add("details",null); add("summary","查看编号实拍与原始字段",evidence);
  photo(media("sheet"),"模型实际读取的实拍拼图",evidence);
  for(const [k,v] of Object.entries(state.fields)) add("p",k+" · "+v,evidence);
  const keys=new Set();
  for(const [k,r] of Object.entries(state.facts)) {
    const l=add("label",null); l.className="flow-row";
    const c=add("input",null,l); c.type="checkbox"; c.disabled=r.status!=="candidate" ||
        ["material_composition","pack_quantity","performance_claims"].includes(k);
    c.onchange=()=>{if(c.checked)keys.add(k);else keys.delete(k);};
    l.append(topics[k]+" · "+({candidate:"待核对",unknown:"未知",conflict:"证据冲突",unverified:"未核实"}[r.status]));
    add("p",r.value,l); add("small","依据 "+r.sources.join(" / "),l);
  }
  button("采用勾选事实并生成俄语分镜",()=>billed("把核准的事实发给推理模型生成俄语分镜，使用测试额度。继续吗？",
    "reason",()=>step("plan",{keys:[...keys]}))); back();
}
function boardUI() {
  add("h2","审核四张卡的分镜"); add("p","修改俄语文案和构图，选定细节与场景的证据图。");
  const controls={};
  for(const r of state.cards) {
    const group=add("fieldset",null); add("legend",roleNames[r.role],group);
    const copy=add("textarea",null,add("label","俄语文案",group)); copy.value=r.copyRu;
    const comp=add("textarea",null,add("label","构图说明",group)); comp.value=r.compositionZh;
    add("small","依据 "+r.sourceFields.join(" / "),group);
    let p=null;
    if(["detail","scene"].includes(r.role)){
      const opts=state.options[r.role]; p=selectList("采用的实拍",opts.map(k=>[k,k]),group);
      p.value=r.sourceFields.find(k=>opts.includes(k)&&k.startsWith("detailImages")) || opts[0] || "";
      if(opts.length){
        const f=add("img",null,group); f.className="flow-thumb";
        p.onchange=()=>{f.src=p.value===state.skuField?media("sku"):media("detail-"+p.value.match(/\d+/)[0]);}; p.onchange();
      }else add("p","本项缺少已核实的实拍，请返回选材。",group);
    }
    controls[r.role]=()=>({copy:copy.value,composition:comp.value,photo:p?.value});
  }
  button("确认分镜",()=>step("confirm",{cards:Object.fromEntries(Object.entries(controls).map(([k,v])=>[k,v()]))})); back();
}
function plannedUI() {
  add("h2","生成主图底图"); add("p",state.cards[0].compositionZh);
  add("p","模型使用所选 SKU 的实拍和核准的细节参考，生成一张无字底图。四图排版使用审核后的俄语文案。");
  button("在线生成一张底图",()=>billed("本次将向生图模型提交商品参考图和构图说明，使用测试额度。继续吗？","image",()=>step("generate"))); back();
}
function reviewUI(){
  add("h2","核对主图底图"); add("p","检查形状、颜色、印花比例和额外物件。");
  const grid=add("div",null); grid.className="image-pair studio-pair";
  photo(media("sku"),"SKU 实拍",grid); const img=photo(media("base"),"本次生成",grid);
  const approve=button("核对通过，生成四张图",()=>step("render",{digest:state.digest}));
  approve.disabled=!img.complete || !img.naturalWidth;
  img.onload=()=>approve.disabled=false;
  button("弃用此底图并调整分镜",async()=>{await step("discard");},true);
}
function doneUI(){
  add("h2","本次商品套图");
  const dl=link("下载整套 ZIP",media("suite.zip")); dl.download="商品套图.zip"; dl.className="button primary";
  const grid=add("div",null); grid.className="gallery";
  ["01-hero.png","02-detail.png","03-dimensions.png","04-dishes.png"].forEach((file,i)=>{
    const box=add("article",null,grid); photo(media(file),Object.values(roleNames)[i],box);
    link("下载 PNG",media(file),box).download=file;
  });
}
function draw(){
  clearTimeout(poll); panel.replaceChildren(); const phase=state?.phase||"import";
  $("steps").replaceChildren(...phases.map(([name,items])=>{const n=node("span",name); if(items.includes(phase))n.setAttribute("aria-current","step");return n;}));
  panel.setAttribute("aria-busy",String(!!state?.busy));
  msg(state?.message||"");
  if(state?.busy){add("h2","正在"+({select:"读取商品实拍",assets:"分析商品事实",facts:"生成俄语分镜",board:"保存复核记录",
    planned:"生成主图底图",pending:"查询原任务",review:"处理本次底图"}[phase]||"处理")); add("p","进度会自动更新。");
    poll=setTimeout(refresh,1000);return;}
  if(state?.skuName) add("small",state.skuName+" · SKU "+state.sku);
  ({import:importUI,select:selectUI,assets:assetsUI,facts:factsUI,board:boardUI,planned:plannedUI,
    pending:()=>{add("h2","底图等待交付");button("查询原任务",()=>step("recover"));},review:reviewUI,done:doneUI})[phase]();
  if(state)button("导入另一份商品",newImport,true);
}
async function config(){
  configuration=await api("/configuration");
  $("connections").textContent="推理模型"+(configuration.reason?"已配置":"待配置")+" · 生图模型"+(configuration.image?"已配置":"待配置");
}
$("settings-form").onsubmit=e=>{e.preventDefault(); run(async()=>{
  await api("/configuration",Object.fromEntries(new FormData(e.target))); e.target.reset(); await config(); msg("本次工作台设置已应用。");
});};
(async()=>{
  try{await config(); const id=location.hash.slice(1);
    if(/^[0-9a-f]{32}$/.test(id)){adopt(await api("/flow/"+id+"/state"));return;}
    draw();
  }catch(e){draw();msg(e.message);}
})();
