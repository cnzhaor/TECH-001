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
