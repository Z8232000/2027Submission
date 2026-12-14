"""下载代码修复和测试生成使用的两个 Lite 数据集。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

# 数据集设置
ROOT = Path(__file__).resolve().parent
SWE_BENCH = "princeton-nlp/SWE-bench_Lite"
TEST_GEN = "kjain14/testgenevallite"
SPLITS = ("dev", "test")


def download(repo, split):
    """保留 SWE-bench 分片名，TestGenEval 使用简短的 split 文件名。"""
    filename = f"{split}-00000-of-00001.parquet"
    if repo == SWE_BENCH:
        path = ROOT / "SWE-bench_Lite/data" / filename
    else:
        path = ROOT / "TestGenEval-Lite/data" / f"{split}.parquet"
    if path.is_file():
        return path

    print(f"Downloading {repo} ({split})...", flush=True)
    url = f"https://huggingface.co/datasets/{repo}/resolve/main/data/{filename}"
    path.parent.mkdir(parents=True, exist_ok=True)
    # 下载完成后再放入数据目录，避免中断时留下不完整的文件。
    with TemporaryDirectory(dir=path.parent) as tmp, urlopen(url, timeout=90) as response:
        file = Path(tmp) / "download"
        file.write_bytes(response.read())
        file.replace(path)
    return path


if __name__ == "__main__":
    for repo in (SWE_BENCH, TEST_GEN):
        for split in SPLITS:
            print(download(repo, split).relative_to(ROOT))
