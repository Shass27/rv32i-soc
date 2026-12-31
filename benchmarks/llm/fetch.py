"""Download stories260K and its tokenizer into weights/ and check their pinned sha256."""
import hashlib, pathlib, urllib.request

BASE = "https://huggingface.co/karpathy/tinyllamas/resolve/main/stories260K/"
FILES = {"stories260K.bin": "b0a507e7ad0f626624f17112325e66691f9076d622e1d3274d103d00299f2696",
         "tok512.bin": "037cb335abb25d1fa9e8ecae30ed2a3a8ace9302862ebcdc05d51a6bbb10c312"}
DIR = pathlib.Path(__file__).resolve().parent / "weights"

if __name__ == "__main__":
    DIR.mkdir(exist_ok=True)
    for name, sha in FILES.items():
        path = DIR / name
        data = path.read_bytes() if path.exists() else urllib.request.urlopen(BASE + name, timeout=60).read()
        assert hashlib.sha256(data).hexdigest() == sha, f"{name}: sha256 mismatch"
        path.write_bytes(data)
        print(name, len(data), sha)
