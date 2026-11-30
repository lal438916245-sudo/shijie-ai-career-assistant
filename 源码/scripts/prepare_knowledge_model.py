"""Prepare the public Chinese CPU embedding model for an offline Windows bundle."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from knowledge_embeddings import MODEL_NAME, MODEL_VERSION


def main(directory):
    os.environ.setdefault('HF_HUB_DISABLE_IMPLICIT_TOKEN', '1')
    from fastembed import TextEmbedding
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    model = TextEmbedding(model_name=MODEL_NAME, cache_dir=str(directory / 'download-cache'),
                          threads=2, providers=['CPUExecutionProvider'])
    source = Path(model.model._model_dir)
    target = directory / 'bge-small-zh-v1.5'
    target.mkdir(exist_ok=True)
    license_path = Path(__file__).resolve().parents[2] / '第三方许可/BGE模型LICENSE.txt'
    if license_path.is_file(): shutil.copy2(license_path, target / 'LICENSE')
    files = {}
    for name in ('model_optimized.onnx', 'tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json',
                 'config.json', 'vocab.txt', 'README.md', 'LICENSE'):
        if (source / name).is_file():
            shutil.copy2(source / name, target / name)
            files[name] = hashlib.sha256((target / name).read_bytes()).hexdigest()
    assert {'model_optimized.onnx', 'tokenizer.json', 'config.json'} <= set(files)
    manifest = {'model': MODEL_NAME, 'version': MODEL_VERSION, 'directory': target.name,
                'source': 'https://huggingface.co/Qdrant/bge-small-zh-v1.5', 'license': 'MIT', 'files': files}
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    (target / 'NOTICE.txt').write_text('BAAI/bge-small-zh-v1.5 (MIT). ONNX distribution by Qdrant.\n'
        'https://huggingface.co/BAAI/bge-small-zh-v1.5\nhttps://huggingface.co/Qdrant/bge-small-zh-v1.5\n', encoding='utf-8')
    print(json.dumps({'model': MODEL_NAME, 'files': len(files), 'offline_directory': str(target)}, ensure_ascii=False))


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=Path, default=Path(__file__).resolve().parents[1] / 'embedding_models')
    main(parser.parse_args().directory)
