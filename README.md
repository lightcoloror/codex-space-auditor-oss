# codex-space-auditor

一份归档会话和一份当前会话引用了同一张图片，重复的编码文本占了多少字节？这个只读工具按目录统计文件大小，还能按需数出重复的内嵌图片。它只输出汇总数字。

## 先试随仓样例

在仓库根目录使用 Python 3.10 或更新版本，无需安装依赖。

~~~sh
python -B -m codex_space_auditor examples
python -B -m codex_space_auditor examples --images
python -B -m unittest discover -s tests -v
~~~

样例目录里有[当前会话](examples/sessions/alpha.jsonl)、[归档会话](examples/archived_sessions/beta.jsonl)和一个文本附件，内容均为虚构。默认只查文件元数据。第二条命令会在 3 条记录中数到 3 次图片引用，编码文本合计 12 字节，跨文件重复 4 字节。示例用单字节占位内容演示编码比较，无需图片解码器。

## 怎么读结果

- 必须显式指定一个静止的普通目录。只遍历其中的 `sessions`、`archived_sessions`、`attachments`。没有默认用户目录、宿主连接、清理计划或写入命令。
- `logical_bytes` 按目录项累加长度。`unique_file_bytes` 按设备和文件编号合并硬链接，同一文件计一次。文件编号不可用时返回 `null`。这两个值都无法推算释放空间。
- `--images` 只处理会话目录中单链接的 UTF-8 `.jsonl`。在对象和数组里查找内嵌图片，按第一个逗号后的文本去重。输出没有文件名、内容、会话编号和摘要。其他格式仅统计长度。
- 默认最多访问 10,000 个目录项、256 MiB 逻辑数据和 50,000 条非空记录。用 `--max-entries`、`--max-bytes`、`--max-records` 调整。单行上限 1 MiB，包含换行。
- 退出 0 表示检查完成。退出 1 表示跳过链接、特殊文件或异常记录，查看 `skipped`。超过限额、目录无效或读取失败时退出 2，不返回部分总数。

测试只操作临时样本，包含跨目录限额、硬链接、重解析点和损坏记录。请使用静态副本，扫描期间不要移动或替换文件。

## 许可

[MIT](LICENSE) 候选文本覆盖本目录的代码和合成样例，发布前需由权利人确认。
