# 琴谱工房 · PianoWorkbench

面向音乐爱好者、自学者与音乐内容创作者的 Windows 钢琴工作台。导入 MP3、MIDI 或 PDF 后，可以按素材选择扒谱、改编、难度评估和练习。同步试听支持谱面高亮和钢琴瀑布流。

## 下载

在 [v1.7.1 Release](https://github.com/Lhatage/PianoWorkbench/releases/tag/v1.7.1) 中选择需要的文件。

| 文件 | 用途 |
| --- | --- |
| `PianoWorkbench-1.7.1-x64.msi` | 安装 Windows x64 桌面版 |
| `PianoWorkbench-1.7.1-full-source.zip` | 完整工程，含模型、内置谱例、音色与识谱组件 |
| `PianoWorkbench-CloudBase-Run.zip` | CloudBase Run 的独立 Python 网页后端 |
| `PianoWorkbench-AIWorks.zip` | 可嵌入的知乎 AI Works 产品演示 |
| `SHA256SUMS.txt` | 核对下载文件 |

## 开发

代码位于 [PianoWorkbench](PianoWorkbench/)，安装包构建入口是 `build_installer.py`。使用完整工程 ZIP 获取大模型与引擎资源。桌面版使用 Windows x64 与带 Tk 的 Python 3.12，生成 PDF 需要 LilyPond 2.26。

```powershell
cd PianoWorkbench
py -3.12 -m pip install -r requirements.txt
py -3.12 app.py
```

独立网页可用 `python -m zhihu_web --port 8765` 启动。查看布局无需凭证。实时搜索、直答和 OAuth 登录需要各自的服务端配置。详见[知乎接入与部署](PianoWorkbench/知乎接入与部署.md)和[云托管说明](cloudbase-run/部署说明.md)。

第三方组件、模型与音色的署名和许可证见完整工程中的 NOTICE、LICENSE 与 COPYING 文件。
