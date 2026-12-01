"use strict";

const layoutNames = {top:"顶部标题",side:"左文右图",callout:"特写引线",action:"动作近景",
  environment:"环境展示",measurement:"尺寸标注"};

function compositionControl(row, group) {
  const defaults=state.compositionDefaults?.[row.role];
  const photoFields=add("div",null,group);
  const options=state.compositionPhotos.filter(field=>field!==state.skuField).map(field=>[field,field]);
  const primary=selectList("优先使用的详情图",[["","按分镜选取"],...options],photoFields);
  primary.value=defaults?.photo === state.skuField ? "" : defaults?.photo || "";
  const crop=photoControl(row.role,primary,photoFields,primary.value ? defaults?.crop : undefined);
  const check=add("input",null,add("label"," 已核对所用详情图与当前 SKU 一致",photoFields));
  check.type="checkbox";
  check.checked=Boolean(defaults?.sameSku);
  const suggested=state.photos?.[row.role];
  if (defaults && suggested && suggested!==state.skuField && suggested!==primary.value) {
    add("small","建议详情图 "+suggested+"。切换后请核对该图是否对应当前 SKU。",photoFields);
  }
  const fact=selectList("本图展示的已核准事实",row.factKeys.map(key=>[key,topics[key] || key]),group);
  fact.value=row.displayFact || row.factKeys[0];
  let presentation, context;
  if (["function","scene"].includes(row.role)) {
    const modes=row.role==="function" ? [["usage","用途说明"],["action","实拍动作"]]
      : [["static","静态展示"],["environment","使用环境"]];
    presentation=selectList("展示方式",modes,group);
    presentation.value=(defaults ? defaults.presentation : row.presentation) || modes[0][0];
    const contextLabel=add("label"," 已核对裁切内可见相应动作或环境",group);
    context=add("input",null,contextLabel);
    context.type="checkbox";
    context.checked=Boolean(defaults?.contextConfirmed);
    const updateContext=()=>{
      contextLabel.hidden=presentation.value==="usage" || presentation.value==="static";
    };
    presentation.onchange=updateContext;
    updateContext();
  }
  primary.addEventListener("change",()=>{
    check.checked=false;
    if (context) context.checked=false;
  });
  if (row.role==="dimensions" && !row.purpose) {
    add("small","模型按实拍绘制商品，工作台在同一张图上标注已核准的尺寸。",group);
  }
  return () => ({
    photo:primary.value,crop:crop() || [0,0,100,100],sameSku:check.checked,
    displayFact:fact.value,presentation:presentation?.value,contextConfirmed:context?.checked
  });
}
