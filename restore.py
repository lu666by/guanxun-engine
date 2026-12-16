from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import argparse, tempfile, zipfile

parser = argparse.ArgumentParser(description="恢复观讯引擎快照")
parser.add_argument("assets", type=Path)
parser.add_argument("key", type=Path)
parser.add_argument("destination", type=Path)
args = parser.parse_args()
aes = AESGCM(args.key.read_bytes())
args.destination.mkdir(parents=True, exist_ok=False)
for names in (["source.aes"], [f"backup.{i:04}.aes" for i in range(16)]):
    with tempfile.TemporaryFile() as stream:
        for name in names:
            data = (args.assets / name).read_bytes()
            stream.write(aes.decrypt(data[:12], data[12:], name.encode()))
        with zipfile.ZipFile(stream) as archive:
            if archive.testzip() is not None:
                raise ValueError("快照校验失败")
            archive.extractall(args.destination)
            print(len(archive.filelist), "files restored")
