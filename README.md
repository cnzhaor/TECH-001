# TECH-001 · 从 1688 单 SKU 到 Ozon 俄语商品套图

本次选用 1688 牛油果款厨房洗碗巾（SKU `6194052738830`）。四张俄语图分别展示商品全貌、布边与绒面、25 × 25 cm 本体尺寸和擦杯场景。[四图总览](outputs/1018002071801/6194052738830/suite-final/overview.png) · [逐图质检与局限](outputs/1018002071801/6194052738830/suite-final/qa.md)

正式套图的复现基线为 [`b3179e5`](https://github.com/cnzhaor/TECH-001/tree/b3179e5610836118ee8e03f1d057dac378ef6277)。断网回放使用归档模型响应和正式首图底图，重建的 4 个分析文件、4 张成图、总览和素材清单均与基线逐字节一致。[复现报告](evidence/1018002071801/6194052738830/final-replay.json)

## 面试演示

首次查看成果或操作演示，请参阅[用户使用手册](用户使用手册.md)。Windows 的双击入口为 `open-demo.bat`。

在 macOS 双击项目根目录的 `打开演示.command`。浏览器打开后，先看四张正式成图，再点开尺寸图查看 1688 参数证据，最后到「离线复现」点击「运行复现并校验」。页面内有三步讲解提示和对应代码入口。

在终端也可启动。首次配置依赖请使用下方的 Python 3.12 环境安装命令。

```sh
.venv/bin/python -m scripts.demo --open
```

直接打开 [演示页面](demo/index.html) 即可浏览四图和证据。运行页面内的复现按钮需通过上面的本地启动入口，并使用与正式样例匹配的字体。复现使用已归档的模型响应和首图底图，无需 API Key。演示使用首测 SKU `6194052738830`，正式渲染仍依赖该样例的取材规则。

## 从干净检出复现正式套图

样例包包含原始 1688 导出、32 个图片来源对应的 25 个去重图片文件、两次推理响应、审核记录和已生成的首图底图。运行以下命令会在空临时目录重建归档、商品分析、分镜和正式四图，并与交付的文件逐一核对 SHA-256。依赖安装完成后可断网执行，全程无需 API Key。[样例输入](samples/1688/) · [实测报告](evidence/1018002071801/6194052738830/final-replay.json)

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-collection.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m scripts.final_replay
```

逐字节复现环境为 macOS arm64、Python 3.12.14、Pillow 13.0.0 和清单所列版本的 Arial Bold。系统字体路径可通过 `--font "/path/to/Arial Bold.ttf"` 指定。回放结束后临时目录自动清理，正式产物可在 [suite-final](outputs/1018002071801/6194052738830/suite-final/) 查看。

| 环节 | 程序与人工节点 | 可核对的输出 |
| --- | --- | --- |
| 采集 | 浏览器插件导出商品，Python 按 SKU、来源字段和内容哈希归档 | [导出与素材清单](samples/1688/) |
| 多模态分析 | 选定规格实拍和五张详情图，推理程序结合字段提出候选，再复核出处、缺失与冲突 | [候选与审核](outputs/1018002071801/6194052738830/analysis/) |
| 俄语分镜 | 推理模型从已核实事实生成四图文案，复核记录保留构图和取材修改 | [分镜](outputs/1018002071801/6194052738830/analysis/storyboard.json) |
| 参考图生成 | `scripts.reference_hero` 单次提交实拍 URL，使用已验证的 Flare 1K 配置，逐图对照实拍 | [底图与生成记录](outputs/1018002071801/6194052738830/reference-generation/) |
| 正式成图 | `scripts.final_suite` 排版首图、局部实拍、本体尺寸、擦杯场景 | [俄语、事实与视觉检查](outputs/1018002071801/6194052738830/suite-final/qa.md) |

在线重新推理或生图可能产生费用和不同结果。样例回放读取已存模型响应与正式底图。已有采集归档时，可单独运行 `python -m scripts.final_suite --out /path/to/output` 导出整套图。

## 自行采集

输入为题包插件导出的 1688 单商品 JSON 或批量 JSON 数组。把文件放进 `data/inbox/`，也可直接传已有文件的路径。

在项目根目录使用 Python 3.12 创建环境并安装图片校验依赖。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-collection.txt
.venv/bin/python scripts/collect.py data/inbox/product.json --list
```

将下面的商品 ID 和 SKU 替换为列表中显示的值。只有一个商品或一个 SKU 时可省略对应选项。没有规格行的商品使用 unlisted 标记。

```sh
.venv/bin/python scripts/collect.py data/inbox/product.json --offer 123 --sku 456
```

要一次归档商品的全部规格和共享素材，可用 `--all-skus` 替代 `--sku 456`。清单的 `skuKeys` 保留每张规格图关联的全部 SKU，内容相同的图片共用一份本地文件。

默认下载该 SKU 的规格图及商品的共享主图、详情图。增加 `--index-only` 可离线建索引。相同 URL 保留所有来源字段，只下载一次。运行结束会打印素材清单的绝对路径与成功数。图片解码失败或素材为空时，程序以非零状态退出。重复执行同一命令会复用哈希校验通过的文件，继续处理缺失或损坏的图片。

输出在 `data/collected/`。原始文件按字节归档，`product.json` 保存商品、选定规格、包装参数和原始文件索引，`manifest.json` 记录素材来源、适用范围、下载状态、尺寸、哈希和本地路径。共享图片需要在下游确认是否适配所选 SKU。清单中的 width 和 height 单位为像素。

离线验证命令为 `.venv/bin/python -m unittest discover -s tests -v`。

## 首测 SKU 与 Nerv 接入

首测商品是 1688 的牛油果 25×25 cm 厨房抹布，SKU 为 `6194052738830`。事实表中的商品来源为采集归档。图文设计参考记录了题包套图的查看进度和同品类替代案例。

选择这款商品，是因为 SKU 名称与详情图可交叉核对抹布本体的长宽，同款实拍还能辨认印花、布边、绒面和擦杯用途。这些证据分别支撑首图、尺寸、细节和场景四张图。材质成分、包装件数和性能宣称的证据不足，因此省略独立性能卖点图，餐具用途由实拍场景图呈现。[1688 商品页](https://detail.1688.com/offer/1018002071801.html)

- [首测商品事实表](evidence/1018002071801/6194052738830/facts.json)
- [Ozon 逐图分析与访问记录](evidence/ozon-reference-review.md)

推理与生图的授权地址、模型 ID 和凭证可按 [配置模板](.env.example) 在本地 `.env` 或进程环境配置。真实首测需要原始 1688 导出文件。先用 `scripts/collect.py` 将原始文件按 `--offer 1018002071801 --all-skus` 归档，再为本轮测试指定一个新的输出目录。

```sh
hero_out=outputs/1018002071801/6194052738830/hero/run-01
.venv/bin/python -m scripts.hero verify --out "$hero_out"
.venv/bin/python -m scripts.hero preview-local --out "$hero_out"
```

早期排障脚本使用 `.venv/bin/python -m scripts.hero generate --out "$hero_out" --image-model MODEL --image-mode MODE`。选择 Nerv 授权的模型 ID，以及服务方确认的请求模式。同一任务复跑时沿用原输出目录，已确认的后台任务会按任务 ID 继续查询。

本次 Nerv 的文字与读图已通过。参考图接口的返回状态、请求编号和本地预览结果见 [任务记录](任务记录.md) 和 [第二批验收记录](outputs/1018002071801/6194052738830/hero/qa.md)。

## 历史离线预览

完成上述全规格采集归档后，可离线复现同一 SKU 的首图预览、细节图、尺寸图和餐具场景图。

```sh
.venv/bin/python -m scripts.suite
```

如需指定西里尔字体可使用 `--font`。输出包含四张 1080 × 1440 PNG、并排预览和素材清单。[并排预览](outputs/1018002071801/6194052738830/suite/overview.png) · [第三批质检](outputs/1018002071801/6194052738830/suite/qa.md)

## 离线验收与交付预览

从项目根目录运行以下命令。准备同版原始导出，以及全规格归档的 `manifest.json` 和同目录的 `images/`。原始 JSON 中的图片是 URL，离线回放从归档读取图片字节。首次按前文准备 Python 3.12 和固定版本 Pillow。逐字节比对使用套图清单记录的字体版本，可用 `--font` 指定同版字体文件。

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m scripts.offline_replay /path/to/export.json \
  --archive-manifest /path/to/all-skus/manifest.json --report /tmp/tech001-replay.json
```

回放在空临时目录重建全规格及选定 SKU 归档、首图预览和套图，核对冷暖读取次数和版本库中的图片、分镜及清单。预览阶段的剩余验收条件见[任务记录](任务记录.md)。

## 新版批次 1、2 的运行入口

**红杯验证**　从仓库根目录运行 `python -m scripts.image_smoke` 查询历史请求。`python -m scripts.image_smoke --verified-new-smoke` 使用独立的 Flare 1K 测试目录。已有本地状态时复用原操作，已有成品时校验 SHA-256。首次新单由操作者确认图片 Key 分组和旧单账务。本次实测成品为 1254 × 1254 PNG。[实测记录](outputs/image-api/flare-1k/result.json)

**商品分析**　以下命令使用已归档的同版 1688 原始 JSON、选定 SKU 的实拍和五张详情图。详情图索引由操作者选定。全新输出目录会向配置的推理服务发送商品字段与拼图。已保存的同输入模型响应可供离线回放。

```sh
digest=0a982a4f5fcda3ea3ea3c9bdaf86df1fd5b538f8d90df63ebe0610f3799646c0
analysis_out=outputs/1018002071801/6194052738830/analysis
python -m scripts.product_analysis candidates --raw "data/collected/raw/$digest.json" \
  --manifest "data/collected/1018002071801/$digest/all-skus/manifest.json" \
  --sku 6194052738830 --details 20 18 11 14 15 --out "$analysis_out"
python -m scripts.product_analysis storyboard --out "$analysis_out" --review "$analysis_out/review.json"
```

两条命令之间有复核步骤。新运行先对照 `source-sheet.jpg`、字段原文和候选的来源，按本例的 `review.json` 格式填写候选文件的 SHA-256 与批准的键。程序只允许已核准的候选进入分镜。已有样例保留了这一步的记录。模型草案保存在 `planner-run.json`，构图或文案的复核修改保存在 `storyboard-review.json`，再次运行第二条命令即可生成修订版。正式制图读取该分镜中的角色、俄语文案和素材字段。[本例分镜](outputs/1018002071801/6194052738830/analysis/storyboard.json)
