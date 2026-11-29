# TECH-001 采集层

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

- [首测商品事实表](evidence/1018002071801/6194052738830/facts.json)
- [Ozon 逐图分析与访问记录](evidence/ozon-reference-review.md)

推理与生图的授权地址、模型 ID 和凭证可按 [配置模板](.env.example) 在本地 `.env` 或进程环境配置。真实首测需要原始 1688 导出文件。先用 `scripts/collect.py` 将原始文件按 `--offer 1018002071801 --all-skus` 归档，再为本轮测试指定一个新的输出目录。

```sh
hero_out=outputs/1018002071801/6194052738830/hero/run-01
.venv/bin/python -m scripts.hero verify --out "$hero_out"
.venv/bin/python -m scripts.hero preview-local --out "$hero_out"
```

参考图生成使用 `.venv/bin/python -m scripts.hero generate --out "$hero_out" --image-model MODEL --image-mode MODE`。选择 Nerv 授权的模型 ID，以及服务方确认的请求模式。同一任务复跑时沿用原输出目录，已确认的后台任务会按任务 ID 继续查询。

本次 Nerv 的文字与读图已通过。参考图接口的返回状态、请求编号和本地预览结果见 [任务记录](任务记录.md) 和 [第二批验收记录](outputs/1018002071801/6194052738830/hero/qa.md)。

## 第三批俄语套图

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
