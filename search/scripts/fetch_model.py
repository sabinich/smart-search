import argparse
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
BASE = f"https://huggingface.co/intfloat/multilingual-e5-small/resolve/{REVISION}"
ARTIFACTS = {
    "config.json": "69137736cab8b8903a07fe8afaafdda25aac55415a12a55d1bffa9f581abf959",
    "model.safetensors": "1a55775f53449dac10a2bcbc312469fac40b96d53198c407081a831f81c98477",
    "special_tokens_map.json": "d05497f1da52c5e09554c0cd874037a083e1dc1b9cfd48034d1c717f1afc07a7",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "tokenizer_config.json": "a1d6bc8734a6f635dc158508bef000f8e2e5a759c7d92f984b2c86e5ff53425b",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
}


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(directory, verify_only):
    if not verify_only:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, expected in ARTIFACTS.items():
        target = directory / name
        if target.is_file() and digest(target) == expected:
            continue
        if verify_only:
            raise RuntimeError(f"Missing or altered model file: {name}")
        with NamedTemporaryFile(dir=directory, delete=False) as output:
            tmp = Path(output.name)
            try:
                with urlopen(f"{BASE}/{name}", timeout=60) as source:
                    while chunk := source.read(1024 * 1024):
                        output.write(chunk)
                output.flush()
                if digest(tmp) != expected:
                    raise RuntimeError(f"Model checksum mismatch: {name}")
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
    marker = directory / "REVISION"
    if verify_only:
        if marker.read_text(encoding="ascii").strip() != REVISION:
            raise RuntimeError("Model revision mismatch")
    else:
        marker.write_text(REVISION + "\n", encoding="ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch or verify the pinned E5 model files")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    fetch(args.directory, args.verify_only)
