$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Push-Location $projectRoot
try {
  & '.\.agent-build-venv\Scripts\python.exe' -m PyInstaller --noconfirm --clean --onedir --contents-directory _agent_internal --name ShijieAgent --paths 源码/src --hidden-import career_react --hidden-import career_agent_http --hidden-import career_agent --hidden-import career_agent_tools --hidden-import career_agent_model --hidden-import career_agent_business --hidden-import unified_model --hidden-import knowledge_http --hidden-import personal_knowledge --hidden-import knowledge_documents --hidden-import knowledge_embeddings --collect-all fastembed --collect-all chromadb --collect-all tokenizers --collect-all onnxruntime --copy-metadata huggingface-hub --exclude-module matplotlib --exclude-module scipy --exclude-module tkinter --exclude-module pytest --exclude-module IPython --workpath agent-build/work --distpath agent-build/dist --specpath agent-build 源码/scripts/delivery_launcher.py
  if ($LASTEXITCODE -ne 0) {throw 'PyInstaller build failed'}
} finally {Pop-Location}
