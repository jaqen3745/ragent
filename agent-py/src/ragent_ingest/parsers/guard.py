"""挡住解压炸弹：很小的压缩包解开后能有几十 GB。"""

import zipfile

from ragent_agent.errors import ClientError

MAX_UNZIPPED_BYTES = 1024 * 1024 * 1024
MAX_ENTRIES = 20_000


def check_zip(archive: zipfile.ZipFile) -> zipfile.ZipFile:
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_UNZIPPED_BYTES:
        raise ClientError("文件解压后太大，无法处理")
    return archive
