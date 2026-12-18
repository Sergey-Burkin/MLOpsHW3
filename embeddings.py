"""CPU embeddings for queries and passages in the knowledge index."""

from functools import lru_cache
from pathlib import Path

from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource, PoolingType
from huggingface_hub import snapshot_download
from huggingface_hub.errors import LocalEntryNotFoundError

MODEL_NAME = 'Xenova/multilingual-e5-small'
MODEL_REVISION = '761b726dd34fb83930e26aab4e9ac3899aa1fa78'
MODEL_FILE = 'onnx/model_quantized.onnx'
VECTOR_SIZE = 384
MODEL_FILES = [MODEL_FILE, 'config.json', 'tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json']

TextEmbedding.add_custom_model(
    model=MODEL_NAME,
    pooling=PoolingType.MEAN,
    normalization=True,
    sources=ModelSource(hf=MODEL_NAME),
    dim=VECTOR_SIZE,
    model_file=MODEL_FILE,
)


@lru_cache(maxsize=1)
def load_encoder():
    download = dict(
        repo_id=MODEL_NAME,
        revision=MODEL_REVISION,
        allow_patterns=MODEL_FILES,
        token=False,
    )
    try:
        model_path = Path(snapshot_download(**download, local_files_only=True))
    except LocalEntryNotFoundError:
        model_path = None
    if model_path is None or any(not (model_path / name).is_file() for name in MODEL_FILES):
        model_path = Path(snapshot_download(**download))
    return TextEmbedding(model_name=MODEL_NAME, specific_model_path=str(model_path), threads=2, cuda=False)


def embed_passages(texts):
    return load_encoder().embed([f'passage: {text}' for text in texts], batch_size=8)


def embed_query(text):
    return next(load_encoder().embed([f'query: {text}']))
