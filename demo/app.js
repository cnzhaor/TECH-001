const skuPath = "../outputs/1018002071801/6194052738830";
const sources = {
  hero: {
    title: "主图",
    facts: "F01 品类 · F02 外观",
    description: "商品名称来自 1688 原文，花色从 SKU 实拍核对。正式底图以实拍为参考生成，印花间距有局部差异。",
    source: "查看 SKU 规格实拍",
    href: "../samples/1688/images/0ed6d77a51da9abfe9672931206859903c95ce702342f00ac7db47dbaf9d76ae.jpeg",
  },
  detail: {
    title: "细节图",
    facts: "F04 布边与绒面",
    description: "从同款详情图 18 的上下区域各裁一处，展示布边与绒面。未确认纤维成分，因此文案只描述可见质感。",
    source: "查看含详情图 18 的实拍拼图",
    href: `${skuPath}/analysis/source-sheet.jpg`,
  },
  measure: {
    title: "尺寸图",
    facts: "F03 商品本体长宽",
    description: "SKU 名称与详情图 20 的参数表均为 25 × 25 cm。程序从事实表读取尺寸和单位，绘制俄语标线。",
    source: "查看 1688 参数图",
    href: "../samples/1688/images/56e37e5470bc34e91a4ad5b9c4fab773de5bcf15cd4be272919330d787d2e684.jpeg",
  },
  scene: {
    title: "场景图",
    facts: "F05 擦拭玻璃杯",
    description: "从详情图 11 裁出杯子、手和同款布料的接触区域，以实拍展示用途。",
    source: "查看含详情图 11 的实拍拼图",
    href: `${skuPath}/analysis/source-sheet.jpg`,
  },
};

const dialog = document.querySelector("#card-dialog");
for (const link of document.querySelectorAll("[data-card]")) {
  link.addEventListener("click", (event) => {
    if (!dialog.showModal || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const card = sources[link.dataset.card];
    const fullImage = document.querySelector("#dialog-image");
    fullImage.src = link.href;
    fullImage.alt = link.querySelector("img").alt;
    document.querySelector("#dialog-title").textContent = card.title;
    document.querySelector("#dialog-fact").textContent = card.facts;
    document.querySelector("#dialog-description").textContent = card.description;
    const source = document.querySelector("#dialog-source");
    source.href = card.href;
    source.textContent = `${card.source} ↗`;
    document.querySelector("#dialog-full").href = link.href;
    dialog.showModal();
  });
}

const replayButton = document.querySelector("#replay-button");
const replayStatus = document.querySelector("#replay-status");
const replayDetails = document.querySelector("#replay-details");
const verifiedFiles = document.querySelector("#verified-files");

if (location.protocol === "file:") {
  replayStatus.textContent = "运行复现请按用户手册配置 Python 环境，再双击项目目录的 open-demo.bat（Windows）或 打开演示.command（Mac）。";
} else {
  replayButton.disabled = false;
  replayButton.addEventListener("click", async () => {
    replayButton.disabled = true;
    replayDetails.hidden = true;
    replayDetails.open = false;
    verifiedFiles.replaceChildren();
    replayStatus.dataset.state = "running";
    replayStatus.textContent = "正在重建套图并核对 SHA-256…";
    try {
      const response = await fetch("/api/replay", { method: "POST", headers: { "X-TECH001-Demo": "replay" } });
      const data = await response.json();
      if (!response.ok || !data.ok) {
        replayStatus.dataset.state = "error";
        replayStatus.textContent = data.message || "复现运行失败。";
        return;
      }
      const files = Object.keys(data.report.verifiedFiles);
      replayStatus.dataset.state = "success";
      replayStatus.textContent = `复现通过 · ${files.length} 个文件的 SHA-256 全部匹配。`;
      for (const name of files) {
        const row = document.createElement("li");
        row.textContent = name;
        verifiedFiles.append(row);
      }
      replayDetails.hidden = false;
    } catch {
      replayStatus.dataset.state = "error";
      replayStatus.textContent = "联系不到本地演示服务。请重新运行项目目录中的启动文件。";
    } finally {
      replayButton.disabled = false;
    }
  });
}
