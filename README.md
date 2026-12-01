# TECH-001 · 1688 商品理解与 Ozon 俄语电商套图 Agent

从 1688 插件导出的商品 JSON 开始，工作台按选定 SKU 分析文字与实拍，提炼有来源的卖点，再生成六张面向 Ozon 的俄语商品图。[运行指南](docs/运行指南.md) · [实操原题](https://github.com/ndjefn/-/blob/main/tests/TECH-001/README.md)

## 样例 · 枪灰折叠沥水架

![沥水架六图总览，依次展示全貌、细节、卖点、功能、尺寸与使用场景](https://raw.githubusercontent.com/cnzhaor/TECH-001/035a7e88bc0f57e9f5b9be3bef15e1a282f79261/outputs/940904738256/5840649585397/overview.png)

本例选用 1688 商品的枪灰色 12 管规格（SKU `5840649585397`）。规格名与 SKU 参数图都标明本体约为 37 × 24 cm，俄语尺寸图沿架体两边标注这两个数值。[1688 商品](https://detail.1688.com/offer/940904738256.html)

## 启动工作台

1. 准备 Python（Windows 启动器自动选择已安装的 Python 3.11 或更高的 3.x 版本，macOS 使用 3.12）。在 GitHub 点击 **Code → Download ZIP** 并解压，或克隆仓库。
2. 双击项目根目录的「打开生图工作台」。macOS 选 `.command`，Windows 选 `.bat`。首次启动会创建虚拟环境并联网安装 Pillow，随后自动打开浏览器。使用期间保持启动窗口打开。

要运行 AI 选图、分镜和生图，在「模型连接设置」分别填写推理和生图的接口地址、模型名和密钥，点击「应用设置」。页面设置对本次启动生效。长期使用可填写项目根目录的 `.env`。在线调用使用模型额度。[配置示例](.env.example) · [用户操作流程图](docs/运行指南.md#用户操作流程图)

## 用户操作流程

1. **导入商品。** 点击「用滤水架示例开始」。使用自己的商品时，先用题包采集插件从 1688 详情页导出 JSON，再点击「选择商品 JSON」导入。
2. **选规格和实拍。** 选中要展示的规格（SKU），点击「手动选择实拍」，或点击「确认 SKU 并让 AI 选图」查看推荐理由并调整勾选。使用内置示例手动选图无需密钥。
3. **选择生成方式。** 想直接看结果，点击「按默认规则自动生成」，确认后等待六图完成。想控制文案和画面，点击「分步分析与调整」，对照实拍勾选可核实的商品事实，确认 Ozon 参考图与设计规则，再点击「保存规则并生成俄语分镜」。逐张检查文案、尺寸和构图后，点击「按分镜生成整套图片」。
4. **核验并下载。** 在结果页对照实拍检查商品外观、俄语和尺寸标注。点击「下载 PNG」保存单张，或点击「下载整套 ZIP」获取成图、总览、清单和全过程留痕。解压后打开 `trace/index.json`，可按阶段找到素材、审核、分镜、生成请求与结果。操作时间线在 `trace/timeline.json`。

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
│   ├── image_generation.py    提交生图请求并恢复中断任务
│   ├── studio_trace.py        索引流程记录并写入 ZIP
│   └── card_generation.py     准备逐图请求、核对成图与导出记录
├── workbench/                 工作台操作界面
├── samples/1688/              两款商品的原始导出、图片与素材清单
├── evidence/                  工作台的 Ozon 参考图库与预览
├── docs/                      启动说明与用户流程
└── tests/                     采集、分镜、任务恢复与导出测试
```

## 关键代码

| 环节 | 实现 |
| --- | --- |
| 选定 SKU 与实拍 | `source_packet` 把选定规格的字段与实拍整理为模型输入，`recommend_details` 按编号推荐详情图。[整理输入](scripts/product_analysis.py#L27) · [推荐实拍](scripts/product_analysis.py#L88) |
| 从商品事实到俄语分镜 | `candidates` 为候选事实记录来源，`storyboard` 根据采用的事实生成各图位文案。`check_size_copy` 统一换算尺寸并核对俄语单位，能在生图前拦住把 37 × 24 см 写成 99 × 99 см 的分镜。[提炼事实](scripts/product_analysis.py#L124) · [生成分镜](scripts/product_analysis.py#L271) · [尺寸校验](scripts/product_analysis.py#L217) |
| 按图位生成并恢复任务 | `prepare` 核对 SKU、分镜和参考图哈希，为每张图组装英文构图说明、参考图与俄语文案。`generate` 保存逐图进度，恢复时跳过已完成图位。[组装请求](scripts/card_generation.py#L57) · [生成与恢复](scripts/studio_flow.py#L269) |
| 核验与导出 | `frames` 检查返回结果是否对应本图位的请求，并核对图片哈希，再统一为 1080 × 1440。`ensure_suite` 汇总成图、总览和清单，生成 ZIP。[逐图校验](scripts/card_generation.py#L115) · [打包导出](scripts/studio_flow.py#L344) |
