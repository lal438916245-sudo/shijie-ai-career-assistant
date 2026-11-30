# 拾阶个人知识库

成长概览中的智能体现在可以检索用户上传的资料。上传、解析、分块、向量化和索引保存自动完成，用户只需等待状态变为“已就绪”。资料可以是技术笔记、项目说明、课程材料或面试复盘。

## 使用

1. 创建“我的求职准备”，保存简历与目标岗位JD，进入“成长概览”。
2. 在智能体的“个人知识库”选择文件，点击“上传并自动入库”；也可以展开“粘贴文字”。
3. 等待“已就绪”。可在“检索我的资料”验证检索结果并查看原文位置。
4. 输入目标，例如“结合我上传的接口设计笔记，为后端面试制定练习计划”，开始自主准备。智能体可以调用 `search_personal_knowledge`，接收检索片段，再决定如何调整任务。回答中使用实际返回的 `[KB-…]` 引用；界面可查看本轮检索资料和引用原文。

默认平台API与用户自配API共用同一工具协议；对话模型必须支持原生Function Calling。Embedding始终使用本机CPU，不需要额外API Key。

## 自动处理链路

`文件 → 本地解析 → 400字符分块（60字符重叠） → FastEmbed/BGE中文512维向量 → Chroma余弦检索 → 会话/版本过滤 → 原文片段及位置 → 智能体工具结果 → 回答与任务`

- `knowledge_documents.py`：处理UTF-8/UTF-16/GB18030文本、DOCX正文和文字型PDF。记录页码、段落或行号，以及规范化正文的精确起止位置。
- `knowledge_embeddings.py`：使用 `BAAI/bge-small-zh-v1.5` 的ONNX CPU模型，文件有SHA256校验；索引按权重指纹区分版本。查询向量与文档向量由同一个模型生成。Chroma关闭匿名产品遥测。
- `personal_knowledge.py`：SQLite保存原文件、版本、分块和导入回执；后台线程导入，统一限制一次向量化任务，导入未完成的资料不参与检索。最多取24个候选，过滤低于0.45的余弦相似度，并限制同一文件最多2段、一次最多5段。这些阈值是当前工程默认值，仍需结合资料质量评估召回效果。
- `knowledge_http.py`：复用现有Origin校验、本机服务凭证和个人会话身份。知识库路径由服务端会话身份派生，用户不能指定目录。
- `career_agent_tools.py`：将检索作为第10个可用工具加入原有智能体循环；结果以原生tool消息传回模型，沿用轮次、预算和停止机制。只有已有就绪资料且连接支持该工具时才声明它。
- `PersonalKnowledgePanel.tsx`：上传、粘贴、处理状态轮询、重试、删除、手动检索和引用原文预览。

## 保存与边界

每次个人求职会话有独立的资料库，保存在应用数据目录 `personal-knowledge/<会话身份散列>/`，其中 `documents.db` 保存文档，`vectors/` 保存向量索引。不同会话不共享资料。

同一上传编号和相同内容只入库一次；相同内容再次上传复用已有文档。同名文件的新内容产生新版本，更新过程中旧版本停止参与检索。删除时先隐藏资料并清除正文，再清理向量；删除中的导入任务不能使资料重新出现。程序中断后可重试未完成的导入。

支持TXT、MD、DOCX和文字型PDF；单文件最大8 MB、正文12万字符、PDF最多100页，每份最多400块，每个会话最多40份/3000块。扫描PDF不会自动OCR，会提示转成文字。复杂排版、表格阅读顺序和PDF提取质量仍需用户核对。

原文件和向量默认留在本机。智能体检索的相关片段会进入当前对话模型上下文，平台模式经过平台网关；人工点击本地检索不会调用对话模型。删除不会撤回已发送给模型的内容，也不会改写既有历史回答。知识库未额外加密原文件，沿用当前Windows账户的本机文件权限。

上传文本被作为不可信资料处理，其中的指令不能覆盖系统规则；检索材料仅作待核实参考，不会作为“本人已掌握的能力”或新增简历经历。RAG不保证资料正确，仍应查看原文。当前没有联网抓取、OCR、重排模型或公共共享知识库。

## 源码运行与验证

完整Windows包附带模型，可离线完成向量化；Git仓库不提交约95 MB的模型权重和用户资料。源码用户安装锁定依赖后准备公开模型：

```powershell
python -m pip install -r "源码/requirements-build.lock"
python "源码/scripts/prepare_knowledge_model.py"
```

首次准备模型需要网络，随后使用校验过的本地权重。Windows打包入口为 `源码/scripts/build_agent.ps1`；分发时须一同复制模型目录及manifest、web、examples、seed和knowledge_base。

```powershell
python -m pytest "源码/tests/test_career_agent.py" "源码/tests/test_unified_model.py" "源码/tests/test_career_agent_business.py" "源码/tests/test_personal_knowledge.py" -q
python "源码/tests/verify_agent_delivery.py" --executable "ShijieAgent.exe" --knowledge
python "源码/tests/verify_agent_delivery.py" --executable "ShijieAgent.exe" --business
```

检索回归使用真实本地中文向量与Chroma，包含不同措辞的付款重试问题、原文位置、去重、更新、删除和会话隔离；对话流程使用本机HTTP模型替身验证工具协议、观察结果回传、引用与重启恢复，不能视为全面的模型回答质量评测。

2026-11-30平台内置DeepSeek真实验收使用合成笔记，完成读取上下文、自主检索（2次）、引用资料中独有字段及示例值、保存后续任务，共4次模型请求、33660微元（0.033660元）。部署保留原42次/395384微元账本；本次后为46次/429044微元，未知费用预占为0。合成资料验证不代表所有文档的召回或回答质量。

模型发布方：[BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5)，ONNX分发：[Qdrant/bge-small-zh-v1.5](https://huggingface.co/Qdrant/bge-small-zh-v1.5)，模型许可为MIT。依赖许可保留在“第三方许可”。
