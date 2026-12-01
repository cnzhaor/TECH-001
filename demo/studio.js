const el = (id) => document.getElementById(id);
const cards = [["01-hero.png", "主图"], ["02-detail.png", "细节图"],
  ["03-dimensions.png", "尺寸图"], ["04-dishes.png", "场景图"]];
let snapshot;
let timer;
let submitting = false;

function display(s) {
  snapshot = s;
  const waiting = s.phase === "busy";
  const resumable = ["pending", "interrupted"].includes(s.phase);
  el("online").disabled = submitting || waiting || resumable || !s.configured;
  el("sample").disabled = submitting || waiting || resumable;
  el("resume").hidden = !resumable;
  el("resume").disabled = submitting;
  el("review").hidden = s.phase !== "review";
  el("approve").disabled = submitting || !el("base").naturalWidth;
  el("result").hidden = s.phase !== "done";
  el("config").textContent = s.configured
    ? "在线生成每次调用模型生成一张底图，使用测试额度。已审核底图可直接排版。"
    : "在线生成需要在本机 .env 填写 IMAGE_BASE_URL、IMAGE_API_KEY 和 IMAGE_MODEL。现在可使用已审核底图。";
  const messages = {ready: "请选择底图来源。", busy: "正在处理。页面会自动显示本次结果。",
    review: "新底图已返回，等待你核对。", done: s.mode === "online"
      ? "已用本次确认的新底图生成四张图。" : "已用样例中审核过的底图生成四张图。"};
  el("status").textContent = s.message || messages[s.phase] || "请继续这次任务。";
  const prefix = "/results/" + s.id + "/";
  if (s.phase === "review") {
    el("base").onload = () => { el("approve").disabled = submitting; };
    el("base").onerror = () => { el("approve").disabled = true; el("status").textContent = "底图加载失败，请刷新。"; };
    if (el("base").getAttribute("src") !== prefix + "base") {
      el("approve").disabled = true;
      el("base-link").href = el("base").src = prefix + "base";
    }
  }
  if (s.phase === "done" && el("cards").dataset.job !== s.id) {
    el("cards").replaceChildren(...cards.map(([file, title]) => {
      const article = document.createElement("article");
      article.className = "card";
      const link = document.createElement("a");
      link.className = "card-image"; link.href = prefix + file; link.target = "_blank"; link.rel = "noopener";
      const img = document.createElement("img"); img.src = link.href; img.alt = title; link.append(img);
      const caption = document.createElement("div"); caption.className = "card-caption";
      const download = document.createElement("a"); download.href = link.href; download.download = file;
      download.textContent = "下载" + title; caption.append(download); article.append(link, caption);
      return article;
    }));
    el("cards").dataset.job = s.id;
  }
  clearTimeout(timer);
  if (waiting) timer = setTimeout(refresh, 1000);
}

async function refresh() {
  try {
    const response = await fetch("/state");
    if (!response.ok) throw Error();
    display(await response.json());
  } catch {
    el("status").textContent = "暂时无法连接工作台，正在重连。";
    for (const id of ["online", "sample", "approve", "resume"]) el(id).disabled = true;
    clearTimeout(timer); timer = setTimeout(refresh, 2500);
  }
}

for (const action of ["online", "sample", "approve", "resume"]) {
  el(action).onclick = async () => {
    if (submitting || !snapshot) return;
    if (action === "online" && !window.confirm("使用测试额度生成一张新的商品底图？")) return;
    submitting = true; display(snapshot);
    try {
      const response = await fetch("/action", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({action, id: snapshot.id, digest: snapshot.digest})});
      const result = await response.json();
      if (!response.ok) throw Error(result.message);
      submitting = false; display(result);
    } catch (err) {
      submitting = false; await refresh(); el("status").textContent = err.message || "操作失败，请重试。";
    }
  };
}
refresh();
