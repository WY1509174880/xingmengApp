"""Run explicitly once from the backend venv. Never fetch a model during a chat."""
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
ROOT = Path(__file__).resolve().parent / ".st-private" / "bge-small-zh-v1.5"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}

if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        dest = ROOT / Path(name).name
        if dest.is_file() and sha256(dest.read_bytes()).hexdigest() == expected:
            print(name, "verified")
            continue
        url = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}/{name}"
        with urlopen(url, timeout=90) as response:
            blob = response.read(32 * 1024 * 1024)
        if sha256(blob).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {name}")
        dest.write_bytes(blob)
        print(name, "installed")
