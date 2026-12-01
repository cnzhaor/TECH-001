"use strict";
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
const $ = id => document.getElementById(id);
const panel = $("workspace");
const build = new URL(document.currentScript.src).searchParams.get("build");
const topics = {product_type:"商品品类", appearance:"外观", product_dimensions:"本体尺寸",
  surface_appearance:"表面与细节", usage:"用途", material_composition:"材质成分",
  pack_quantity:"包装数量", performance_claims:"性能声明"};
const roleNames = {product:"商品全貌图",hero:"商品全貌图",detail:"细节图",selling_point:"卖点图",function:"功能图",dimensions:"尺寸图",scene:"场景图"};
const photoRoles = ["detail","selling_point","function","scene"];
const cardName = row => row.purpose === "alternate" ? "补充展示图" : roleNames[row.role];
const copyStyleOptions = [["headline","标题"],["body","正文"],["badge","卖点徽章"],["dimension","尺寸标注"]];
const phases = [["导入商品",["import"]],["选 SKU 与实拍",["select","assets"]],["核对事实",["facts"]],
  ["Ozon 样式参考",["references"]],["审核分镜",["board","planned"]],
  ["逐图生成",["pending","failed"]],["下载",["done"]]];
let state = null, working = false, poll, configuration = {}, sampleProducts = [];
const media = name => "/flow/"+state.id+"/"+name;
const msg = value => { $("feedback").textContent = value; };
async function api(path, data) {
  const headers = {"X-Workbench-Build": build};
  const options = {headers};
  if (data !== undefined) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = data instanceof File ? data : JSON.stringify(data);
  }
  const r = await fetch(path, options);
  const json = await r.json().catch(() => ({}));
  if (r.status === 409) throw new WorkbenchUpdated(json.message);
  if (!r.ok) throw Error(json.message || "无法完成请求，请检查工作台连接。");
  return json;
}
class WorkbenchUpdated extends Error {}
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
  draw();
}
const step = async (action, data={}) => adopt(await api("/flow-action",{id:state.id,revision:state.revision,action,...data}));
async function refresh() {
  try { adopt(await api(media("state"))); }
  catch(e) {
    if (e instanceof WorkbenchUpdated) { msg(e.message); return; }
    msg(e.message+" 正在重新连接。"); poll=setTimeout(refresh,2200);
  }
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
  const actions=add("div",null);
  const field=add("input",null,add("label","选择商品 JSON",actions)); field.type="file"; field.accept=".json,application/json";
  field.onchange=()=>run(async()=>{ const f=field.files[0]; if(!f)return;
    if(f.size>4*1024*1024)throw Error("文件超过 4 MiB，请按商品分别导出。");
    adopt(await api("/import",f)); });
  for (const sample of sampleProducts) {
    button(sample.label,async()=>adopt(await api("/import-sample",{sample:sample.id})),true,actions);
  }
}
function selectUI() {
  add("h2","选择商品和规格");
  const available=state.products.filter(p=>p.skus.length);
  const offer=selectList("商品",available.map(p=>[p.offer,p.name+" · "+p.offer]));
  const preferredOffer = available.find(product=>product.skus.some(item=>item.id===state.preferredSku));
  if (preferredOffer) offer.value=preferredOffer.offer;
  const sku=selectList("规格（SKU）",[]);
  function update(){sku.replaceChildren(); for(const v of available[offer.selectedIndex].skus)
    sku.add(new Option(v.name+" · "+v.id,v.id));}
  offer.onchange=update; update();
  if (preferredOffer) sku.value=state.preferredSku;
  button("确认 SKU 并让 AI 选图",()=>billed("将当前规格实拍和可用详情图提交给视觉模型选图，使用推理额度。继续吗？",
    "reason",()=>step("collect_recommend",{offer:offer.value,sku:sku.value})));
  button("手动选择实拍",()=>step("collect",{offer:offer.value,sku:sku.value}),true);
}
function assetsUI() {
  add("h2","选择同款实拍");
  add("p","已取得 "+state.downloaded+" / "+state.total+" 个素材。"+
    (state.photoReasons ? "AI 推荐了 "+Object.keys(state.photoReasons).length+" 张详情图，可调整勾选后继续。" :
      "可让 AI 对照规格实拍选图，也可手动勾选 1 至 8 张详情图。"));
  const grid=add("div",null); grid.className="flow-pics"; photo(media("sku"),"规格实拍",grid);
  const chosen=new Set();
  const defaults = state.selectedDetails || [];
  for(const i of state.details) {
    const tile=add("div",null,grid); photo(media("detail-"+i),"详情图 "+i,tile);
    const label=add("label",null,tile), c=add("input",null,label); c.type="checkbox"; label.append("采用此图");
    if(defaults.includes(i)){c.checked=true; chosen.add(i);}
    c.onchange=()=>{if(c.checked)chosen.add(i);else chosen.delete(i);};
    if(state.photoReasons?.[i]) add("small",state.photoReasons[i],tile);
  }
  if(state.details.length) button(state.photoReasons ? "让 AI 重新选图" : "让 AI 选图",()=>billed(
    "将本次规格实拍和详情图提交给视觉模型，用新的推荐更新勾选。继续吗？","reason",
    ()=>step("recommend",{details:[...chosen]})),true);
  button("按默认规则自动生成",()=>{
    if(chosen.size<1||chosen.size>8) throw Error("请选择 1 至 8 张详情图。");
    checkConnection("image");
    return billed("将使用推理和生图额度，根据商品事实、所选详情图和 Ozon 版式绘制整套图片。继续吗？",
      "reason",()=>step("auto_generate",{details:[...chosen],compositionVersion:1}));
  });
  button("分步分析与调整",()=>{
    if(chosen.size<1||chosen.size>8)throw Error("请选择 1 至 8 张详情图。");
    return billed("将所选实拍和商品字段发给推理模型，使用测试额度。继续吗？","reason",
      ()=>step("analyze",{details:[...chosen]}));
  });
}
function factsUI() {
  add("h2","核对商品事实");
  add("p","本次 AI 分析中有直接依据的候选项已预选。可查看原始证据，取消不适用的结论。");
  const evidence=add("details",null); add("summary","查看编号实拍与原始字段",evidence);
  photo(media("sheet"),"模型实际读取的实拍拼图",evidence);
  for(const [k,v] of Object.entries(state.fields)) add("p",k+" · "+v,evidence);
  const verified = new Set(state.verifiedKeys);
  const keys = new Set(verified);
  for(const [k,r] of Object.entries(state.facts)) {
    const l=add("label",null); l.className="flow-row";
    const c=add("input",null,l); c.type="checkbox"; c.disabled=r.status!=="candidate" ||
        ["material_composition","pack_quantity","performance_claims"].includes(k);
    c.checked = verified.has(k);
    const title = add("span", null, l);
    const updateTitle = () => {
      const status = verified.has(k) || c.checked ? "已核实" :
        {candidate:"待核对",unknown:"未知",conflict:"证据冲突",unverified:"未核实"}[r.status];
      title.textContent = topics[k]+" · "+status;
    };
    updateTitle();
    c.onchange=()=>{if(c.checked)keys.add(k);else keys.delete(k);updateTitle();};
    add("p",r.value,l); add("small","依据 "+r.sources.join(" / "),l);
    for (const feature of r.visualFeatures || []) add("small",feature.name+" · "+feature.value+" · "+feature.source,l);
  }
  button("采用勾选事实并从题包图库选参考",()=>billed("将本次选用的商品事实和题包图库的设计观察提交给推理模型，使用测试额度。继续吗？","reason",()=>step("references",{keys:[...keys],compositionVersion:1}))); back();
}
function sourceLink(label, url, parent) {
  const source = link(label, url, parent);
  source.target = "_blank"; source.rel = "noopener";
}
function referenceImage(caseInfo, image, parent) {
  const caption = caseInfo.name+" · 图 "+image.number;
  photo("/ozon-previews/"+caseInfo.id+"-"+image.number+".jpg",caption,parent);
  sourceLink("查看 Ozon 原图",image.imageUrl,parent);
}
function chosenReference(design, role, parent) {
  const selected = design?.selections?.[role];
  if (!selected) return;
  referenceImage(selected, selected, parent);
  sourceLink(selected.name,selected.productUrl,parent);
  add("p",selected.observation,parent);
  add("p","采用理由 · "+selected.reason,parent);
  const layout=design.layoutStyles?.[role];
  if (layout) add("p","计划版式 · "+layoutNames[layout],parent);
  if (selected.layoutNote) add("p",selected.layoutNote,parent);
  if(selected.replacementReason) sourceLink("题包原链接 · "+selected.originalName,selected.originalUrl,parent);
}
function referenceLibrary(parent) {
  const group=add("details",null,parent);
  add("summary","浏览题包参考库（10 套）",group);
  group.ontoggle=async()=>{
    if(!group.open || group.dataset.loaded) return;
    group.dataset.loaded="1";
    try {
      const catalog=await api("/ozon-library");
      for(const item of catalog) {
        const entry=add("details",null,group);
        add("summary",item.name+" · "+item.images.length+" 张",entry);
        add("p",item.summary,entry);
        sourceLink("Ozon 商品页",item.productUrl,entry);
        if(item.replacementReason) {
          add("p",item.replacementReason,entry);
          sourceLink("题包原链接 · "+item.originalName,item.originalUrl,entry);
        }
        const gallery=add("div",null,entry); gallery.className="flow-pics";
        for(const image of item.images) {
          const tile=add("div",null,gallery);
          referenceImage(item,image,tile); add("p",image.observation,tile);
        }
      }
    } catch(e) { delete group.dataset.loaded; msg(e.message); }
  };
}
function referenceUI() {
  add("h2","Ozon 样式参考");
  const reference = state.ozonReference;
  referenceLibrary(panel);
  if (!reference?.selections) {
    add("p","请返回事实页，按本次商品从题包图库选择参考。");
    back(); return;
  }
  const form = add("fieldset", null);
  add("legend","各图位的版式与标题配色",form);
  const styles = {}, layouts = {};
  for (const [role, name] of Object.entries(roleNames)) {
    if (!reference.selections[role]) continue;
    const group=add("fieldset",null,form); add("legend",name,group);
    chosenReference(reference,role,group);
    const choices = (reference.selections[role].layouts || ["top"]).filter(layout=>layoutNames[layout]);
    const style = selectList("Ozon 版式",choices.map(layout=>[layout,layoutNames[layout]]),group);
    style.value = choices.includes(reference.layoutStyles?.[role]) ? reference.layoutStyles[role] :
      choices.find(layout=>layout!=="top") || "top";
    styles[role] = style;
    if (photoRoles.includes(role)) {
      const tone = selectList("标题底色",[["light","浅色"],["dark","深色"]],group);
      tone.value = reference?.photoLayouts?.[role] || (["selling_point","scene"].includes(role) ? "dark" : "light");
      layouts[role] = tone;
    }
  }
  button("保存版式并生成俄语分镜",()=>billed("将核实事实和版式提交给推理模型，使用测试额度。继续吗？",
    "reason",()=>step("plan",{
      keys:state.factKeys,
      designRules:reference.rules,
      styleLayouts:Object.fromEntries(Object.entries(styles).map(([role,input])=>[role,input.value])),
      photoLayouts:Object.fromEntries(Object.entries(layouts).map(([role,input])=>[role,input.value]))
    })));
  back();
}
function photoControl(role, select, group, initialCrop) {
  const preview = add("canvas", null, group);
  preview.setAttribute("aria-label", "生图参考区域预览");
  preview.style.maxWidth = "100%";
  const editor = add("details", null, group);
  add("summary", "调整生图参考区域", editor);
  const hint = add("p", null, editor);
  const full = [0, 0, 100, 100];
  const edges = ["左边界", "上边界", "右边界", "下边界"].map(name => {
    const input = add("input", null, add("label", name, editor));
    input.type = "number"; input.min = "0"; input.max = "100";
    return input;
  });
  let source;
  const bounds = () => edges.map(input => input.valueAsNumber);
  const paint = () => {
    if (!source?.naturalWidth) return;
    const {naturalWidth:w, naturalHeight:h} = source;
    const values = bounds();
    const valid = values.every(v => Number.isInteger(v) && v >= 0 && v <= 100) &&
      values[2] - values[0] >= 5 && values[3] - values[1] >= 5;
    let regions = [[0,0,w,h]];
    if (editor.open && valid) {
      const [left, top, right, bottom] = values.map((edge,i) => Math.floor(edge * (i % 2 ? h : w) / 100));
      if (right > left && bottom > top) regions = [[left,top,right,bottom]];
      const small=Math.min(right-left,bottom-top)<160;
      hint.textContent="当前裁切 "+(right-left)+" × "+(bottom-top)+" 像素。"+(small?" 请检查放大后的清晰度。":"");
    } else if (editor.open) {
      hint.textContent="请输入有效的裁切边界。";
    }
    const thumbnails = regions.map(([x,y,right,bottom]) => {
      const width = right-x, height = bottom-y;
      const scale = Math.min(300/width,160/height);
      return {x,y,width,height, dw:Math.round(width*scale), dh:Math.round(height*scale)};
    });
    preview.width = 300;
    preview.height = thumbnails.reduce((height, item) => height + item.dh + 6, 0) - 6;
    const ctx = preview.getContext("2d");
    let y = 0;
    for (const item of thumbnails) {
      ctx.drawImage(source,item.x,item.y,item.width,item.height,(300-item.dw)/2,y,item.dw,item.dh);
      y += item.dh + 6;
    }
  };
  select.onchange = () => {
    editor.hidden = preview.hidden = !select.value;
    if (!select.value) {
      source = null;
      return;
    }
    hint.textContent = "调整百分比边界，只保留商品实拍区域。";
    const saved = state.photoCrops?.[role];
    const crop = saved?.field === select.value && saved.bounds.some((edge,i) => edge !== full[i]) ?
      saved.bounds : null;
    edges.forEach((input,i) => { input.value = (crop || initialCrop || full)[i]; });
    initialCrop = undefined;
    editor.open = true;
    source = new Image();
    source.onload = paint;
    source.src = select.value === state.skuField ? media("sku") : media("detail-"+select.value.match(/\d+/)[0]);
  };
  edges.forEach(input => { input.oninput = paint; });
  editor.ontoggle = paint;
  select.onchange();
  return () => {
    const values = bounds();
    return select.value && values.some((edge,i) => edge !== full[i]) ? values : null;
  };
}
function boardUI() {
  add("h2","审核套图分镜"); add("p","分镜决定每张图用哪些详情图、怎么构图，以及配什么俄语文案。可直接生成，也可先展开调整。");
  const editor=add("details",null);
  add("summary","查看或调整分镜与实拍",editor);
  editor.open=Boolean(state.revising);
  const controls={};
  for(const r of state.cards) {
    const group=add("fieldset",null,editor); add("legend",cardName(r),group);
    const copy=add("textarea",null,add("label","俄语文案",group)); copy.value=r.copyRu;
    const stylesBox=add("div",null,group);
    add("small","逐行选择排版用途；徽章只能写已核实的简短事实。",group);
    let styleInputs=[];
    const drawCopyStyles=()=>{
      const previous=styleInputs.map(input=>input.value);
      stylesBox.replaceChildren(); styleInputs=[];
      copy.value.split(/\r?\n/).forEach((line,index)=>{
        const select=selectList(`第 ${index+1} 行版式`,copyStyleOptions,stylesBox);
        const suggested=r.copyStyles?.[index] ||
          (r.role==="dimensions" && /\d+(?:[.,]\d+)?\s*[×xх]\s*\d.*(?:см|мм|м)\b/i.test(line)
            ? "dimension" : index===0 ? "headline" : "body");
        const style=previous[index] || suggested;
        select.value=copyStyleOptions.some(([value])=>value===style) ? style : "body";
        styleInputs.push(select);
      });
    };
    copy.addEventListener("input",drawCopyStyles);
    drawCopyStyles();
    const comp=add("textarea",null,add("label","构图说明",group)); comp.value=r.compositionZh;
    add("small","依据 "+r.sourceFields.join(" / "),group);
    chosenReference(state.ozonReference,r.role,group);
    if (state.compositionVersion) {
      for (const item of state.materialWarnings?.[r.role] || []) {
        add("p",item.message+(item.role ? " "+roleNames[item.role]+"。" : ""),group);
      }
      const settings=compositionControl(r,group);
      controls[r.role]=()=>({copy:copy.value,copyStyles:styleInputs.map(input=>input.value),composition:comp.value,...settings()});
      continue;
    }
    let p=null, crop=()=>null;
    if(r.role === "dimensions"){
      add("p","选择能看清完整测量部位的同款实拍，或按核准数值绘制尺寸示意图。",group);
      const opts=state.options.dimensions || [];
      p=selectList("尺寸图素材",[["","独立尺寸示意图"],...opts.map(k=>[k,k])],group);
      p.value=state.photos?.dimensions || "";
      crop=photoControl(r.role,p,group);
    }else if(photoRoles.includes(r.role)){
      const opts=state.options[r.role]; p=selectList("生图参考实拍",opts.map(k=>[k,k]),group);
      const saved = state.photos?.[r.role];
      p.value = opts.includes(saved) && r.sourceFields.includes(saved) ? saved :
        r.sourceFields.find(k=>opts.includes(k)&&k.startsWith("detailImages")) || opts[0] || "";
      if(opts.length){
        crop=photoControl(r.role,p,group);
      }else add("p","本项缺少已核实的实拍，请返回选材。",group);
    }
    controls[r.role]=()=>({copy:copy.value,copyStyles:styleInputs.map(input=>input.value),
      composition:comp.value,photo:p?.value,crop:crop()});
  }
  button("按分镜生成整套图片",()=>{
    const cards=Object.fromEntries(Object.entries(controls).map(([key,value])=>[key,value()]));
    return billed("将按分镜和所选实拍整合绘制商品图，使用生图额度。继续吗？","image",
      ()=>step("confirm_generate",{cards}));
  }); back();
}
function plannedUI() {
  add("h2","按分镜逐图生成");
  add("p",state.cards.map(cardName).join("、"));
  button("生成整套图片",()=>billed("将使用生图额度。继续吗？","image",()=>step("generate"))); back();
}
function generationUI() {
  const complete=Object.keys(state.cardDigests || {}).length;
  add("h2",state.autoRecover && state.phase === "pending"
    ? "等待 AI 返回" + (state.currentCard || "生成结果") : state.currentCard || "逐图生成");
  add("p",`已生成 ${complete} / ${state.cards.length} 张`);
  if (state.phase === "failed") {
    button("重试失败图并继续",()=>billed("将重新提交失败图位，并继续生成余下图位。继续吗？",
      "image",()=>step("retry_cards")));
  } else {
    button("继续本次生成",()=>step("recover"));
    if (state.autoRecover) poll=setTimeout(()=>run(()=>step("recover")),15000);
  }
  back();
}
function doneUI(){
  add("h2","本次商品套图");
  add("p",state.suiteCards.length+" 张图片已生成，可逐张预览或下载整套。");
  if (state.ozonReference?.productUrl) {
    const source = link("Ozon 参考 · "+state.ozonReference.name,state.ozonReference.productUrl);
    source.target="_blank"; source.rel="noopener";
  }
  const artifact = file => media(file) + "?version=" + state.suiteVersion;
  add("p","ZIP 包含成图和全过程留痕。解压后从 trace/index.json 查看本版记录。");
  const dl=link("下载整套 ZIP",artifact("suite.zip")); dl.download="商品套图.zip"; dl.className="button primary";
  button("返回调整分镜",()=>step("revise"),true);
  const grid=add("div",null); grid.className="gallery";
  for (const card of state.suiteCards) {
    const {file,role}=card;
    const box=add("article",null,grid); photo(artifact(file),cardName(card),box);
    link("下载 PNG",artifact(file),box).download=file;
    if(state.ozonReference?.selections?.[role]) {
      const compare=add("details",null,box); add("summary","对照所选参考图",compare);
      chosenReference(state.ozonReference,role,compare); add("p",state.ozonReference.rules[role],compare);
    }
  }
}
const aiActions = new Set(["recommend","analyze","references","plan","inspect_card","image_request"]);
const mixedAiActions = new Set(["collect_recommend","confirm_generate","auto_generate","generate","retry_cards"]);
function traceBadge(item, label) {
  item.append(node("span", label, "trace-badge"));
}
const tracePanel = $("trace");
let tracePoll, traceRequest = 0, traceTask, traceContents;
function stopTrace() {
  clearTimeout(tracePoll);
  ++traceRequest;
}
async function loadTrace() {
  stopTrace();
  const id = state?.id;
  if (!id || !tracePanel.open) return;
  const request = traceRequest;
  const isCurrent = () => state?.id === id && tracePanel.open && request === traceRequest;
  const list = $("trace-list");
  const status = $("trace-status");
  let refreshInterval = 1000;
  try {
    const snapshot = await api(media("trace?live=1"));
    if (!isCurrent()) return;
    if (status.textContent) status.textContent = "";
    const contents = JSON.stringify(snapshot);
    if (contents === traceContents) return;
    const expanded = new Set([...list.children].filter(section => section.open)
      .map(section => section.firstElementChild.textContent));
    list.replaceChildren();
    const {history, rows} = snapshot;
    if (history.length) {
      const actions = {import:"导入商品",collect:"选择 SKU 与实拍",collect_recommend:"采集与 AI 选图",
        recommend:"AI 选图",analyze:"分析事实",references:"选择参考",plan:"生成分镜",back:"返回调整",
        confirm:"确认分镜",confirm_generate:"确认分镜并生图",auto_generate:"自动生成",
        generate:"生成套图",recover:"继续查询",retry_cards:"重试失败图",revise:"重新调整成图",
        compose_card:"本地合成",review_card:"人工复核",publish_cards:"打包套图",inspect_card:"视觉复核",
        retry_review:"重做单图",reopen_review:"重新进入成图复核",image_request:"生图请求",image_lookup:"查询原生图请求"};
      const statuses = {started:"开始",completed:"完成",pending:"等待结果",failed:"失败",passed:"通过",issue:"有问题"};
      const details = add("details",null,list);
      add("summary","操作时间线",details);
      details.open = expanded.has("操作时间线");
      const timeline = add("ol",null,details);
      for (const event of history) {
        const item = add("li",null,timeline);
        if (event.ai ?? aiActions.has(event.action)) traceBadge(item,"AI 操作");
        if (event.ai == null && mixedAiActions.has(event.action)) traceBadge(item,"含 AI 操作");
        if (event.action === "recover") traceBadge(item,"跟进 AI 生图");
        item.append(new Date(event.at).toLocaleString()+" · "+(actions[event.action] || event.action)
          +" · "+(statuses[event.status] || event.status)+(event.card ? " · "+(roleNames[event.card] || event.card) : "")
          +(event.attempt ? " · 第 "+event.attempt+" 次" : "")
          +(event.error ? " · "+[event.error.stage,event.error.errorClass,event.error.httpStatus,event.error.requestId,event.error.code].filter(Boolean).join(" / ") : "")
          +(event.service ? " · "+[event.service.httpStatus,event.service.requestId,event.service.errorCode,event.service.errorClass].filter(Boolean).join(" / ") : "")
          +(event.serviceState ? " · "+event.serviceState : "")
          +(event.message ? " · "+event.message : ""));
      }
    }
    const groups = new Map();
    for (const row of rows) {
      if (!groups.has(row.group)) {
        const section = add("details",null,list);
        add("summary",row.group,section);
        section.open = expanded.has(row.group);
        groups.set(row.group,add("ul",null,section));
      }
      const li = add("li",null,groups.get(row.group));
      if (row.ai) traceBadge(li,"AI 操作");
      const a = link(row.title,media(row.file),li);
      a.target="_blank"; a.rel="noopener";
      if (row.format === "zip") a.download="商品套图.zip";
      add("small"," · "+new Date(row.updated*1000).toLocaleString(),li);
    }
    if (!rows.length && !history.length) add("p","当前任务尚无记录。",list);
    traceContents = contents;
  } catch (e) {
    if (!isCurrent()) return;
    const message = e instanceof WorkbenchUpdated ? e.message : e.message+" 正在重新连接。";
    if (status.textContent !== message) status.textContent = message;
    refreshInterval = e instanceof WorkbenchUpdated ? 0 : 2200;
  } finally {
    if (isCurrent() && refreshInterval) tracePoll = setTimeout(loadTrace, refreshInterval);
  }
}
tracePanel.ontoggle=loadTrace;
$("reload-trace").onclick=loadTrace;
function processingMessage(task) {
  const action = task.activeAction;
  if (task.currentCard === "定位商品尺寸线") return "AI 正在定位商品尺寸线";
  if (action === "inspect_card") return "AI 正在核对成图";
  if (action === "translate") return "AI 正在翻译分镜的构图说明";
  if (action === "recover") return "正在查询 AI 生图结果";
  if (task.phase === "pending" && task.currentCard === "打包套图") return "正在打包套图";
  if (task.phase === "pending" && task.currentCard) {
    const total = task.cards?.length;
    const next = (task.cards || []).findIndex(card => roleNames[card.role] === task.currentCard) + 1;
    const position = total && next > 0 && next <= total ? "（第 " + next + " / " + total + " 张）" : "";
    return "AI 正在生成" + task.currentCard + position;
  }
  if (action === "recommend") return "AI 正在对照规格实拍挑选详情图";
  if (action === "retry_cards" && task.currentCard) return "AI 正在重试" + task.currentCard;
  const byPhase = {
    select: "正在读取商品实拍",
    assets: "AI 正在分析实拍与商品事实",
    facts: action === "plan" ? "AI 正在生成俄语分镜" : "AI 正在选择 Ozon 参考图",
    references: "AI 正在生成俄语分镜",
    board: "正在校验分镜",
    planned: "正在准备逐图生成请求",
    pending: "正在查询生图进度",
    failed: "正在准备重试失败图位"
  };
  return byPhase[task.phase] || "正在处理当前步骤";
}

