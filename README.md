# TECH-001 · 1688 商品理解与 Ozon 俄语电商套图 Agent

从 1688 插件导出的商品 JSON 开始，工作台按选定 SKU 分析文字与实拍，提炼有来源的卖点，再生成六张面向 Ozon 的俄语商品图。[题目对标与逐图核验](docs/题目对标.md) · [运行指南](docs/运行指南.md) · [实操原题](https://github.com/ndjefn/-/blob/main/tests/TECH-001/README.md)

## 两款商品的俄语套图

| 牛油果厨房洗碗巾 · 25 × 25 cm | 枪灰折叠沥水架 · 12 管，约 37 × 24 cm |
| --- | --- |
| ![洗碗巾六图总览](outputs/1018002071801/6194052738830/six-card-overview.png) | ![沥水架六图总览](outputs/940904738256/5840649585397/overview.png) |
| [全貌](outputs/1018002071801/6194052738830/six-cards/01-product.png) · [细节](outputs/1018002071801/6194052738830/six-cards/02-detail.png) · [卖点](outputs/1018002071801/6194052738830/six-cards/03-selling-point.png) · [功能](outputs/1018002071801/6194052738830/six-cards/04-function.png) · [尺寸](outputs/1018002071801/6194052738830/six-cards/05-dimensions.png) · [场景](outputs/1018002071801/6194052738830/six-cards/06-scene.png) | [全貌](outputs/940904738256/5840649585397/01-product.png) · [细节](outputs/940904738256/5840649585397/02-detail.png) · [卖点](outputs/940904738256/5840649585397/03-selling-point.png) · [功能](outputs/940904738256/5840649585397/04-function.png) · [尺寸](outputs/940904738256/5840649585397/05-dimensions.png) · [场景](outputs/940904738256/5840649585397/06-scene.png) |

洗碗巾 SKU `6194052738830` 的规格名与供应商参数图均标明 25 × 25 cm。可对照尺寸图的两条标线核查。多片叠放用于展示花色，包装件数待核实。[1688 商品](https://detail.1688.com/offer/1018002071801.html) · [商品事实表](evidence/1018002071801/6194052738830/facts.json) · [逐图清单](outputs/1018002071801/6194052738830/six-cards/suite-manifest.json)

沥水架 SKU `5840649585397` 保留了从实拍到最终 PNG 的完整记录。规格名和 SKU 参数图支持 12 管及约 37 × 24 cm 的尺寸。[1688 商品](https://detail.1688.com/offer/940904738256.html) · [原始采集](samples/1688/940904738256/) · [俄语分镜](outputs/940904738256/5840649585397/storyboard.json) · [生成记录](outputs/940904738256/5840649585397/generation.json) · [逐图核验](docs/题目对标.md#滤水架六图核验)

## 面试演示

首页洗碗巾尺寸图沿展开布巾的两条边标出 25 см，可对照[洗碗巾事实表](evidence/1018002071801/6194052738830/facts.json)。讲解滤水架的完整生成过程时，可从[商品候选事实](outputs/940904738256/5840649585397/candidates.json)中的 `product_dimensions` 找到规格名和 SKU 图片，再对照[成图上的两条尺寸线](outputs/940904738256/5840649585397/05-dimensions.png)。下载仓库后，浏览器打开[静态演示页](demo/index.html)可离线查看洗碗巾四图及其原始证据。

### 启动工作台

1. 安装 Python 3.12，在 GitHub 点击 **Code → Download ZIP** 并解压，或克隆仓库。
2. 双击项目根目录的「打开生图工作台」。macOS 选 `.command`，Windows 选 `.bat`。首次启动会创建虚拟环境并联网安装 Pillow，随后自动打开浏览器。使用期间保持启动窗口打开。

要运行 AI 选图、分镜和生图，在「模型连接设置」分别填写推理和生图的接口地址、模型名和密钥，点击「应用设置」。页面设置对本次启动生效。长期使用可填写项目根目录的 `.env`。在线调用使用模型额度。[配置示例](.env.example) · [用户操作流程图](docs/运行指南.md#用户操作流程图)

### 用户操作流程

1. **导入商品。** 点击「用滤水架示例开始」或「用洗碗巾示例开始」。使用自己的商品时，先用题包采集插件从 1688 详情页导出 JSON，再点击「选择商品 JSON」导入。
2. **选规格和实拍。** 选中要展示的规格（SKU），点击「手动选择实拍」，或点击「确认 SKU 并让 AI 选图」查看推荐理由并调整勾选。使用内置示例手动选图无需密钥。
3. **选择生成方式。** 想直接看结果，点击「按默认规则自动生成」，确认后等待六图完成。想控制文案和画面，点击「分步分析与调整」，对照实拍勾选可核实的商品事实，确认 Ozon 参考图与设计规则，再点击「保存规则并生成俄语分镜」。逐张检查文案、尺寸和构图后，点击「按分镜生成整套图片」。
4. **核验并下载。** 在结果页对照实拍检查商品外观、俄语和尺寸标注。点击「下载 PNG」保存单张，或点击「下载整套 ZIP」获取六图、总览和清单。

任务页面顶部可展开「流程记录」，查看操作时间线和已保存的实拍、审核、分镜、各图位的请求与结果。对成图不满意时，点击「返回调整分镜」，修改后点击「按分镜生成整套图片」。重新生成会使用整套生图额度，之前的分镜、总览和 ZIP 可在「流程记录」的成图版本中查看。

接口处于等待状态时，回到原任务点击「继续本次生成」。某个图位生成失败时，点击「重试失败图并继续」处理该图和后续图位。

## 目录结构

```text
TECH-001/
├── README.md                  项目首页、成图与启动说明
├── 打开生图工作台.command       macOS 启动入口
├── 打开生图工作台.bat           Windows 启动入口
├── .env.example               推理与生图接口配置模板
├── requirements-collection.txt Python 依赖
├── scripts/                   Python 后端
│   ├── studio.py              启动工作台并处理浏览器请求
│   ├── studio_flow.py         串联系统各步并保存任务进度
│   ├── collect.py             解析 1688 导出并归档实拍
│   ├── product_analysis.py    提炼商品事实、生成并校验分镜
│   └── card_generation.py     准备逐图请求、核对成图与导出记录
├── demo/                      工作台前端与离线演示页
├── samples/1688/              两款商品的原始导出、图片与素材清单
├── evidence/                  SKU 事实表、Ozon 参考图与分析记录
├── outputs/                   按商品 ID、SKU ID 归档成图和生成记录
├── data/inbox/                本地采集输入目录
├── docs/                      运行指南、题目对标与逐图核验
└── tests/                     采集、分镜、任务恢复与导出测试
```

两款商品的正式成图、生成记录和早期试验分别列在[成图目录](outputs/README.md)。

## 关键代码

| 环节 | 实现 | 沥水架样例 |
| --- | --- | --- |
| 选定 SKU 与实拍 | `source_packet` 把选定规格的字段与实拍整理为模型输入，`recommend_details` 按编号推荐详情图。[整理输入](scripts/product_analysis.py#L28) · [推荐实拍](scripts/product_analysis.py#L89) | [输入字段](outputs/940904738256/5840649585397/input.json) · [规格实拍](samples/1688/940904738256/images/6a110f9cc5e5bcfff091f248362786de2febc947da0c69a5d353bb8f6b335fcf.jpeg) |
| 从商品事实到俄语分镜 | `candidates` 为候选事实记录来源，`storyboard` 根据采用的事实生成各图位文案。`check_size_copy` 统一换算尺寸并核对俄语单位，能在生图前拦住把 37 × 24 см 写成 99 × 99 см 的分镜。[提炼事实](scripts/product_analysis.py#L125) · [生成分镜](scripts/product_analysis.py#L270) · [尺寸校验](scripts/product_analysis.py#L216) | [核准项](outputs/940904738256/5840649585397/review.json) · [六图分镜](outputs/940904738256/5840649585397/storyboard.json) |
| 按图位生成并恢复任务 | `prepare` 核对 SKU、分镜和参考图哈希，为每张图组装英文构图说明、参考图与俄语文案。`generate` 保存逐图进度，恢复时跳过已完成图位。[组装请求](scripts/card_generation.py#L43) · [生成与恢复](scripts/studio_flow.py#L277) | [六次实际请求与结果](outputs/940904738256/5840649585397/generation.json) |
| 核验与导出 | `frames` 检查返回结果是否对应本图位的请求，并核对图片哈希，再统一为 1080 × 1440。`ensure_suite` 汇总成图、总览和清单，生成 ZIP。[逐图校验](scripts/card_generation.py#L101) · [打包导出](scripts/studio_flow.py#L340) | [逐图清单](outputs/940904738256/5840649585397/suite-manifest.json) · [尺寸图原图](outputs/940904738256/5840649585397/05-dimensions.png) |

## 设计取舍与局限

首屏用全貌图交代品类和规格，其余五图各回答一个购买问题。滤水架尺寸可从两个来源核对，承重、耐热和包装件数缺少同款依据。卖点图写明可折叠，但画面只展示了平铺状态。已保存的在线六图早于英文构图规则，原请求保留在样例中；当前英文请求路径已做离线测试。[逐图核验和参考对比](docs/题目对标.md#滤水架六图核验)

项目以原题为准。素材替代要记录理由，交付项要能追溯到程序、实际输入和输出。输入范围有歧义时以招聘方确认为准，未验证的项目在对标记录中明确列出。[题包资料状态](https://github.com/ndjefn/-/blob/main/tests/TECH-001/materials/README.md)
