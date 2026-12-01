# TECH-001 · 1688 商品理解与 Ozon 俄语电商套图 Agent

从 1688 插件导出的商品 JSON 开始，工作台按选定 SKU 分析文字与实拍，提炼有来源的卖点，再生成六张面向 Ozon 的俄语商品图。[运行指南](docs/运行指南.md) · [交付里程碑](docs/交付里程碑.md) · [实操原题](https://github.com/ndjefn/-/blob/main/tests/TECH-001/README.md)

## 历史样例 · 枪灰折叠沥水架

![沥水架六图总览，依次展示全貌、细节、卖点、功能、尺寸与使用场景](https://raw.githubusercontent.com/cnzhaor/TECH-001/035a7e88bc0f57e9f5b9be3bef15e1a282f79261/outputs/940904738256/5840649585397/overview.png)

图为早期版本的流程样例，选用 1688 商品的枪灰色 12 管规格（SKU `5840649585397`）。规格名与 SKU 参数图都标明本体约为 37 × 24 cm，俄语尺寸图沿架体两边标注这两个数值。[1688 商品](https://detail.1688.com/offer/940904738256.html)

## 启动工作台

1. 准备 Python（Windows 启动器自动选择已安装的 Python 3.11 或更高的 3.x 版本，macOS 使用 3.12）。在 GitHub 点击 **Code → Download ZIP** 并解压，或克隆仓库。
2. 双击项目根目录的「打开生图工作台」。macOS 选 `.command`，Windows 选 `.bat`。首次启动会创建虚拟环境并联网安装 Pillow，随后自动打开浏览器。使用期间保持启动窗口打开。

要运行 AI 选图、分镜和生图，在「模型连接设置」分别填写推理和生图的接口地址、模型名和密钥，点击「应用设置」。页面设置对本次启动生效。长期使用可填写项目根目录的 `.env`。在线调用使用模型额度。[配置示例](.env.example) · [用户操作流程图](docs/运行指南.md#用户操作流程图)

## 用户操作流程

1. **导入商品。** 用采集插件从 1688 详情页导出 JSON，然后点击「选择商品 JSON」。
2. **选规格和实拍。** 选中要展示的 SKU，手动选图或让 AI 推荐详情图。
3. **拟定分镜并绘制。** 生图模型根据已核准事实与各图位选用的 1688 详情图绘制商品、动作和环境。Ozon 参考只提供分区与留白等版式指令。尺寸图也由生图模型绘制商品，工作台定位商品轮廓，沿对应边绘制尺寸线和已核准的俄语数值。
4. **下载成图。** 生成完成即可下载单图或整套 ZIP。流程记录和 ZIP 中的 `trace/index.json` 可查看分镜、逐图输入和生成结果。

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
| 选定 SKU 与实拍 | `source_packet` 把选定规格的字段与实拍整理为模型输入，`recommend_details` 按编号推荐详情图。[整理输入](scripts/product_analysis.py#L28) · [推荐实拍](scripts/product_analysis.py#L89) |
| 从商品事实到俄语分镜 | `candidates` 为候选事实记录来源，`storyboard` 根据采用的事实生成各图位文案。`check_size_copy` 统一换算尺寸并核对俄语单位，`validate_copy_styles` 保证版式类型逐行匹配文案。[提炼事实](scripts/product_analysis.py#L136) · [生成分镜](scripts/product_analysis.py#L381) · [尺寸校验](scripts/product_analysis.py#L292) · [版式校验](scripts/product_analysis.py#L257) |
| 按图位生成并恢复任务 | `prepare` 核对 SKU、分镜和参考图哈希，为每张图组装英文构图说明与参考图。工作台在返回画面上排版俄语文案。`generate` 保存逐图进度，恢复时跳过已完成图位。[组装请求](scripts/card_generation.py#L265) · [生成与恢复](scripts/studio_flow.py#L440) |
| 核验、排字与导出 | `frames` 检查返回结果和图片哈希，按标题、正文、卖点徽章或尺寸标注等逐行样式使用系统字体排字，再统一为 1080 × 1440。`ensure_suite` 汇总成图、总览和清单，生成 ZIP。[版式计算](scripts/card_generation.py#L56) · [逐图校验与排字](scripts/card_generation.py#L416) · [打包导出](scripts/studio_flow.py#L659) |

## 验收状态

已完成沥水架和牛油果抹布的在线六图导出。成图覆盖全貌、细节、卖点、功能、尺寸和场景，逐图记录可由导出 ZIP 的 `trace/index.json` 查阅。流程验收及上架前需要处理的商品一致性问题见里程碑记录。[交付里程碑](docs/交付里程碑.md)