function draw(){
  tracePanel.hidden = !state;
  if (traceTask !== state?.id) {
    stopTrace();
    traceTask = state?.id;
    traceContents = undefined;
    tracePanel.open = false;
    $("trace-list").replaceChildren();
    $("trace-status").textContent = "";
  }
  clearTimeout(poll); panel.replaceChildren(); const phase=state?.phase||"import";
  $("steps").replaceChildren(...phases.map(([name,items])=>{const n=node("span",name); if(items.includes(phase))n.setAttribute("aria-current","step");return n;}));
  panel.setAttribute("aria-busy",String(!!state?.busy));
  msg(state?.message||"");
  if (state?.busy) {
    const title = processingMessage(state);
    add("h2",title);
    const progress = add("progress",null);
    progress.setAttribute("aria-label",title);
    poll=setTimeout(refresh,1000);
    return;
  }
  if(state?.skuName) add("small",state.skuName+" · SKU "+state.sku);
  ({import:importUI,select:selectUI,assets:assetsUI,facts:factsUI,references:referenceUI,board:boardUI,planned:plannedUI,
    pending:generationUI,failed:generationUI,done:doneUI})[phase]();
  if(state)button("导入另一份商品",newImport,true);
}
async function config(){
  configuration=await api("/configuration");
  const fields = $("settings-form").elements;
  for (const field of ["reasonBaseUrl","imageBaseUrl"]) {
    fields.namedItem(field).placeholder=configuration[field] || "https://…";
  }
  for (const field of ["model","imageModel"]) {
    fields.namedItem(field).placeholder=configuration[field] || "未配置";
  }
  for (const field of ["reasonKey","imageKey"]) {
    fields.namedItem(field).placeholder=configuration[field+"Configured"] ? "已配置" : "未配置";
  }
  $("connections").textContent="推理模型"+(configuration.reason?"已配置":"待配置")+" · 生图模型"+(configuration.image?"已配置":"待配置");
}
$("settings-form").onsubmit=e=>{e.preventDefault(); run(async()=>{
  await api("/configuration",Object.fromEntries(new FormData(e.target))); e.target.reset(); await config(); msg("本次工作台设置已应用。");
});};
(async()=>{
  try{[sampleProducts] = await Promise.all([api("/sample-products"),config()]); const id=location.hash.slice(1);
    if(/^[0-9a-f]{32}$/.test(id)){adopt(await api("/flow/"+id+"/state"));return;}
    draw();
  }catch(e){draw();msg(e.message);}
})();
